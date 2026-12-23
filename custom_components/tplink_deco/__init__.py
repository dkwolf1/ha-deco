"""
Custom integration to integrate TP-Link Deco with Home Assistant.

For more details about this integration, please refer to
https://github.com/dkwolf1/ha-deco
"""

from datetime import timedelta
import logging
from typing import Any

from homeassistant.components.device_tracker.const import (
    DOMAIN as DEVICE_TRACKER_DOMAIN,
)
from homeassistant.components.device_tracker.const import CONF_CONSIDER_HOME
from homeassistant.components.device_tracker.const import CONF_SCAN_INTERVAL
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.const import CONF_PASSWORD
from homeassistant.const import CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry
from homeassistant.helpers import restore_state
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.device_registry import DeviceEntry

from .api import TplinkDecoApi
from .api import normalize_name
from .client_controls import async_setup_client_block_controls
from .client_controls import async_setup_client_rename_controls
from .const import ATTR_DEVICE_TYPE
from .const import CLIENT_BLOCK_CONTROLS_KEY
from .const import CLIENT_RENAME_CONTROLS_KEY
from .const import CONF_CLIENT_POSTFIX
from .const import CONF_CLIENT_PREFIX
from .const import CONF_DECO_POSTFIX
from .const import CONF_DECO_PREFIX
from .const import CONF_DEVICE_LIST_INTERVAL
from .const import CONF_EXPERIMENTAL_LED_STATUS
from .const import CONF_EXPERIMENTAL_WIFI_OPTIMIZATION
from .const import CONF_EXPOSE_WIFI_SSIDS
from .const import CONF_LINK_CLIENT_DEVICES
from .const import CONF_TIMEOUT_ERROR_RETRIES
from .const import CONF_TIMEOUT_SECONDS
from .const import CONF_TLS_FINGERPRINT
from .const import CONF_VERIFY_SSL
from .const import CONF_WIFI_OPTIMIZATION_EMAIL
from .const import CONF_WIFI_OPTIMIZATION_FINGERPRINT
from .const import COORDINATOR_CLIENTS_KEY
from .const import COORDINATOR_DECOS_KEY
from .const import COORDINATOR_MOBILE_KEY
from .const import COORDINATOR_MODE_KEY
from .const import COORDINATOR_RESERVATIONS_KEY
from .const import COORDINATOR_WIRELESS_KEY
from .const import DEFAULT_CONSIDER_HOME
from .const import DEFAULT_DECO_POSTFIX
from .const import DEFAULT_EXPOSE_WIFI_SSIDS
from .const import DEFAULT_LINK_CLIENT_DEVICES
from .const import DEFAULT_SCAN_INTERVAL
from .const import DEFAULT_TIMEOUT_ERROR_RETRIES
from .const import DEFAULT_TIMEOUT_SECONDS
from .const import DEVICE_TYPE_DECO
from .const import DOMAIN
from .const import LED_STATUS_KEY
from .const import MESH_HEALTH_KEY
from .const import PLATFORMS
from .const import SATELLITE_PERFORMANCE_KEY
from .const import SYSLOG_FORWARDER_KEY
from .const import WIFI_OPTIMIZATION_KEY
from .coordinator import TpLinkDeco
from .coordinator import TpLinkDecoClient
from .coordinator import TpLinkDecoData
from .coordinator import TplinkDecoClientUpdateCoordinator
from .coordinator import TplinkDecoUpdateCoordinator
from .led_status import DecoLedCoordinator
from .main_tls_repair import MainTlsRepairConnection
from .main_tls_repair import async_remove_main_tls_repair
from .mesh_health import DecoMeshHealth
from .mobile import TplinkDecoMobileDataUpdateCoordinator
from .operating_mode import TplinkDecoModeUpdateCoordinator
from .reservations import TplinkDecoReservationsUpdateCoordinator
from .satellite_performance import create_satellite_coordinators
from .services import async_setup_services
from .syslog_forwarder import async_remove_syslog_store
from .syslog_forwarder import async_setup_syslog_forwarder
from .wifi_optimization import DecoWifiOptimization
from .wifi_optimization import async_remove_wifi_runtime
from .wireless import TplinkDecoWirelessUpdateCoordinator

_LOGGER: logging.Logger = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register actions once, shared by all config entries."""
    async_setup_services(hass)
    return True


def _remove_discovered_decos_from_clients(
    client_data: dict[str, TpLinkDecoClient], deco_data: TpLinkDecoData
) -> None:
    """Remove provisional clients identified as Decos by the first refresh."""
    for deco_mac in deco_data.decos:
        client_data.pop(deco_mac, None)


async def async_create_and_refresh_coordinators(
    hass: HomeAssistant,
    config_data: dict[str, Any],
    config_entry: ConfigEntry = None,
    consider_home_seconds=1,
    update_interval: timedelta = None,
    deco_data: TpLinkDecoData = None,
    client_data: dict[str, TpLinkDecoClient] = None,
):
    host = config_data.get(CONF_HOST)
    username = config_data.get(CONF_USERNAME)
    password = config_data.get(CONF_PASSWORD)
    timeout_error_retries = config_data.get(CONF_TIMEOUT_ERROR_RETRIES)
    timeout_seconds = config_data.get(CONF_TIMEOUT_SECONDS)
    verify_ssl = config_data.get(CONF_VERIFY_SSL)
    device_list_interval_seconds = config_data.get(CONF_DEVICE_LIST_INTERVAL)
    if device_list_interval_seconds is None:
        device_list_interval_seconds = (
            int(update_interval.total_seconds())
            if update_interval is not None
            else DEFAULT_SCAN_INTERVAL
        )
    else:
        device_list_interval_seconds = int(device_list_interval_seconds)
    session = async_get_clientsession(hass)
    pin_reporter = (
        MainTlsRepairConnection(hass, config_entry).async_report_pin_status
        if config_entry is not None and config_data.get(CONF_TLS_FINGERPRINT)
        else None
    )

    api = TplinkDecoApi(
        session,
        host,
        username,
        password,
        verify_ssl,
        timeout_error_retries,
        timeout_seconds,
        tls_fingerprint=config_data.get(CONF_TLS_FINGERPRINT),
        on_tls_pin_status=pin_reporter,
    )
    deco_coordinator = TplinkDecoUpdateCoordinator(
        hass,
        api,
        config_entry,
        update_interval,
        deco_data,
        device_list_interval_seconds,
    )
    if config_entry is None:
        await deco_coordinator._async_update_data()
    else:
        await deco_coordinator.async_config_entry_first_refresh()

    # A stored unavailable state has no device_type, so it is provisionally
    # restored as a client. The first device refresh identifies and removes
    # any entries that are actually Decos before client entities are created.
    if client_data:
        _remove_discovered_decos_from_clients(client_data, deco_coordinator.data)

    clients_coordinator = TplinkDecoClientUpdateCoordinator(
        hass,
        api,
        config_entry,
        deco_coordinator,
        consider_home_seconds,
        update_interval,
        client_data,
    )
    wireless_coordinator = TplinkDecoWirelessUpdateCoordinator(
        hass,
        api,
        config_entry,
        deco_coordinator,
        update_interval,
        config_data.get(CONF_EXPOSE_WIFI_SSIDS, DEFAULT_EXPOSE_WIFI_SSIDS),
    )
    mobile_coordinator = TplinkDecoMobileDataUpdateCoordinator(
        hass,
        api,
        config_entry,
        deco_coordinator,
    )
    reservations_coordinator = TplinkDecoReservationsUpdateCoordinator(
        hass,
        api,
        config_entry,
        deco_coordinator,
    )
    data = {
        COORDINATOR_DECOS_KEY: deco_coordinator,
        COORDINATOR_CLIENTS_KEY: clients_coordinator,
        COORDINATOR_MOBILE_KEY: mobile_coordinator,
        COORDINATOR_RESERVATIONS_KEY: reservations_coordinator,
        COORDINATOR_WIRELESS_KEY: wireless_coordinator,
    }
    if config_entry is not None:
        data[COORDINATOR_MODE_KEY] = TplinkDecoModeUpdateCoordinator(
            hass, config_entry, deco_coordinator
        )
    return data


async def async_create_config_data(hass: HomeAssistant, config_entry: ConfigEntry):
    consider_home_seconds = config_entry.data.get(
        CONF_CONSIDER_HOME, DEFAULT_CONSIDER_HOME
    )
    scan_interval_seconds = config_entry.data.get(
        CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
    )
    update_interval = timedelta(seconds=scan_interval_seconds)

    # Load tracked entities from registry
    existing_entries = entity_registry.async_entries_for_config_entry(
        entity_registry.async_get(hass),
        config_entry.entry_id,
    )
    deco_data = TpLinkDecoData()
    client_data = {}

    # Populate client list with existing entries so that we keep track of disconnected clients
    # since deco list_clients only returns connected clients.
    restore_state_data = restore_state.async_get(hass)
    # async_get_stored_state is available starting with Home Assistant 2026.11.
    get_stored_state = getattr(restore_state_data, "async_get_stored_state", None)
    if get_stored_state is None:
        get_stored_state = restore_state_data.last_states.get
    for entry in existing_entries:
        if entry.domain != DEVICE_TRACKER_DOMAIN or entry.disabled_by is not None:
            continue
        state = get_stored_state(entry.entity_id)
        if state is None:
            continue
        device_type = state.state.attributes.get(ATTR_DEVICE_TYPE)
        if device_type == DEVICE_TYPE_DECO:
            deco = TpLinkDeco(entry.unique_id)
            deco.name = normalize_name(entry.original_name)
            deco_data.decos[entry.unique_id] = deco
        else:
            client = TpLinkDecoClient(entry.unique_id)
            client.name = normalize_name(entry.original_name)
            client_data[entry.unique_id] = client

    return await async_create_and_refresh_coordinators(
        hass,
        config_entry.data,
        config_entry,
        consider_home_seconds,
        update_interval,
        deco_data,
        client_data,
    )


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry):
    """Set up this integration using UI."""
    _LOGGER.debug("async_setup_entry: Config entry %s", config_entry.entry_id)

    if hass.data.get(DOMAIN) is None:
        hass.data.setdefault(DOMAIN, {})

    data = await async_create_config_data(hass, config_entry)
    hass.data[DOMAIN][config_entry.entry_id] = data
    deco_coordinator = data[COORDINATOR_DECOS_KEY]
    clients_coordinator = data[COORDINATOR_CLIENTS_KEY]
    mobile_coordinator = data[COORDINATOR_MOBILE_KEY]
    reservations_coordinator = data[COORDINATOR_RESERVATIONS_KEY]
    wireless_coordinator = data[COORDINATOR_WIRELESS_KEY]
    data[MESH_HEALTH_KEY] = DecoMeshHealth(deco_coordinator)
    satellite_coordinators = create_satellite_coordinators(
        hass, config_entry, deco_coordinator
    )
    if satellite_coordinators:
        data[SATELLITE_PERFORMANCE_KEY] = satellite_coordinators

    controls = await async_setup_client_block_controls(hass, config_entry, data)
    if controls is not None:
        data[CLIENT_BLOCK_CONTROLS_KEY] = controls
    if (
        rename_controls := async_setup_client_rename_controls(hass, config_entry, data)
    ) is not None:
        data[CLIENT_RENAME_CONTROLS_KEY] = rename_controls
    if (
        config_entry.data.get(CONF_EXPERIMENTAL_WIFI_OPTIMIZATION)
        and config_entry.data.get(CONF_WIFI_OPTIMIZATION_EMAIL)
        and config_entry.data.get(CONF_WIFI_OPTIMIZATION_FINGERPRINT)
    ):
        data[WIFI_OPTIMIZATION_KEY] = DecoWifiOptimization(
            hass,
            config_entry,
            deco_coordinator,
            wireless_coordinator,
            config_entry.data[CONF_HOST],
            config_entry.data[CONF_WIFI_OPTIMIZATION_EMAIL],
            config_entry.data[CONF_PASSWORD],
            config_entry.data[CONF_WIFI_OPTIMIZATION_FINGERPRINT],
        )
        if config_entry.data.get(CONF_EXPERIMENTAL_LED_STATUS) is True:
            data[LED_STATUS_KEY] = DecoLedCoordinator(
                hass, config_entry, deco_coordinator, data[WIFI_OPTIMIZATION_KEY]
            )

    await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)

    if (led := data.get(LED_STATUS_KEY)) is not None:
        config_entry.async_create_background_task(
            hass, led.async_refresh(), name="tplink_deco initial LED status refresh"
        )

    for coordinator in satellite_coordinators.values():
        config_entry.async_create_background_task(
            hass,
            coordinator.async_refresh(),
            name="tplink_deco initial satellite performance refresh",
        )

    config_entry.async_create_background_task(
        hass,
        clients_coordinator.async_refresh(),
        name="tplink_deco initial client refresh",
    )
    config_entry.async_create_background_task(
        hass,
        wireless_coordinator.async_refresh(),
        name="tplink_deco initial wireless refresh",
    )
    config_entry.async_create_background_task(
        hass,
        mobile_coordinator.async_refresh(),
        name="tplink_deco initial mobile data refresh",
    )
    config_entry.async_create_background_task(
        hass,
        reservations_coordinator.async_refresh(),
        name="tplink_deco initial address reservation refresh",
    )
    config_entry.async_create_background_task(
        hass,
        data[COORDINATOR_MODE_KEY].async_refresh(),
        name="tplink_deco initial operating mode refresh",
    )

    syslog_forwarder = await async_setup_syslog_forwarder(
        hass, config_entry, deco_coordinator
    )
    if syslog_forwarder is not None:
        data[SYSLOG_FORWARDER_KEY] = syslog_forwarder

    config_entry.async_on_unload(config_entry.add_update_listener(update_listener))

    return True


async def async_unload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Handle removal of an entry."""
    _LOGGER.debug("async_unload_entry: Config entry %s", config_entry.entry_id)

    domain_data = hass.data.get(DOMAIN, {})
    data = domain_data.get(config_entry.entry_id)

    if data is None:
        _LOGGER.debug(
            "async_unload_entry: No stored data for config entry %s",
            config_entry.entry_id,
        )
        return True

    deco_coordinator = data.get(COORDINATOR_DECOS_KEY)
    clients_coordinator = data.get(COORDINATOR_CLIENTS_KEY)
    mobile_coordinator = data.get(COORDINATOR_MOBILE_KEY)
    reservations_coordinator = data.get(COORDINATOR_RESERVATIONS_KEY)
    wireless_coordinator = data.get(COORDINATOR_WIRELESS_KEY)

    unloaded = await hass.config_entries.async_unload_platforms(config_entry, PLATFORMS)

    if not unloaded:
        return False

    syslog_forwarder = data.get(SYSLOG_FORWARDER_KEY)
    if syslog_forwarder is not None:
        await syslog_forwarder.async_stop()

    for coordinator in (
        deco_coordinator,
        clients_coordinator,
        mobile_coordinator,
        reservations_coordinator,
        data.get(COORDINATOR_MODE_KEY),
        data.get(LED_STATUS_KEY),
        wireless_coordinator,
        *data.get(SATELLITE_PERFORMANCE_KEY, {}).values(),
    ):
        if coordinator is not None:
            await coordinator.async_shutdown()

    if deco_coordinator is not None:
        await deco_coordinator.async_close()
    if clients_coordinator is not None:
        await clients_coordinator.async_close()
    if deco_coordinator is not None:
        await deco_coordinator.api.async_logout()

    hass.data[DOMAIN].pop(config_entry.entry_id, None)

    return True


async def update_listener(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Update options."""
    _LOGGER.debug("update_listener: Reloading %s", config_entry.entry_id)
    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Delete stored state when an entry is deleted."""
    async_remove_wifi_runtime(hass, config_entry.entry_id)
    async_remove_main_tls_repair(hass, config_entry.entry_id)
    await async_remove_syslog_store(hass, config_entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: ConfigEntry, device_entry: DeviceEntry
) -> bool:
    """Allow removal of old client devices when MAC linking is disabled."""
    if config_entry.data.get(CONF_LINK_CLIENT_DEVICES, DEFAULT_LINK_CLIENT_DEVICES):
        return False
    return not any(domain == DOMAIN for domain, _ in device_entry.identifiers)


async def async_migrate_entry(hass, config_entry: ConfigEntry):
    """Migrate old entry."""
    _LOGGER.debug("Migrating from version %s", config_entry.version)

    new = {**config_entry.data}
    version = config_entry.version

    if version == 1:
        version = 2
        new[CONF_VERIFY_SSL] = True

    if version == 2:
        version = 3
        new[CONF_TIMEOUT_ERROR_RETRIES] = DEFAULT_TIMEOUT_ERROR_RETRIES

    if version == 3:
        version = 4
        new[CONF_TIMEOUT_SECONDS] = DEFAULT_TIMEOUT_SECONDS

    if version == 4:
        version = 5
        new[CONF_CLIENT_PREFIX] = ""
        new[CONF_CLIENT_POSTFIX] = ""
        new[CONF_DECO_PREFIX] = ""
        new[CONF_DECO_POSTFIX] = DEFAULT_DECO_POSTFIX

    if version == 5:
        version = 6
        new[CONF_HOST] = f"http://{new[CONF_HOST]}"

    if version == 6:
        version = 7
        new[CONF_LINK_CLIENT_DEVICES] = DEFAULT_LINK_CLIENT_DEVICES

    hass.config_entries.async_update_entry(config_entry, data=new, version=version)

    _LOGGER.info("Migration to version %s successful", version)

    return True
