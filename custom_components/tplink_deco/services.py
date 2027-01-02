"""Integration-wide actions for TP-Link Deco.

Actions are registered once and resolve their target config entry at call
time, so they work with any number of Deco entries.
"""

import logging
import os
import re

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_CONFIG_ENTRY_ID
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.core import ServiceCall
from homeassistant.core import ServiceResponse
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry
from homeassistant.helpers import entity_registry
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util
import voluptuous as vol

from .api import ReservationPreconditionError
from .api import normalize_mac
from .const import ATTR_RESERVED_IP
from .const import CLIENT_BLOCK_CONTROLS_KEY
from .const import CONF_EXPERIMENTAL_DHCP_RESERVATIONS
from .const import COORDINATOR_CLIENTS_KEY
from .const import COORDINATOR_DECOS_KEY
from .const import COORDINATOR_MOBILE_KEY
from .const import COORDINATOR_MODE_KEY
from .const import COORDINATOR_RESERVATIONS_KEY
from .const import COORDINATOR_WIRELESS_KEY
from .const import DOMAIN
from .const import LED_STATUS_KEY
from .const import MESH_HEALTH_KEY
from .const import SERVICE_CHECK_MESH_HEALTH
from .const import SERVICE_DOWNLOAD_SYSTEM_LOG
from .const import SERVICE_OPTIMIZE_WIFI
from .const import SERVICE_PAUSE_POLLING
from .const import SERVICE_REBOOT_DECO
from .const import SERVICE_RENAME_CLIENT
from .const import SERVICE_RESUME_POLLING
from .const import SERVICE_SCAN_WIFI
from .const import SERVICE_SET_CLIENT_BLOCKED
from .const import WIFI_OPTIMIZATION_KEY
from .device import deco_mac_from_identifiers
from .exceptions import EmptyDataException
from .exceptions import ForbiddenException
from .exceptions import LoginForbiddenException
from .exceptions import LoginInvalidException
from .exceptions import TimeoutException
from .exceptions import TransientConnectionException
from .exceptions import UnexpectedApiException
from .exceptions import UnsupportedFirmwareException
from .led_status import LedProfileError
from .reservations import RESERVATIONS_UPDATE_INTERVAL
from .system_log import SystemLogLevel

ATTR_FILENAME = "filename"
ATTR_LOG_LEVEL = "log_level"
ATTR_MAC = "mac"
ATTR_NAME = "name"
ATTR_BLOCKED = "blocked"
ATTR_SCAN_ID = "scan_id"
SERVICE_RESERVE_CURRENT_IP = "reserve_current_ip"
SERVICE_REMOVE_DHCP_RESERVATION = "remove_dhcp_reservation"
SYSTEM_LOG_DIR = "tplink_deco_logs"
SERVICE_SET_DECO_LED = "set_deco_led"
SERVICE_SET_DECO_LED_SCHEDULE = "set_deco_led_schedule"

_LED_ACTION_FIELDS = {
    vol.Required(ATTR_DEVICE_ID): cv.string,
    vol.Required("confirm"): vol.All(cv.boolean, vol.In([True])),
}
SET_DECO_LED_SCHEMA = vol.Schema(
    {**_LED_ACTION_FIELDS, vol.Required("mode"): vol.In(("always_on", "always_off"))}
)
SET_DECO_LED_SCHEDULE_SCHEMA = vol.Schema(
    {
        **_LED_ACTION_FIELDS,
        vol.Required("off_from"): cv.time,
        vol.Required("off_until"): cv.time,
    }
)

_LOGGER: logging.Logger = logging.getLogger(__name__)

CLIENT_ACTION_ERRORS = (
    aiohttp.ClientError,
    EmptyDataException,
    ForbiddenException,
    LoginForbiddenException,
    LoginInvalidException,
    TimeoutException,
    TransientConnectionException,
    UnexpectedApiException,
    ValueError,
)
DOWNLOAD_SYSTEM_LOG_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Optional(ATTR_FILENAME): cv.string,
        vol.Optional(ATTR_LOG_LEVEL, default=SystemLogLevel.ALL.name): vol.All(
            vol.In(SystemLogLevel.__members__), SystemLogLevel.__getitem__
        ),
    }
)


def normalize_client_mac(value: str) -> str:
    mac = cv.string(value).strip().upper().replace("-", ":")
    if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", mac):
        raise vol.Invalid("Expected a MAC address, such as 02:00:00:00:00:01")
    if int(mac[:2], 16) & 1 or mac == "00:00:00:00:00:00":
        raise vol.Invalid("Expected a nonzero unicast client MAC address")
    return mac


SET_CLIENT_BLOCKED_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_MAC): normalize_client_mac,
        vol.Required(ATTR_BLOCKED): cv.boolean,
    }
)


def validate_client_name(value: str) -> str:
    name = cv.string(value).strip()
    if not name or not name.isprintable() or len(name.encode("utf-8")) > 32:
        raise vol.Invalid("Expected a printable client name of 1 to 32 UTF-8 bytes")
    return name


RENAME_CLIENT_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string,
        vol.Required(ATTR_MAC): normalize_client_mac,
        vol.Required(ATTR_NAME): validate_client_name,
    }
)


def _async_only_loaded_entry(hass: HomeAssistant) -> ConfigEntry:
    loaded = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
    ]
    if not loaded:
        raise ServiceValidationError("No TP-Link Deco entry is loaded")
    if len(loaded) > 1:
        raise ServiceValidationError(
            f"{len(loaded)} TP-Link Deco entries are loaded; set {ATTR_CONFIG_ENTRY_ID}"
            " to choose one"
        )
    return loaded[0]


def async_get_target_entry(hass: HomeAssistant, entry_id: str | None) -> ConfigEntry:
    """Return the loaded entry an action targets.

    entry_id may be None only when exactly one entry is loaded.
    """
    if entry_id is None:
        return _async_only_loaded_entry(hass)

    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise ServiceValidationError(f"{entry_id} is not a TP-Link Deco entry")
    if entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(f"TP-Link Deco entry {entry.title} is not loaded")
    return entry


def _system_log_filename(filename: str | None) -> str:
    """Return filename, or a timestamped default, refusing any directory part."""
    filename = filename or f"deco-{dt_util.now():%Y%m%d-%H%M%S}.log"
    if os.path.basename(filename) != filename or filename in (".", ".."):
        raise ServiceValidationError(f"{ATTR_FILENAME} must not contain a directory")
    return filename


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def async_setup_services(hass: HomeAssistant) -> None:
    async def async_set_polling(call: ServiceCall) -> None:
        entry = async_get_target_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        data = hass.data[DOMAIN][entry.entry_id]
        coordinator = data[COORDINATOR_DECOS_KEY]
        paused = call.service == SERVICE_PAUSE_POLLING
        if coordinator.paused == paused:
            return
        coordinator.paused = paused
        if paused:
            return
        await coordinator.async_request_refresh()
        if (wireless := data.get(COORDINATOR_WIRELESS_KEY)) is not None:
            wireless.reset_retry()
            await wireless.async_request_refresh()
        if (mobile := data.get(COORDINATOR_MOBILE_KEY)) is not None:
            await mobile.async_request_refresh()
        if (reservations := data.get(COORDINATOR_RESERVATIONS_KEY)) is not None:
            await reservations.async_request_refresh()
        if (mode := data.get(COORDINATOR_MODE_KEY)) is not None:
            await mode.async_request_refresh()

    async def async_reboot_deco(call: ServiceCall) -> None:
        registry = device_registry.async_get(hass)
        entries = {
            entry.entry_id: data[COORDINATOR_DECOS_KEY]
            for entry in hass.config_entries.async_entries(DOMAIN)
            if entry.state is ConfigEntryState.LOADED
            and (data := hass.data.get(DOMAIN, {}).get(entry.entry_id)) is not None
        }
        targets = set()
        macs = []
        for device_id in call.data[ATTR_DEVICE_ID]:
            device = registry.async_get(device_id)
            mac = deco_mac_from_identifiers(device.identifiers) if device else None
            owners = (
                {
                    entry_id
                    for entry_id in device.config_entries & entries.keys()
                    if mac in entries[entry_id].data.decos
                }
                if mac
                else set()
            )
            if len(owners) != 1:
                raise ServiceValidationError(
                    "Select known Deco nodes in one loaded mesh"
                )
            targets.update(owners)
            macs.append(mac)
        if len(targets) != 1:
            raise ServiceValidationError("Select Deco nodes from the same mesh")
        await entries[targets.pop()].api.async_reboot_decos(list(dict.fromkeys(macs)))

    async def async_check_mesh_health(call: ServiceCall) -> ServiceResponse:
        entry = async_get_target_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        return await hass.data[DOMAIN][entry.entry_id][MESH_HEALTH_KEY].async_check()

    async def async_set_deco_led(call: ServiceCall) -> ServiceResponse:
        if not call.context.user_id:
            raise ServiceValidationError(
                "Run this LED test as a signed-in administrator."
            )
        device = device_registry.async_get(hass).async_get(call.data[ATTR_DEVICE_ID])
        mac = deco_mac_from_identifiers(device.identifiers) if device else None
        targets = []
        if mac is not None:
            for entry in hass.config_entries.async_entries(DOMAIN):
                if (
                    entry.state is not ConfigEntryState.LOADED
                    or entry.entry_id not in device.config_entries
                ):
                    continue
                data = hass.data[DOMAIN].get(entry.entry_id, {})
                if (led := data.get(LED_STATUS_KEY)) is None:
                    continue
                if (deco := led.decos.data.decos.get(mac)) is not None:
                    targets.append((led, deco))
        if len(targets) != 1:
            raise ServiceValidationError("Choose one Deco with LED status enabled.")

        begin = end = None
        if call.service == SERVICE_SET_DECO_LED_SCHEDULE:
            mode = "scheduled_off"
            start, stop = call.data["off_from"], call.data["off_until"]
            if any(t.second or t.microsecond for t in (start, stop)):
                raise ServiceValidationError("Enter start and end times to the minute.")
            begin = start.hour * 60 + start.minute
            end = stop.hour * 60 + stop.minute
        else:
            mode = call.data["mode"]
        led, deco = targets[0]
        try:
            return await led.async_set_mode(deco, mode, begin, end)
        except LedProfileError as error:
            raise ServiceValidationError(str(error)) from None
        except Exception:
            raise ServiceValidationError(
                "The LED change could not be verified. Check the Deco app before retrying."
            ) from None

    async def async_run_wifi_action(call: ServiceCall) -> ServiceResponse:
        entry = async_get_target_entry(hass, call.data[ATTR_CONFIG_ENTRY_ID])
        controls = (
            hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get(WIFI_OPTIMIZATION_KEY)
        )
        if controls is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="wifi_automation_disabled"
            )
        return await controls.async_run_automation(
            optimize=call.service == SERVICE_OPTIMIZE_WIFI,
            scan_id=call.data.get(ATTR_SCAN_ID),
        )

    async def async_set_client_blocked(call: ServiceCall) -> ServiceResponse:
        entry = async_get_target_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        data = hass.data[DOMAIN][entry.entry_id]
        mac = call.data[ATTR_MAC]
        blocked = call.data[ATTR_BLOCKED]
        name = "ha-deco test client"
        if blocked:
            clients = data[COORDINATOR_CLIENTS_KEY].data or {}
            client = next(
                (
                    client
                    for client_mac, client in clients.items()
                    if client_mac.upper().replace("-", ":") == mac
                ),
                None,
            )
            if client is None:
                raise ServiceValidationError(
                    "Select a known client on this Deco network to block"
                )
            name = client.name or name

        api = data[COORDINATOR_DECOS_KEY].api
        try:
            if (tmp := data.get(WIFI_OPTIMIZATION_KEY)) is not None:
                # Some firmware lists a web API block without applying it.
                changed = await tmp.async_set_client_blocked(mac, blocked)
            else:
                changed = await api.async_set_client_blocked(mac, blocked, name)
        except UnsupportedFirmwareException as err:
            raise ServiceValidationError(str(err)) from None
        except CLIENT_ACTION_ERRORS:
            if (controls := data.get(CLIENT_BLOCK_CONTROLS_KEY)) is not None:
                controls.mark_status_unknown()
            raise ServiceValidationError(
                "Deco did not verify the requested client block state. "
                "Check the block list in the Deco app before retrying."
            ) from None
        if (controls := data.get(CLIENT_BLOCK_CONTROLS_KEY)) is not None:
            controls.apply_verified_state(mac, blocked, name)
        return {ATTR_BLOCKED: blocked, "changed": changed}

    async def async_rename_client(call: ServiceCall) -> ServiceResponse:
        entry = async_get_target_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        api = hass.data[DOMAIN][entry.entry_id][COORDINATOR_DECOS_KEY].api
        name = call.data[ATTR_NAME]
        try:
            changed = await api.async_rename_client(call.data[ATTR_MAC], name)
        except UnsupportedFirmwareException as err:
            raise ServiceValidationError(str(err)) from None
        except CLIENT_ACTION_ERRORS:
            raise ServiceValidationError(
                "Deco did not verify the client rename. Check that the client is "
                "connected and check its name in the Deco app before retrying."
            ) from None
        return {ATTR_NAME: name, "changed": changed}

    async def async_change_reservation(
        call: ServiceCall, *, remove: bool
    ) -> ServiceResponse:
        tracker = entity_registry.async_get(hass).async_get(call.data[ATTR_ENTITY_ID])
        if (
            tracker is None
            or tracker.domain != "device_tracker"
            or tracker.platform != DOMAIN
            or tracker.config_entry_id is None
            or (mac := normalize_mac(tracker.unique_id)) is None
        ):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reservation_client_required"
            )
        entry = async_get_target_entry(hass, tracker.config_entry_id)
        if entry.data.get(CONF_EXPERIMENTAL_DHCP_RESERVATIONS) is not True:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reservation_writes_disabled"
            )
        data = hass.data[DOMAIN][entry.entry_id]
        clients = data[COORDINATOR_CLIENTS_KEY].data or {}
        if not any(normalize_mac(client_mac) == mac for client_mac in clients):
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reservation_client_required"
            )
        try:
            api = data[COORDINATOR_DECOS_KEY].api
            operation = (
                api.async_remove_address_reservation
                if remove
                else api.async_reserve_current_ip
            )
            ip, changed, table = await operation(mac)
        except ReservationPreconditionError as err:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from None
        except UnsupportedFirmwareException:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reservation_unsupported"
            ) from None
        except CLIENT_ACTION_ERRORS:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="reservation_not_verified"
            ) from None
        reservations = data[COORDINATOR_RESERVATIONS_KEY]
        reservations.update_interval = RESERVATIONS_UPDATE_INTERVAL
        reservations.async_set_updated_data(table)
        return {"removed_ip" if remove else ATTR_RESERVED_IP: ip, "changed": changed}

    async def async_reserve_current_ip(call: ServiceCall) -> ServiceResponse:
        return await async_change_reservation(call, remove=False)

    async def async_remove_dhcp_reservation(call: ServiceCall) -> ServiceResponse:
        return await async_change_reservation(call, remove=True)

    async def async_download_system_log(call: ServiceCall) -> ServiceResponse:
        entry = async_get_target_entry(hass, call.data.get(ATTR_CONFIG_ENTRY_ID))
        filename = _system_log_filename(call.data.get(ATTR_FILENAME))
        path = hass.config.path(SYSTEM_LOG_DIR, filename)

        api = hass.data[DOMAIN][entry.entry_id][COORDINATOR_DECOS_KEY].api
        text = await api.async_get_system_log(call.data[ATTR_LOG_LEVEL])

        await hass.async_add_executor_job(_write_text, path, text)
        line_count = len(text.splitlines())
        _LOGGER.info("Saved %d Deco system log lines to %s", line_count, path)
        return {"path": path, "line_count": line_count}

    for service in (SERVICE_PAUSE_POLLING, SERVICE_RESUME_POLLING):
        hass.services.async_register(
            DOMAIN,
            service,
            async_set_polling,
            schema=vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}),
        )
    for service, schema in (
        (SERVICE_SET_DECO_LED, SET_DECO_LED_SCHEMA),
        (SERVICE_SET_DECO_LED_SCHEDULE, SET_DECO_LED_SCHEDULE_SCHEMA),
    ):
        async_register_admin_service(
            hass,
            DOMAIN,
            service,
            async_set_deco_led,
            schema=schema,
            supports_response=SupportsResponse.OPTIONAL,
        )
    hass.services.async_register(
        DOMAIN,
        SERVICE_REBOOT_DECO,
        async_reboot_deco,
        schema=vol.Schema(
            {
                vol.Required(ATTR_DEVICE_ID): vol.All(
                    cv.ensure_list, [cv.string], vol.Length(min=1)
                )
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CHECK_MESH_HEALTH,
        async_check_mesh_health,
        schema=vol.Schema({vol.Optional(ATTR_CONFIG_ENTRY_ID): cv.string}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DOWNLOAD_SYSTEM_LOG,
        async_download_system_log,
        schema=DOWNLOAD_SYSTEM_LOG_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_RENAME_CLIENT,
        async_rename_client,
        schema=RENAME_CLIENT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_SET_CLIENT_BLOCKED,
        async_set_client_blocked,
        schema=SET_CLIENT_BLOCKED_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_RESERVE_CURRENT_IP,
        async_reserve_current_ip,
        schema=vol.Schema({vol.Required(ATTR_ENTITY_ID): cv.entity_id}),
        supports_response=SupportsResponse.OPTIONAL,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_REMOVE_DHCP_RESERVATION,
        async_remove_dhcp_reservation,
        schema=vol.Schema(
            {
                vol.Required(ATTR_ENTITY_ID): cv.entity_id,
                vol.Required("confirm"): vol.All(cv.boolean, vol.In([True])),
            }
        ),
        supports_response=SupportsResponse.OPTIONAL,
    )
    for service, fields in (
        (SERVICE_SCAN_WIFI, {}),
        (
            SERVICE_OPTIMIZE_WIFI,
            {vol.Required(ATTR_SCAN_ID): vol.Match(r"^[0-9a-f]{32}$")},
        ),
    ):
        async_register_admin_service(
            hass,
            DOMAIN,
            service,
            async_run_wifi_action,
            schema=vol.Schema(
                {vol.Required(ATTR_CONFIG_ENTRY_ID): cv.string, **fields}
            ),
            supports_response=SupportsResponse.OPTIONAL,
        )
