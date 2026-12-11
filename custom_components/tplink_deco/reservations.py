"""Optional DHCP address reservation coordinator for TP-Link Deco."""

from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed

from .api import TplinkDecoApi
from .api import normalize_mac
from .const import DOMAIN
from .coordinator import TplinkDecoUpdateCoordinator
from .coordinator import async_call_and_propagate_config_error
from .exceptions import UnexpectedApiException

_LOGGER: logging.Logger = logging.getLogger(__name__)
RESERVATIONS_UPDATE_INTERVAL = timedelta(minutes=5)


class TplinkDecoReservationsUpdateCoordinator(
    DataUpdateCoordinator[dict[str, Any] | None]
):
    """Fetch the DHCP address reservations without affecting normal polling.

    Data is None until the table has been read once. If the firmware rejects
    the first request, the feature is treated as unsupported: data stays None,
    no entity is created and polling stops until the entry is reloaded or
    polling is resumed.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        api: TplinkDecoApi,
        config_entry: ConfigEntry | None,
        deco_coordinator: TplinkDecoUpdateCoordinator,
    ) -> None:
        """Initialize the coordinator."""
        self.api = api
        self._deco_coordinator = deco_coordinator
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}-address-reservations",
            update_interval=RESERVATIONS_UPDATE_INTERVAL,
        )
        self.data = None

    async def _async_update_data(self) -> dict[str, Any] | None:
        """Fetch the reservation table when polling is active."""
        if self._deco_coordinator.paused:
            _LOGGER.debug("Address reservation polling is paused")
            return self.data

        try:
            data = await async_call_and_propagate_config_error(
                self.api.async_list_address_reservations
            )
        except UnexpectedApiException as err:
            if self.data is not None:
                raise UpdateFailed(
                    f"Address reservation request failed: {err}"
                ) from err
            # Never read successfully: the firmware does not offer the table.
            _LOGGER.debug(
                "Address reservations are not available, polling stopped: %s", err
            )
            self.update_interval = None
            return None
        self.update_interval = RESERVATIONS_UPDATE_INTERVAL
        return data

    def reserved_ip_for(self, mac: object) -> str | None:
        """Return the reserved IP address for a client MAC, if any."""
        key = normalize_mac(mac)
        if key is None or not self.data:
            return None
        for entry in self.data["reservations"]:
            if entry["mac"] == key:
                return entry["ip"]
        return None
