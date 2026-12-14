"""Read the Deco operating mode independently of normal polling."""

from datetime import timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from .const import DOMAIN
from .const import OPERATING_MODE_UNKNOWN
from .coordinator import TplinkDecoUpdateCoordinator

_LOGGER = logging.getLogger(__name__)


class TplinkDecoModeUpdateCoordinator(DataUpdateCoordinator[tuple[str | None, str]]):
    """Keep the mode reading scoped to the main Deco it represents."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        decos: TplinkDecoUpdateCoordinator,
    ) -> None:
        self._decos = decos
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN}-operating-mode",
            update_interval=timedelta(minutes=5),
            always_update=False,
        )

    async def _async_update_data(self) -> tuple[str | None, str]:
        if self._decos.paused and self.data is not None:
            return self.data
        master = self._decos.data.master_deco
        if master is None or master.online is not True or self._decos.paused:
            return None, OPERATING_MODE_UNKNOWN
        return master.mac, await self._decos.api.async_get_operating_mode()
