"""Repairs for pinned Deco connections."""

from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant
import voluptuous as vol

from .const import DOMAIN
from .const import SATELLITE_PERFORMANCE_KEY
from .const import WIFI_OPTIMIZATION_KEY
from .main_tls_repair import MainTlsRepairConnection
from .main_tls_repair import main_tls_repair_id
from .satellite_performance import satellite_repair_id
from .wifi_optimization import ssh_repair_id


class DecoPinRepairFlow(RepairsFlow):
    """Show, confirm, and verify a changed key or certificate."""

    def __init__(self, entry_id, mac=None, *, main_tls=False):
        self._entry_id = entry_id
        self._mac = mac
        self._main_tls = main_tls
        self._controls = None
        self._entry_data = None
        self._candidate = None
        self._endpoint = None

    def _active_controls(self):
        if self._main_tls:
            entry = self.hass.config_entries.async_get_entry(self._entry_id)
            if entry is None or entry.disabled_by is not None:
                return None
            if self._controls is not None:
                return self._controls
            return MainTlsRepairConnection(self.hass, entry)
        data = self.hass.data.get(DOMAIN, {}).get(self._entry_id, {})
        if self._mac is not None:
            return data.get(SATELLITE_PERFORMANCE_KEY, {}).get(self._mac)
        return data.get(WIFI_OPTIMIZATION_KEY)

    async def async_step_init(self, user_input=None):
        entry = self.hass.config_entries.async_get_entry(self._entry_id)
        controls = self._active_controls()
        if entry is None or controls is None:
            return self.async_abort(reason="ssh_entry_unavailable")
        self._controls = controls
        self._entry_data = dict(entry.data)
        self._endpoint = controls.repair_endpoint
        if self._endpoint is None:
            return self.async_abort(reason="ssh_entry_unavailable")
        try:
            self._candidate = await controls.async_read_repair_key()
        except Exception:
            return self.async_abort(reason="ssh_key_read_failed")
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input=None):
        controls = self._controls
        if (
            controls is None
            or self._active_controls() is not controls
            or controls.repair_endpoint != self._endpoint
        ):
            return self.async_abort(reason="ssh_entry_unavailable")
        host, saved = self._endpoint
        if self._candidate == saved:
            controls.async_clear_pin_repair()
            return self.async_create_entry(data={})

        errors = {}
        if user_input is not None:
            if user_input.get("trust_ssh_key") is not True:
                errors["trust_ssh_key"] = "ssh_key_not_confirmed"
            else:
                try:
                    observed = await controls.async_read_repair_key()
                    if controls.repair_endpoint != self._endpoint:
                        return self.async_abort(reason="ssh_entry_unavailable")
                    if observed != self._candidate:
                        self._candidate = observed
                        errors["base"] = "ssh_key_changed_again"
                    else:
                        await controls.async_verify_repair_key(self._candidate)
                        if (
                            controls.repair_endpoint == self._endpoint
                            and controls.async_save_repair_key(
                                self._entry_data, self._candidate
                            )
                        ):
                            return self.async_create_entry(data={})
                        return self.async_abort(reason="ssh_entry_unavailable")
                except Exception:
                    errors["base"] = "ssh_key_check_failed"

        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema(
                {vol.Required("trust_ssh_key", default=False): bool}
            ),
            description_placeholders={
                "host": host,
                "saved": saved,
                "candidate": self._candidate,
            },
            errors=errors,
        )


async def async_create_fix_flow(
    hass: HomeAssistant, issue_id: str, data: dict | None
) -> RepairsFlow:
    """Create the repair flow for a single config entry."""
    entry_id = (data or {}).get("entry_id")
    mac = (data or {}).get("mac")
    if isinstance(entry_id, str):
        if mac is None and issue_id == ssh_repair_id(entry_id):
            return DecoPinRepairFlow(entry_id)
        if mac is None and issue_id == main_tls_repair_id(entry_id):
            return DecoPinRepairFlow(entry_id, main_tls=True)
        if isinstance(mac, str) and issue_id == satellite_repair_id(entry_id, mac):
            return DecoPinRepairFlow(entry_id, mac)
    raise ValueError("Unknown Deco repair issue")
