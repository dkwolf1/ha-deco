"""On-demand ICMP diagnostics for one Deco mesh."""

import asyncio
from datetime import datetime
from ipaddress import ip_address

from homeassistant.components.button import ButtonEntity
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import ServiceResponse
from homeassistant.core import callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.util import dt as dt_util
from icmplib import ICMPLibError
from icmplib import async_ping

from .coordinator import TpLinkDeco
from .coordinator import TplinkDecoUpdateCoordinator
from .device import create_device_info
from .device import deco_backhaul_type

PING_COUNT = 5
MAX_CONCURRENT_PROBES = 4
RESTORED_RESULT_KEYS = ("status", "nodes_total", "nodes_responding", "nodes")
BACKHAUL_LABELS = {
    "wired": "LAN",
    "ethernet": "LAN",
    "lan": "LAN",
    "band2_4": "2.4 GHz",
    "band5": "5 GHz",
    "band5_1": "5 GHz",
    "band5_2": "5 GHz",
    "band6": "6 GHz",
}


def _connection_labels(backhaul: str | None) -> list[str]:
    """Translate reported backhaul values, without guessing missing bands."""
    labels = {
        BACKHAUL_LABELS[token]
        for value in (backhaul or "").split(",")
        if (token := value.strip().lower()) in BACKHAUL_LABELS
    }
    return [label for label in ("LAN", "2.4 GHz", "5 GHz", "6 GHz") if label in labels]


def _probe_address(value: str | None) -> str | None:
    if not value:
        return None
    try:
        address = ip_address(value)
    except ValueError:
        return None
    if address.is_unspecified or address.is_loopback or address.is_multicast:
        return None
    if str(address) == "255.255.255.255":
        return None
    return str(address)


async def _async_probe(
    address: str | None, limit: asyncio.Semaphore
) -> ServiceResponse:
    if address is None:
        return {"status": "no_address"}
    try:
        async with limit, asyncio.timeout(8):
            host = await async_ping(
                address, count=PING_COUNT, interval=0.25, timeout=1, privileged=False
            )
    except (ICMPLibError, OSError, TimeoutError):
        return {"status": "probe_unavailable"}
    if not host.packets_sent:
        return {"status": "probe_unavailable"}
    sent = host.packets_sent
    received = host.packets_received
    return {
        "status": "replied" if received else "no_reply",
        "packets_sent": sent,
        "packets_received": received,
        "packets_missed": sent - received,
        "packet_loss_percent": round(100 * (sent - received) / sent, 1),
        "average_latency_ms": host.avg_rtt if received else None,
    }


class DecoMeshHealth:
    """Keep the last check and prevent overlapping checks for this entry."""

    def __init__(self, coordinator: TplinkDecoUpdateCoordinator) -> None:
        self.coordinator = coordinator
        self.entry_id = coordinator.config_entry.entry_id
        self.signal = f"tplink_deco_mesh_health_{self.entry_id}"
        self.checked_at: datetime | None = None
        self.result: ServiceResponse | None = None
        self.running = False

    @property
    def device_info(self) -> DeviceInfo | None:
        master = self.coordinator.data.master_deco
        return create_device_info(master, master, self.coordinator)

    def restore(self, checked_at: datetime, attributes: dict) -> None:
        """Restore the last completed check after a restart or reload."""
        if self.checked_at is not None:
            return
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=dt_util.UTC)
        self.checked_at = checked_at
        self.result = {
            "checked_at": checked_at.isoformat(),
            **{
                key: attributes[key]
                for key in RESTORED_RESULT_KEYS
                if key in attributes
            },
        }

    async def async_check(self) -> ServiceResponse:
        """Check the current snapshot without refreshing or changing the router."""
        if self.running:
            return {"status": "running"}

        data = self.coordinator.data
        master = data.master_deco
        decos = list(data.decos.values())
        if master is not None and not any(deco.mac == master.mac for deco in decos):
            decos.insert(0, master)
        limit = asyncio.Semaphore(MAX_CONCURRENT_PROBES)

        async def check_node(
            deco: TpLinkDeco, role: str, address: str | None, backhaul: str | None
        ) -> ServiceResponse:
            node = {
                "mac": deco.mac,
                "name": deco.name or deco.mac,
                "role": role,
                "connections": _connection_labels(backhaul),
            }
            if backhaul is not None:
                node["backhaul"] = backhaul
            return {**node, **await _async_probe(address, limit)}

        self.running = True
        try:
            nodes = await asyncio.gather(
                *(
                    check_node(
                        deco,
                        "main" if deco.master or deco is master else "satellite",
                        _probe_address(deco.ip_address),
                        deco_backhaul_type(deco),
                    )
                    for deco in decos
                )
            )
            self.checked_at = dt_util.utcnow()
            self.result = {
                "status": "completed" if nodes else "no_nodes",
                "checked_at": self.checked_at.isoformat(),
                "nodes_total": len(nodes),
                "nodes_responding": sum(node["status"] == "replied" for node in nodes),
                "nodes": nodes,
            }
            async_dispatcher_send(self.coordinator.hass, self.signal)
            return self.result
        finally:
            self.running = False


class DecoMeshHealthButton(ButtonEntity):
    """Check the mesh from the main Deco's device page."""

    _attr_has_entity_name = True
    _attr_translation_key = "mesh_health_check"
    _attr_icon = "mdi:lan-check"

    def __init__(self, health: DecoMeshHealth) -> None:
        self.health = health
        self._attr_unique_id = f"{health.entry_id}_mesh_health_check"

    @property
    def device_info(self) -> DeviceInfo | None:
        return self.health.device_info

    async def async_press(self) -> None:
        await self.health.async_check()


class DecoMeshHealthSensor(RestoreEntity, SensorEntity):
    """Show when this mesh was last checked, with node results as attributes."""

    _attr_has_entity_name = True
    _attr_translation_key = "mesh_health_last_check"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_should_poll = False

    def __init__(self, health: DecoMeshHealth) -> None:
        self.health = health
        self._attr_unique_id = f"{health.entry_id}_mesh_health_last_check"

    @property
    def device_info(self) -> DeviceInfo | None:
        return self.health.device_info

    @property
    def native_value(self) -> datetime | None:
        return self.health.checked_at

    @property
    def extra_state_attributes(self) -> ServiceResponse | None:
        if self.health.result is None:
            return None
        return {
            key: value
            for key, value in self.health.result.items()
            if key != "checked_at"
        }

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self._async_restore_last_check()
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.health.signal, self._async_changed)
        )

    async def _async_restore_last_check(self) -> None:
        """Keep showing the last check, which only runs when requested."""
        if self.health.checked_at is not None:
            return
        last_state = await self.async_get_last_state()
        if last_state is None or last_state.state in (
            STATE_UNKNOWN,
            STATE_UNAVAILABLE,
        ):
            return
        if (checked_at := dt_util.parse_datetime(last_state.state)) is None:
            return
        self.health.restore(checked_at, last_state.attributes)

    @callback
    def _async_changed(self) -> None:
        self.async_write_ha_state()
