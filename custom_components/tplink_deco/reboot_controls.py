"""Confirmed reboot controls scoped to one Deco integration entry."""

from time import monotonic

from homeassistant.components.button import ButtonDeviceClass
from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .device import create_device_info

CONFIRM_SECONDS = 30
RECOVERY_DELAYS = (15, 45, 90)


def _error(key: str, **placeholders: str) -> HomeAssistantError:
    return HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders,
    )


class DecoRebootControls:
    """Keep confirmation and recovery local to the owning entry."""

    def __init__(self, hass, entry, coordinator):
        self.hass = hass
        self.entry = entry
        self.coordinator = coordinator
        self._pending = None
        self._busy = False
        self._closed = False
        self._cancel_refreshes = []
        entry.async_on_unload(self._close)

    def targets(self, mac, mesh) -> tuple[str, ...]:
        """Only target nodes currently reported online by this entry."""
        data = self.coordinator.data
        if (
            self._closed
            or self.coordinator.paused
            or not self.coordinator.last_update_success
            or data.master_deco is None
        ):
            return ()
        online = tuple(
            sorted(deco.mac for deco in data.decos.values() if deco.online is True)
        )
        if mac not in online:
            return ()
        if mesh:
            return online if mac == data.master_deco.mac and len(online) > 1 else ()
        return (mac,)

    async def async_press(self, mac, mesh, user_id) -> None:
        targets = self.targets(mac, mesh)
        if not targets or self._busy:
            self._pending = None
            raise _error("reboot_unavailable")
        request = (user_id, mac, mesh, targets)
        now = monotonic()
        if self._pending is None or not (
            self._pending[0] == request and now < self._pending[1]
        ):
            self._pending = (request, now + CONFIRM_SECONDS)
            raise _error(
                "reboot_press_again",
                seconds=str(CONFIRM_SECONDS),
                count=str(len(targets)),
            )

        self._pending = None
        self._busy = True
        try:
            await self.coordinator.api.async_reboot_decos(list(targets), retry=False)
        except Exception:
            raise _error("reboot_not_verified") from None
        finally:
            self._busy = False
            if not self._closed:
                self._schedule_recovery()

    @callback
    def _schedule_recovery(self) -> None:
        self._cancel_recovery()
        for delay in RECOVERY_DELAYS:
            self._cancel_refreshes.append(
                async_call_later(self.hass, delay, self._refresh_after_reboot)
            )

    @callback
    def _refresh_after_reboot(self, _now) -> None:
        if not self._closed:
            self.entry.async_create_background_task(
                self.hass,
                self.coordinator.async_request_device_refresh(),
                name="tplink_deco refresh after reboot",
            )

    @callback
    def _cancel_recovery(self) -> None:
        for cancel in self._cancel_refreshes:
            cancel()
        self._cancel_refreshes.clear()

    @callback
    def _close(self) -> None:
        self._closed = True
        self._pending = None
        self._cancel_recovery()


class DecoRebootButton(CoordinatorEntity, ButtonEntity):
    """Offer an administrator-only reboot action on the device page."""

    _attr_has_entity_name = True
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False

    def __init__(self, controls, deco, master, *, mesh):
        super().__init__(controls.coordinator)
        self._controls = controls
        self._mac = deco.mac
        self._mesh = mesh
        self._attr_translation_key = "reboot_mesh" if mesh else "reboot_deco"
        self._attr_unique_id = (
            f"{controls.entry.entry_id}_reboot_all" if mesh else f"{deco.mac}_reboot"
        )
        self._attr_device_info = create_device_info(deco, master, self.coordinator)

    @property
    def available(self) -> bool:
        return super().available and bool(self._controls.targets(self._mac, self._mesh))

    async def async_press(self) -> None:
        context = self._context
        user_id = context.user_id if context is not None else None
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        if user is None or not user.is_admin:
            raise Unauthorized()
        await self._controls.async_press(self._mac, self._mesh, user_id)
