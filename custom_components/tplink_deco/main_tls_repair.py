"""Recover a pinned main Deco without requiring a loaded config entry."""

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.const import CONF_PASSWORD
from homeassistant.const import CONF_USERNAME
from homeassistant.core import callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import TplinkDecoApi
from .const import CONF_TLS_FINGERPRINT
from .const import CONF_VERIFY_SSL
from .const import DOMAIN
from .tls import is_https_origin
from .tls import normalize_tls_fingerprint
from .tls import read_https_fingerprint

MAIN_TLS_REPAIR_KEY = "main_https_certificate_changed"


def main_tls_repair_id(entry_id):
    return f"{MAIN_TLS_REPAIR_KEY}_{entry_id}"


@callback
def async_remove_main_tls_repair(hass, entry_id):
    ir.async_delete_issue(hass, DOMAIN, main_tls_repair_id(entry_id))


class MainTlsRepairConnection:
    """Report and repair a certificate pin using config entry data only."""

    def __init__(self, hass, entry):
        self._hass = hass
        self._entry = entry
        self._original_endpoint = self.repair_endpoint
        self._reported_mismatch = None

    @property
    def repair_endpoint(self):
        data = self._entry.data
        host = data.get(CONF_HOST)
        if not is_https_origin(host) or data.get(CONF_VERIFY_SSL) is not False:
            return None
        try:
            return host, normalize_tls_fingerprint(data.get(CONF_TLS_FINGERPRINT))
        except (AttributeError, TypeError, ValueError):
            return None

    @callback
    def async_report_pin_status(self, matched):
        endpoint = self.repair_endpoint
        if (
            endpoint is None
            or endpoint != self._original_endpoint
            or self._reported_mismatch is (not matched)
        ):
            return
        if matched:
            self.async_clear_pin_repair()
        else:
            ir.async_create_issue(
                self._hass,
                DOMAIN,
                main_tls_repair_id(self._entry.entry_id),
                is_fixable=True,
                severity=ir.IssueSeverity.ERROR,
                translation_key=MAIN_TLS_REPAIR_KEY,
                data={"entry_id": self._entry.entry_id},
                translation_placeholders={"host": endpoint[0]},
            )
            self._reported_mismatch = True

    @callback
    def async_clear_pin_repair(self):
        self._reported_mismatch = False
        async_remove_main_tls_repair(self._hass, self._entry.entry_id)

    async def async_read_repair_key(self):
        if (endpoint := self.repair_endpoint) is None:
            raise OSError("The Deco entry no longer uses pinned HTTPS")
        return await self._hass.async_add_executor_job(
            read_https_fingerprint, endpoint[0]
        )

    async def async_verify_repair_key(self, fingerprint):
        if (endpoint := self.repair_endpoint) is None:
            raise OSError("The Deco entry no longer uses pinned HTTPS")
        data = self._entry.data
        api = TplinkDecoApi(
            async_get_clientsession(self._hass),
            endpoint[0],
            data[CONF_USERNAME],
            data[CONF_PASSWORD],
            False,
            timeout_error_retries=0,
            timeout_seconds=15,
            tls_fingerprint=fingerprint,
        )
        try:
            devices = await api.async_list_devices()
            if not isinstance(devices, list) or not any(
                isinstance(device, dict) and device.get("role") == "master"
                for device in devices
            ):
                raise ValueError("The pinned Deco did not report a main mesh node")
        finally:
            await api.async_logout()

    @callback
    def async_save_repair_key(self, entry_data, fingerprint):
        entries = self._hass.config_entries
        if (
            entries.async_get_entry(self._entry.entry_id) is not self._entry
            or self._entry.data != entry_data
            or self._entry.disabled_by is not None
        ):
            return False
        entries.async_update_entry(
            self._entry,
            data={**entry_data, CONF_TLS_FINGERPRINT: fingerprint},
        )
        # A failed setup never installed the normal config entry update listener.
        if self._entry.state is not ConfigEntryState.LOADED:
            entries.async_schedule_reload(self._entry.entry_id)
        return True
