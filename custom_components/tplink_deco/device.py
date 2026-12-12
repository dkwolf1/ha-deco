"""TP-Link Deco."""

from homeassistant.helpers import device_registry
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN
from .coordinator import TpLinkDeco


def deco_mac_from_identifiers(identifiers) -> str | None:
    """Return the Deco MAC of a device from its registry identifiers."""
    return next(
        (identifier[1] for identifier in identifiers if identifier[0] == DOMAIN),
        None,
    )


def deco_backhaul_type(deco: TpLinkDeco) -> str | None:
    """Return the reported connection type without inferring the backhaul."""
    value = deco.connection_type
    values = value if isinstance(value, list) else [value]
    bands = ", ".join(
        band.strip() for band in values if isinstance(band, str) and band.strip()
    )
    return bands or None


def create_device_info(
    deco: TpLinkDeco,
    master_deco: TpLinkDeco,
    coordinator: DataUpdateCoordinator | None = None,
) -> DeviceInfo:
    """Return device info."""
    if deco is None:
        return None
    link = {}
    if master_deco is not None and deco != master_deco:
        if not hasattr(device_registry, "async_get_device_id_by_identifier"):
            # Compatibility with Home Assistant versions before via_device_id.
            link["via_device"] = (DOMAIN, master_deco.mac)
        elif coordinator is not None:
            master_device_id = (
                device_registry.async_get(coordinator.hass)
                .async_get_or_create(
                    config_entry_id=coordinator.config_entry.entry_id,
                    identifiers={(DOMAIN, master_deco.mac)},
                    name=f"{master_deco.name} Deco",
                    manufacturer="TP-Link Deco",
                    model=master_deco.device_model,
                    sw_version=master_deco.sw_version,
                    hw_version=master_deco.hw_version,
                )
                .id
            )
            link["via_device_id"] = master_device_id

    return DeviceInfo(
        identifiers={(DOMAIN, deco.mac)},
        name=f"{deco.name} Deco",
        manufacturer="TP-Link Deco",
        model=deco.device_model,
        sw_version=deco.sw_version,
        hw_version=deco.hw_version,
        **link,
    )
