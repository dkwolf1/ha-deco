"""TP-Link Deco."""

from dataclasses import dataclass
import logging
from typing import Any
from typing import Callable

from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor import SensorEntityDescription
from homeassistant.components.sensor.const import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.components.sensor.const import SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.const import UnitOfDataRate
from homeassistant.const import UnitOfFrequency
from homeassistant.const import UnitOfInformation
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import normalize_mac
from .const import COORDINATOR_CLIENTS_KEY
from .const import COORDINATOR_DECOS_KEY
from .const import COORDINATOR_MOBILE_KEY
from .const import COORDINATOR_MODE_KEY
from .const import COORDINATOR_RESERVATIONS_KEY
from .const import COORDINATOR_WIRELESS_KEY
from .const import DOMAIN
from .const import LED_STATUS_KEY
from .const import MESH_HEALTH_KEY
from .const import OPERATING_MODE_ACCESS_POINT
from .const import OPERATING_MODE_ROUTER
from .const import OPERATING_MODE_UNKNOWN
from .const import SATELLITE_PERFORMANCE_KEY
from .const import SIGNAL_DECO_ADDED
from .const import WIFI_OPTIMIZATION_KEY
from .coordinator import TpLinkDeco
from .coordinator import TplinkDecoClientUpdateCoordinator
from .coordinator import TplinkDecoUpdateCoordinator
from .device import create_device_info
from .device import deco_backhaul_type
from .led_status import DecoLedModeSensor
from .mesh_health import DecoMeshHealthSensor
from .mobile import TplinkDecoMobileDataUpdateCoordinator
from .operating_mode import TplinkDecoModeUpdateCoordinator
from .reservations import TplinkDecoReservationsUpdateCoordinator
from .satellite_performance import satellite_performance_sensors
from .wifi_optimization import DecoWifiAdviceSensor
from .wireless import TplinkDecoWirelessUpdateCoordinator
from .wireless import WIRELESS_CHANNEL_BANDS

_LOGGER: logging.Logger = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class TplinkDecoDiagnosticSensorDescription(SensorEntityDescription):
    """Description of a TP-Link Deco diagnostic sensor."""

    value_fn: Callable[[TpLinkDeco], Any]


@dataclass(frozen=True, kw_only=True)
class TplinkCoordinatorHealthSensorDescription(SensorEntityDescription):
    """Description of a coordinator health sensor."""

    coordinator_key: str
    value_fn: Callable[[Any], Any]


DIAGNOSTIC_SENSOR_DESCRIPTIONS: tuple[TplinkDecoDiagnosticSensorDescription, ...] = (
    TplinkDecoDiagnosticSensorDescription(
        key="ip_address",
        name="IP address",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda deco: deco.ip_address,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="bssid_2_4ghz",
        name="BSSID 2.4 GHz",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda deco: deco.bssid_band2_4,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="bssid_5ghz",
        name="BSSID 5 GHz",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda deco: deco.bssid_band5,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="connection_type",
        name="Backhaul type",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=deco_backhaul_type,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="backhaul_speed",
        name="Backhaul speed",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        value_fn=lambda deco: deco.backhaul_speed,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="backhaul_max_speed",
        name="Backhaul max speed",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        value_fn=lambda deco: deco.backhaul_max_speed,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="cpu_usage",
        name="CPU usage",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda deco: deco.cpu_usage,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="cpu_usage_raw",
        name="CPU usage raw",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda deco: deco.cpu_usage_raw,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="mem_usage",
        name="Memory usage",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda deco: deco.mem_usage,
    ),
    TplinkDecoDiagnosticSensorDescription(
        key="mem_usage_raw",
        name="Memory usage raw",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda deco: deco.mem_usage_raw,
    ),
)


COORDINATOR_HEALTH_SENSOR_DESCRIPTIONS: tuple[
    TplinkCoordinatorHealthSensorDescription, ...
] = (
    TplinkCoordinatorHealthSensorDescription(
        key="deco_last_successful_update",
        name="Deco last successful update",
        coordinator_key=COORDINATOR_DECOS_KEY,
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda coordinator: coordinator.health.last_successful_update,
    ),
    TplinkCoordinatorHealthSensorDescription(
        key="deco_response_time",
        name="Deco API response time",
        coordinator_key=COORDINATOR_DECOS_KEY,
        device_class=SensorDeviceClass.DURATION,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda coordinator: coordinator.health.response_time_ms,
    ),
    TplinkCoordinatorHealthSensorDescription(
        key="deco_last_error",
        name="Deco last error",
        coordinator_key=COORDINATOR_DECOS_KEY,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda coordinator: coordinator.health.last_error,
    ),
    TplinkCoordinatorHealthSensorDescription(
        key="client_last_successful_update",
        name="Client last successful update",
        coordinator_key=COORDINATOR_CLIENTS_KEY,
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda coordinator: coordinator.health.last_successful_update,
    ),
    TplinkCoordinatorHealthSensorDescription(
        key="client_response_time",
        name="Client API response time",
        coordinator_key=COORDINATOR_CLIENTS_KEY,
        device_class=SensorDeviceClass.DURATION,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        native_unit_of_measurement=UnitOfTime.MILLISECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda coordinator: coordinator.health.response_time_ms,
    ),
    TplinkCoordinatorHealthSensorDescription(
        key="client_timeout_count",
        name="Client timeouts",
        coordinator_key=COORDINATOR_CLIENTS_KEY,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda coordinator: coordinator.health.timeout_count,
    ),
    TplinkCoordinatorHealthSensorDescription(
        key="client_query_mode",
        name="Client query mode",
        coordinator_key=COORDINATOR_CLIENTS_KEY,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda coordinator: coordinator.client_query_mode,
    ),
    TplinkCoordinatorHealthSensorDescription(
        key="client_last_error",
        name="Client last error",
        coordinator_key=COORDINATOR_CLIENTS_KEY,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value_fn=lambda coordinator: coordinator.health.last_error,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities
):
    """Setup sensor platform."""
    data = hass.data[DOMAIN][entry.entry_id]
    coordinator_decos = data[COORDINATOR_DECOS_KEY]
    coordinator_clients = data[COORDINATOR_CLIENTS_KEY]
    coordinator_mobile = data[COORDINATOR_MOBILE_KEY]
    coordinator_mode = data.get(COORDINATOR_MODE_KEY)
    coordinator_reservations = data[COORDINATOR_RESERVATIONS_KEY]
    coordinator_wireless = data.get(COORDINATOR_WIRELESS_KEY)
    registry = er.async_get(hass)
    for coordinator in data.get(SATELLITE_PERFORMANCE_KEY, {}).values():
        async_add_entities(satellite_performance_sensors(coordinator))

    def add_sensors_for_deco(
        deco: TpLinkDeco | None,
        directions: tuple[str, ...] = ("down", "up"),
    ):
        name_prefix = "Total" if deco is None else deco.name
        unique_id_prefix = (
            f"{coordinator_decos.data.master_deco.mac}_total"
            if deco is None
            else deco.mac
        )

        entities = [
            TplinkTotalClientDataRateSensor(
                coordinator_decos,
                coordinator_clients,
                f"{name_prefix} {direction.title()}",
                f"{unique_id_prefix}_{direction}",
                f"{direction}_kilobytes_per_s",
                deco,
            )
            for direction in directions
        ]

        if deco is not None:
            for description in DIAGNOSTIC_SENSOR_DESCRIPTIONS:
                value = description.value_fn(deco)

                if value is None or value == "" or value == []:
                    continue

                entities.append(
                    TplinkDecoDiagnosticSensor(
                        coordinator_decos,
                        deco.mac,
                        description,
                    )
                )

        async_add_entities(entities)

    tracked_decos = set()
    client_count_tracked_decos = set()
    totals_added: set[str] = set()
    health_added = False
    tracked_mode_decos = set()

    @callback
    def add_mode_sensor():
        master = coordinator_decos.data.master_deco
        if (
            coordinator_mode is None
            or master is None
            or master.mac in tracked_mode_decos
        ):
            return
        tracked_mode_decos.add(master.mac)
        async_add_entities(
            [TplinkDecoOperatingModeSensor(coordinator_mode, coordinator_decos, master)]
        )

    if coordinator_mode is not None:
        entry.async_on_unload(coordinator_mode.async_add_listener(add_mode_sensor))

    @callback
    def add_master_sensors():
        """Add master diagnostics and the applicable throughput totals."""
        nonlocal health_added
        master = coordinator_decos.data.master_deco
        if master is None:
            return
        add_mode_sensor()

        if not health_added:
            async_add_entities(
                TplinkCoordinatorHealthSensor(
                    coordinator_decos,
                    data[description.coordinator_key],
                    master.mac,
                    description,
                )
                for description in COORDINATOR_HEALTH_SENSOR_DESCRIPTIONS
            )
            health_added = True

        if len(totals_added) == 2:
            return
        has_satellite = any(
            mac != master.mac and not deco.master
            for mac, deco in coordinator_decos.data.decos.items()
        )
        directions = []
        for direction in ("down", "up"):
            if direction in totals_added:
                continue
            if not has_satellite:
                # Keep registered totals usable after upgrading a standalone setup.
                entity_id = registry.async_get_entity_id(
                    SENSOR_DOMAIN, DOMAIN, f"{master.mac}_total_{direction}"
                )
                existing = registry.async_get(entity_id) if entity_id else None
                if existing is None or existing.config_entry_id != entry.entry_id:
                    continue
            directions.append(direction)
        if directions:
            add_sensors_for_deco(None, tuple(directions))
            totals_added.update(directions)

    @callback
    def add_untracked_deco_sensors():
        """Add sensor entities for newly discovered Decos."""
        add_master_sensors()

        for mac, deco in coordinator_decos.data.decos.items():
            if mac in tracked_decos:
                continue

            _LOGGER.debug(
                "add_untracked_deco_sensors: Adding deco sensors for mac=%s", deco.mac
            )
            add_sensors_for_deco(deco)
            tracked_decos.add(mac)

    add_untracked_deco_sensors()

    @callback
    def add_untracked_client_count_sensors():
        """Add client count sensors after the first successful client refresh."""
        if not coordinator_clients.has_successful_refresh:
            return

        entities = []
        for mac in coordinator_decos.data.decos:
            if mac in client_count_tracked_decos:
                continue

            entities.append(
                TplinkDecoClientCountSensor(
                    coordinator_decos,
                    coordinator_clients,
                    mac,
                )
            )
            client_count_tracked_decos.add(mac)

        if entities:
            async_add_entities(entities)

    coordinator_clients.on_close(
        coordinator_clients.async_add_listener(add_untracked_client_count_sensors)
    )
    add_untracked_client_count_sensors()

    coordinator_decos.on_close(
        async_dispatcher_connect(hass, SIGNAL_DECO_ADDED, add_untracked_deco_sensors)
    )
    entry.async_on_unload(coordinator_decos.async_add_listener(add_master_sensors))

    mobile_data_sensor_added = False

    @callback
    def add_mobile_data_usage_sensor() -> None:
        """Add the optional mobile usage sensor after feature detection."""
        nonlocal mobile_data_sensor_added
        master_deco = coordinator_decos.data.master_deco
        if (
            mobile_data_sensor_added
            or coordinator_mobile.data is None
            or master_deco is None
        ):
            return

        async_add_entities(
            [
                TplinkMobileDataUsageSensor(
                    coordinator_decos,
                    coordinator_mobile,
                    master_deco.mac,
                )
            ]
        )
        mobile_data_sensor_added = True

    entry.async_on_unload(
        coordinator_mobile.async_add_listener(add_mobile_data_usage_sensor)
    )
    add_mobile_data_usage_sensor()

    reservations_sensor_added = False

    @callback
    def add_address_reservations_sensor() -> None:
        """Add the reservation sensor once the table has been read."""
        nonlocal reservations_sensor_added
        master_deco = coordinator_decos.data.master_deco
        if (
            reservations_sensor_added
            or coordinator_reservations.data is None
            or master_deco is None
        ):
            return

        async_add_entities(
            [
                TplinkAddressReservationsSensor(
                    coordinator_decos,
                    coordinator_clients,
                    coordinator_reservations,
                    master_deco.mac,
                )
            ]
        )
        reservations_sensor_added = True

    entry.async_on_unload(
        coordinator_reservations.async_add_listener(add_address_reservations_sensor)
    )
    add_address_reservations_sensor()

    tracked_channels = set()

    @callback
    def add_wireless_channel_sensors():
        """Discover channel sensors from the existing wireless poll."""
        master = coordinator_decos.data.master_deco
        if (
            master is None
            or not coordinator_wireless.last_update_success
            or master.mac != coordinator_wireless.channel_master_mac
        ):
            return
        entities = []
        for band, values in coordinator_wireless.channels.items():
            for value_key, sensor_type in (
                ("channel", TplinkDecoWirelessChannelSensor),
                ("channel_width_mhz", TplinkDecoWirelessChannelWidthSensor),
            ):
                key = (master.mac, band, value_key)
                if value_key not in values or key in tracked_channels:
                    continue
                entities.append(
                    sensor_type(coordinator_wireless, coordinator_decos, master, band)
                )
                tracked_channels.add(key)
        if entities:
            async_add_entities(entities)

    if coordinator_wireless is not None:
        entry.async_on_unload(
            coordinator_wireless.async_add_listener(add_wireless_channel_sensors)
        )
        coordinator_decos.on_close(
            async_dispatcher_connect(
                hass, SIGNAL_DECO_ADDED, add_wireless_channel_sensors
            )
        )
        add_wireless_channel_sensors()
    if (wifi := data.get(WIFI_OPTIMIZATION_KEY)) is not None:
        async_add_entities([DecoWifiAdviceSensor(wifi, entry.entry_id)])
    if (led := data.get(LED_STATUS_KEY)) is not None:
        tracked_leds = set()

        @callback
        def add_led_sensors():
            entities = []
            for deco in coordinator_decos.data.decos.values():
                mac = normalize_mac(deco.mac)
                if mac in (led.data or {}) and mac not in tracked_leds:
                    tracked_leds.add(mac)
                    entities.append(DecoLedModeSensor(led, deco))
            if entities:
                async_add_entities(entities)

        entry.async_on_unload(led.async_add_listener(add_led_sensors))
        add_led_sensors()
    if (health := data.get(MESH_HEALTH_KEY)) is not None:
        async_add_entities([DecoMeshHealthSensor(health)])


class TplinkDecoOperatingModeSensor(CoordinatorEntity, SensorEntity):
    """Expose the operating mode on the mesh's primary node."""

    _attr_has_entity_name = True
    _attr_translation_key = "operating_mode"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [
        OPERATING_MODE_ROUTER,
        OPERATING_MODE_ACCESS_POINT,
        OPERATING_MODE_UNKNOWN,
    ]

    def __init__(
        self,
        coordinator: TplinkDecoModeUpdateCoordinator,
        decos: TplinkDecoUpdateCoordinator,
        master: TpLinkDeco,
    ) -> None:
        super().__init__(coordinator)
        self._decos = decos
        self._master_mac = master.mac
        self._attr_unique_id = f"{master.mac}_operating_mode"
        self._attr_device_info = create_device_info(master, master, decos)

    @property
    def available(self) -> bool:
        master = self._decos.data.master_deco
        return (
            super().available and master is not None and master.mac == self._master_mac
        )

    @property
    def native_value(self) -> str:
        reading = self.coordinator.data
        if reading is None or reading[0] != self._master_mac:
            return OPERATING_MODE_UNKNOWN
        return reading[1]


class TplinkDecoWirelessChannelSensor(CoordinatorEntity, SensorEntity):
    """Expose a reported Wi-Fi channel on the main Deco."""

    _attr_has_entity_name = True
    _attr_translation_key = "wifi_channel"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:wifi"
    _value_key = "channel"

    def __init__(
        self,
        coordinator: TplinkDecoWirelessUpdateCoordinator,
        deco_coordinator: TplinkDecoUpdateCoordinator,
        master: TpLinkDeco,
        band: str,
    ) -> None:
        super().__init__(coordinator)
        self._deco_coordinator = deco_coordinator
        self._master_mac = master.mac
        self._band = band
        self._attr_unique_id = f"{master.mac}_{self.translation_key}_{band}"
        self._attr_translation_placeholders = {"band": WIRELESS_CHANNEL_BANDS[band]}
        self._attr_device_info = create_device_info(master, master, deco_coordinator)

    @property
    def available(self) -> bool:
        master = self._deco_coordinator.data.master_deco
        return (
            super().available
            and master is not None
            and master.mac == self._master_mac
            and self.coordinator.channel_master_mac == self._master_mac
            and self.native_value is not None
        )

    @property
    def native_value(self) -> int | None:
        return self.coordinator.channels.get(self._band, {}).get(self._value_key)

    @property
    def extra_state_attributes(self) -> dict[str, int] | None:
        if self._value_key != "channel" or not self.available:
            return None
        values = self.coordinator.channels[self._band]
        return {key: value for key, value in values.items() if key != "channel"} or None


class TplinkDecoWirelessChannelWidthSensor(TplinkDecoWirelessChannelSensor):
    """Expose the reported Wi-Fi channel width without another request."""

    _attr_translation_key = "wifi_channel_width"
    _attr_native_unit_of_measurement = UnitOfFrequency.MEGAHERTZ
    _value_key = "channel_width_mhz"


class TplinkTotalClientDataRateSensor(CoordinatorEntity, SensorEntity):
    """TP-Link total client data rate sensor entity."""

    def __init__(
        self,
        coordinator_decos: TplinkDecoUpdateCoordinator,
        coordinator_clients: TplinkDecoClientUpdateCoordinator,
        name: str,
        unique_id: str,
        client_attribute: str,
        deco: TpLinkDeco | None,
    ) -> None:
        self._coordinator_decos = coordinator_decos
        self._client_attribute = client_attribute
        self._deco = deco

        self._attr_device_class = SensorDeviceClass.DATA_RATE
        self._attr_name = name
        self._attr_native_unit_of_measurement = UnitOfDataRate.KILOBYTES_PER_SECOND
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_unique_id = unique_id
        super().__init__(coordinator_clients)
        self._update_state()

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        master_deco = self._coordinator_decos.data.master_deco
        return create_device_info(
            self._deco or master_deco, master_deco, self._coordinator_decos
        )

    @callback
    async def async_on_demand_update(self):
        """Request update from coordinator."""
        await self.coordinator.async_request_refresh()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_state()
        self.async_write_ha_state()

    def _update_state(self) -> None:
        """Handle updated data from the coordinator."""
        state = 0.0
        for client in self.coordinator.data.values():
            if client.online and (
                self._deco is None or client.deco_mac == self._deco.mac
            ):
                state += getattr(client, self._client_attribute)
        self._attr_native_value = state


class TplinkMobileDataUsageSensor(CoordinatorEntity, SensorEntity):
    """Monthly mobile data usage reported by supported Deco firmware."""

    _attr_has_entity_name = True
    _attr_name = "Mobile data usage"
    _attr_device_class = SensorDeviceClass.DATA_SIZE
    _attr_native_unit_of_measurement = UnitOfInformation.KIBIBYTES
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(
        self,
        coordinator_decos: TplinkDecoUpdateCoordinator,
        coordinator_mobile: TplinkDecoMobileDataUpdateCoordinator,
        master_deco_mac: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator_mobile)
        self._coordinator_decos = coordinator_decos
        self._master_deco_mac = master_deco_mac
        self._attr_unique_id = f"{master_deco_mac}_mobile_data_usage"

    @property
    def device_info(self) -> DeviceInfo:
        """Attach the sensor to the master Deco."""
        master_deco = self._coordinator_decos.data.decos[self._master_deco_mac]
        return create_device_info(master_deco, master_deco, self._coordinator_decos)

    @property
    def native_value(self) -> int | None:
        """Return the monthly usage in KiB."""
        return self.coordinator.data


class TplinkAddressReservationsSensor(CoordinatorEntity, SensorEntity):
    """DHCP address reservations: count as state, table as attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "address_reservations"
    _attr_icon = "mdi:ip-network"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _unrecorded_attributes = frozenset({"reservations"})

    def __init__(
        self,
        coordinator_decos: TplinkDecoUpdateCoordinator,
        coordinator_clients: TplinkDecoClientUpdateCoordinator,
        coordinator_reservations: TplinkDecoReservationsUpdateCoordinator,
        master_deco_mac: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator_reservations)
        self._coordinator_decos = coordinator_decos
        self._coordinator_clients = coordinator_clients
        self._master_deco_mac = master_deco_mac
        self._attr_unique_id = f"{master_deco_mac}_address_reservations"

    @property
    def device_info(self) -> DeviceInfo:
        """Attach the sensor to the master Deco."""
        master_deco = self._coordinator_decos.data.decos[self._master_deco_mac]
        return create_device_info(master_deco, master_deco, self._coordinator_decos)

    @property
    def available(self) -> bool:
        """Return whether the reservation table is known."""
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> int | None:
        """Return the number of reservations."""
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data["reservations"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the reservation table with names the Deco knows."""
        data = self.coordinator.data or {}
        names = {
            normalize_mac(mac): client.name
            for mac, client in (self._coordinator_clients.data or {}).items()
        }
        return {
            "max_count": data.get("max_count"),
            "reservations": [
                {**entry, "name": names.get(entry["mac"])}
                for entry in data.get("reservations", [])
            ],
        }


class TplinkDecoClientCountSensor(CoordinatorEntity, SensorEntity):
    """TP-Link Deco connected client count sensor."""

    _attr_has_entity_name = True
    _attr_name = "Connected clients"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator_decos: TplinkDecoUpdateCoordinator,
        coordinator_clients: TplinkDecoClientUpdateCoordinator,
        deco_mac: str,
    ) -> None:
        self._coordinator_decos = coordinator_decos
        self._deco_mac = deco_mac
        self._attr_unique_id = f"{deco_mac}_client_count"
        super().__init__(coordinator_clients)
        self._update_state()

    async def async_added_to_hass(self) -> None:
        """Update state after the coordinator listener is registered."""
        await super().async_added_to_hass()
        self._update_state()

    @property
    def _deco(self) -> TpLinkDeco:
        """Return current deco object."""
        return self._coordinator_decos.data.decos[self._deco_mac]

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        return create_device_info(
            self._deco,
            self._coordinator_decos.data.master_deco,
            self._coordinator_decos,
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._update_state()
        self.async_write_ha_state()

    def _update_state(self) -> None:
        """Update sensor state."""
        count = 0
        for client in self.coordinator.data.values():
            if client.deco_mac == self._deco_mac and client.online:
                count += 1
        self._attr_native_value = count


class TplinkDecoDiagnosticSensor(CoordinatorEntity, SensorEntity):
    """TP-Link Deco diagnostic sensor entity."""

    entity_description: TplinkDecoDiagnosticSensorDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator_decos: TplinkDecoUpdateCoordinator,
        deco_mac: str,
        description: TplinkDecoDiagnosticSensorDescription,
    ) -> None:
        super().__init__(coordinator_decos)
        self._deco_mac = deco_mac
        self.entity_description = description
        self._attr_unique_id = f"{deco_mac}_{description.key}"
        self._attr_has_entity_name = True

    @property
    def _deco(self) -> TpLinkDeco:
        """Return current deco object."""
        return self.coordinator.data.decos[self._deco_mac]

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info."""
        return create_device_info(
            self._deco, self.coordinator.data.master_deco, self.coordinator
        )

    @property
    def native_value(self):
        value = self.entity_description.value_fn(self._deco)
        if value is None or value == "" or value == []:
            return None
        return value


class TplinkCoordinatorHealthSensor(CoordinatorEntity, SensorEntity):
    """TP-Link Deco coordinator health sensor entity."""

    entity_description: TplinkCoordinatorHealthSensorDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator_decos: TplinkDecoUpdateCoordinator,
        coordinator,
        master_deco_mac: str,
        description: TplinkCoordinatorHealthSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self._coordinator_decos = coordinator_decos
        self._master_deco_mac = master_deco_mac
        self.entity_description = description
        self._attr_unique_id = f"{master_deco_mac}_{description.key}"

    @property
    def available(self) -> bool:
        """Keep health diagnostics available when an update fails."""
        return True

    @property
    def device_info(self) -> DeviceInfo:
        """Return device info for the master Deco."""
        master_deco = self._coordinator_decos.data.decos[self._master_deco_mac]
        return create_device_info(master_deco, master_deco, self._coordinator_decos)

    @property
    def native_value(self):
        """Return the current coordinator health value."""
        return self.entity_description.value_fn(self.coordinator)
