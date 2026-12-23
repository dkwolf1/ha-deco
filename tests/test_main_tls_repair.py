"""Verify that the main Deco HTTPS repair can run during setup retry."""

from types import MappingProxyType
from unittest.mock import AsyncMock
from unittest.mock import Mock

import aiohttp
from homeassistant.config_entries import ConfigEntries
from homeassistant.config_entries import ConfigEntry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
import pytest

from custom_components import tplink_deco
from custom_components.tplink_deco import main_tls_repair as tls
from custom_components.tplink_deco.const import CONF_TLS_FINGERPRINT
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.repairs import async_create_fix_flow

OLD = "1" * 64
NEW = "2" * 64
ENTRY = "test-main"
HOST = "https://192.0.2.1"


def _settings():
    return {
        "host": HOST,
        "username": "admin",
        "password": "test",
        "verify_ssl": False,
        CONF_TLS_FINGERPRINT: OLD,
        "unrelated": "preserved",
    }


@pytest.mark.asyncio
async def test_first_refresh_registers_main_repair_before_any_runtime_data(
    monkeypatch, tmp_path
):
    hass = HomeAssistant(str(tmp_path))
    hass.config_entries = ConfigEntries(hass, {})
    entry = ConfigEntry(
        domain=DOMAIN,
        title="Deco",
        source="user",
        data=_settings(),
        options={},
        entry_id=ENTRY,
        version=1,
        minor_version=1,
        unique_id=None,
        discovery_keys=MappingProxyType({}),
        subentries_data=None,
        state=ConfigEntryState.SETUP_IN_PROGRESS,
    )
    session = Mock(
        post=AsyncMock(
            side_effect=aiohttp.ServerFingerprintMismatch(
                bytes.fromhex(OLD), bytes.fromhex(NEW), "192.0.2.1", 443
            )
        )
    )
    monkeypatch.setattr(
        tplink_deco, "async_get_clientsession", Mock(return_value=session)
    )
    with pytest.raises(ConfigEntryNotReady):
        await tplink_deco.async_create_and_refresh_coordinators(
            hass, entry.data, config_entry=entry
        )
    issue = ir.async_get(hass).async_get_issue(DOMAIN, tls.main_tls_repair_id(ENTRY))
    assert issue is not None
    assert issue.is_fixable and issue.data == {"entry_id": ENTRY}
    assert DOMAIN not in hass.data
    assert entry.data[CONF_TLS_FINGERPRINT] == OLD
    await hass.async_stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "unchecked", "new_again", "bad_login"])
async def test_main_tls_flow_during_setup_retry(monkeypatch, outcome):
    entry = Mock(
        data=_settings(),
        entry_id=ENTRY,
        state=ConfigEntryState.SETUP_RETRY,
        disabled_by=None,
    )
    hass = Mock(data={})
    hass.config_entries.async_get_entry.return_value = entry
    hass.async_add_executor_job = AsyncMock(
        side_effect=[NEW, "3" * 64 if outcome == "new_again" else NEW]
    )
    api = Mock(
        async_list_devices=AsyncMock(
            return_value=[{"role": "master"}],
            side_effect=ValueError("test failed") if outcome == "bad_login" else None,
        ),
        async_logout=AsyncMock(),
    )
    factory = Mock(return_value=api)
    monkeypatch.setattr(tls, "TplinkDecoApi", factory)
    monkeypatch.setattr(tls, "async_get_clientsession", Mock())
    flow = await async_create_fix_flow(
        hass, tls.main_tls_repair_id(ENTRY), {"entry_id": ENTRY}
    )
    flow.hass = hass
    flow.flow_id = "flow"
    flow.handler = DOMAIN
    flow.context = {}
    form = await flow.async_step_init()
    assert form["description_placeholders"] == {
        "host": HOST,
        "saved": OLD,
        "candidate": NEW,
    }
    factory.assert_not_called()
    result = await flow.async_step_confirm({"trust_ssh_key": outcome != "unchecked"})
    entries = hass.config_entries
    if outcome == "success":
        assert result["type"] == "create_entry"
        assert factory.call_args.kwargs["tls_fingerprint"] == NEW
        api.async_list_devices.assert_awaited_once()
        entries.async_update_entry.assert_called_once_with(
            entry, data={**entry.data, CONF_TLS_FINGERPRINT: NEW}
        )
        entries.async_schedule_reload.assert_called_once_with(ENTRY)
    else:
        assert result["type"] == "form"
        entries.async_update_entry.assert_not_called()
        entries.async_schedule_reload.assert_not_called()
        if outcome != "bad_login":
            factory.assert_not_called()
