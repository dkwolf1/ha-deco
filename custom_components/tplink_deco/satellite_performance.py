"""Optional, independently polled performance readings for satellite Decos."""

from datetime import timedelta
from ipaddress import IPv4Address
from ipaddress import IPv4Network
import logging
from urllib.parse import urlsplit

import aiohttp
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import CONF_HOST
from homeassistant.const import CONF_PASSWORD
from homeassistant.const import CONF_USERNAME
from homeassistant.const import PERCENTAGE
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed

from .api import TplinkDecoApi
from .const import CONF_SATELLITE_PERFORMANCE
from .const import DOMAIN
from .device import create_device_info
from .exceptions import EmptyDataException
from .exceptions import ForbiddenException
from .exceptions import LoginForbiddenException
from .exceptions import LoginInvalidException
from .exceptions import TimeoutException
from .exceptions import TransientConnectionException
from .exceptions import UnexpectedApiException
from .tls import DecoTlsPinError
from .tls import normalize_tls_fingerprint
from .tls import read_https_fingerprint

_LOGGER = logging.getLogger(__name__)
SATELLITE_REPAIR_KEY = "satellite_certificate_changed"
_LAN_NETWORKS = tuple(
    IPv4Network(value) for value in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
)


def satellite_repair_id(entry_id, mac):
    return f"{SATELLITE_REPAIR_KEY}_{entry_id}_{mac}"


def satellite_host(mesh, mac, main_host):
    """Return a distinct LAN address from the integration's current mesh data."""
    deco = mesh.decos.get(mac)
    if deco is None or deco.master or mesh.master_deco is None:
        return None
    try:
        address = IPv4Address(deco.ip_address)
        main_address = IPv4Address(mesh.master_deco.ip_address)
        configured_host = urlsplit(main_host).hostname
    except (TypeError, ValueError):
        return None
    if (
        address == main_address
        or str(address) == configured_host
        or not any(address in network for network in _LAN_NETWORKS)
        or sum(peer.ip_address == str(address) for peer in mesh.decos.values()) != 1
    ):
        return None
    return f"https://{address}"


def performance_percentages(response):
    """Accept only measured CPU or RAM values in the API's 0..1 range."""
    result = response.get("result") if isinstance(response, dict) else None
    values = {}
    if isinstance(result, dict):
        for key in ("cpu_usage", "mem_usage"):
            value = result.get(key)
            if type(value) in (int, float) and 0 <= value <= 1:
                values[key] = round(value * 100, 1)
    return values


def create_satellite_coordinators(hass, entry, decos):
    """Create one coordinator per explicitly enrolled satellite."""
    coordinators = {}
    for mac, value in entry.data.get(CONF_SATELLITE_PERFORMANCE, {}).items():
        try:
            pin = normalize_tls_fingerprint(value)
        except (AttributeError, TypeError, ValueError):
            continue
        if (deco := decos.data.decos.get(mac)) is not None and not deco.master:
            coordinators[mac] = SatellitePerformanceCoordinator(
                hass, entry, decos, mac, pin
            )
    return coordinators


class SatellitePerformanceCoordinator(DataUpdateCoordinator[dict[str, float]]):
    """Poll one satellite without using the main Deco's API session."""

    def __init__(self, hass, entry, decos, mac, pin):
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Deco satellite performance",
            update_interval=timedelta(seconds=60),
        )
        self.decos = decos
        self.mac = mac
        self._entry = entry
        self._pin = pin
        self._host = None
        self._api = None
        self._login_rejected = False
        self._pin_mismatch = False

    @property
    def repair_endpoint(self):
        return (
            satellite_host(self.decos.data, self.mac, self._entry.data[CONF_HOST]),
            self._pin,
        )

    def _new_api(self, host, pin):
        return TplinkDecoApi(
            async_get_clientsession(self.hass),
            host,
            self._entry.data[CONF_USERNAME],
            self._entry.data[CONF_PASSWORD],
            False,
            timeout_error_retries=0,
            timeout_seconds=12,
            tls_fingerprint=pin,
        )

    async def async_read_repair_key(self):
        host, _ = self.repair_endpoint
        if host is None:
            raise OSError("Satellite no longer has a distinct LAN address")
        return await self.hass.async_add_executor_job(read_https_fingerprint, host)

    async def async_verify_repair_key(self, fingerprint):
        host, _ = self.repair_endpoint
        if host is None:
            raise OSError("Satellite no longer has a distinct LAN address")
        api = self._new_api(host, fingerprint)
        try:
            values = performance_percentages(await api.async_get_performance())
        finally:
            await api.async_logout()
        if not values:
            raise ValueError("Satellite did not return valid performance metrics")

    def async_save_repair_key(self, entry_data, fingerprint):
        if self._entry.data != entry_data:
            return False
        pins = entry_data[CONF_SATELLITE_PERFORMANCE]
        self.hass.config_entries.async_update_entry(
            self._entry,
            data={
                **entry_data,
                CONF_SATELLITE_PERFORMANCE: {**pins, self.mac: fingerprint},
            },
        )
        return True

    def async_clear_pin_repair(self):
        if self._pin_mismatch:
            self._pin_mismatch = False
            ir.async_delete_issue(
                self.hass, DOMAIN, satellite_repair_id(self._entry.entry_id, self.mac)
            )

    def _raise_pin_repair(self, deco, host):
        if not self._pin_mismatch:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                satellite_repair_id(self._entry.entry_id, self.mac),
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=SATELLITE_REPAIR_KEY,
                data={"entry_id": self._entry.entry_id, "mac": self.mac},
                translation_placeholders={
                    "satellite": getattr(deco, "name", None) or host
                },
            )
        self._pin_mismatch = True
        raise UpdateFailed("Satellite HTTPS certificate changed; review it in Repairs")

    async def _async_update_data(self):
        if self.decos.paused:
            return self.data or {}
        if self._login_rejected:
            raise UpdateFailed("Satellite login rejected; check its credentials")
        mesh = self.decos.data
        deco = mesh.decos.get(self.mac)
        host = satellite_host(mesh, self.mac, self._entry.data[CONF_HOST])
        if host is None or not deco.online:
            raise UpdateFailed("Satellite is offline or has no distinct LAN address")
        if self._pin_mismatch:
            try:
                observed = await self.hass.async_add_executor_job(
                    read_https_fingerprint, host
                )
            except OSError:
                observed = None
            if observed != self._pin:
                self._raise_pin_repair(deco, host)
            self._api = None
        if self._api is None or host != self._host:
            self._host = host
            self._api = self._new_api(host, self._pin)
        try:
            response = await self._api.async_get_performance()
        except DecoTlsPinError as error:
            if error.translation_key == "tls_pin_mismatch":
                self._raise_pin_repair(deco, host)
            raise UpdateFailed("Satellite pinned HTTPS connection failed") from None
        except (LoginInvalidException, LoginForbiddenException):
            self.async_clear_pin_repair()
            self._login_rejected = True
            raise UpdateFailed(
                "Satellite login rejected; check its credentials"
            ) from None
        except (
            aiohttp.ClientError,
            EmptyDataException,
            ForbiddenException,
            TimeoutException,
            TransientConnectionException,
            UnexpectedApiException,
            ValueError,
            KeyError,
        ):
            raise UpdateFailed("Satellite performance could not be read") from None
        if not (values := performance_percentages(response)):
            raise UpdateFailed("Satellite did not return valid performance metrics")
        self.async_clear_pin_repair()
        return values


class SatellitePerformanceSensor(CoordinatorEntity, SensorEntity):
    """A CPU or RAM measurement attributed only to its satellite."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, device_info, key):
        super().__init__(coordinator)
        self._key = key
        self._attr_device_info = device_info
        self._attr_translation_key = f"satellite_{key}"
        self._attr_unique_id = f"{coordinator.mac}_{self._attr_translation_key}"

    @property
    def native_value(self):
        return (self.coordinator.data or {}).get(self._key)

    @property
    def available(self):
        return super().available and self.native_value is not None


def satellite_performance_sensors(coordinator):
    """Attach the sensors to the known node without changing device identity."""
    decos = coordinator.decos
    info = create_device_info(
        decos.data.decos[coordinator.mac], decos.data.master_deco, decos
    )
    return [
        SatellitePerformanceSensor(coordinator, info, key)
        for key in ("cpu_usage", "mem_usage")
    ]
