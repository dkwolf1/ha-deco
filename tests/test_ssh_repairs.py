"""Verify SSH repair, explicit trust, and normal transient recovery."""

from unittest.mock import AsyncMock
from unittest.mock import Mock

import pytest

from custom_components.tplink_deco import wifi_optimization as wifi
from custom_components.tplink_deco.const import CONF_WIFI_OPTIMIZATION_FINGERPRINT
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.const import SATELLITE_PERFORMANCE_KEY
from custom_components.tplink_deco.const import WIFI_OPTIMIZATION_KEY
from custom_components.tplink_deco.repairs import async_create_fix_flow
from custom_components.tplink_deco.satellite_performance import satellite_repair_id

SAVED = "1" * 64
CANDIDATE = "2" * 64
CHANGED_AGAIN = "3" * 64
ENTRY_ID = "test-entry"


@pytest.fixture
def controls(monkeypatch):
    monkeypatch.setattr(wifi, "async_dispatcher_send", Mock())
    entry = Mock(
        entry_id=ENTRY_ID,
        data={CONF_WIFI_OPTIMIZATION_FINGERPRINT: SAVED, "unrelated": "keep"},
    )
    hass = Mock(config_entries=Mock())
    hass.data = {}
    hass.config_entries.async_get_entry.return_value = entry
    result = wifi.DecoWifiOptimization(
        hass,
        entry,
        Mock(),
        Mock(),
        "https://192.0.2.1",
        "owner@example.test",
        "pw",
        SAVED,
    )
    result._ensure_library = AsyncMock()
    hass.data[DOMAIN] = {ENTRY_ID: {WIFI_OPTIMIZATION_KEY: result}}
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize("observe", [SAVED, CANDIDATE, OSError("offline")])
async def test_failure_reports_only_an_observed_key_change(
    monkeypatch, controls, observe
):
    create = Mock()
    delete = Mock()
    monkeypatch.setattr(wifi.ir, "async_create_issue", create)
    monkeypatch.setattr(wifi.ir, "async_delete_issue", delete)
    operation = Mock()
    steps = [RuntimeError("request failed"), observe, {"online": True}]
    executor = controls.hass.async_add_executor_job = AsyncMock(side_effect=steps)
    error = wifi.DecoSshKeyChanged if observe == CANDIDATE else RuntimeError
    with pytest.raises(error):
        await controls._async_execute(operation)
    assert executor.await_args.args == (wifi.read_ssh_fingerprint, "192.0.2.1")
    if observe == CANDIDATE:
        create.assert_called_once()
        assert create.call_args.args[2] == wifi.ssh_repair_id(ENTRY_ID)
    else:
        create.assert_not_called()
    controls.hass.config_entries.async_update_entry.assert_not_called()
    assert await controls._async_execute(operation) == {"online": True}
    assert delete.call_count == (1 if observe == CANDIDATE else 0)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "outcome", ["success", "unchecked", "changed", "failed", "stale"]
)
async def test_repair_never_saves_an_unverified_or_stale_key(controls, outcome):
    flow = await async_create_fix_flow(
        controls.hass, wifi.ssh_repair_id(ENTRY_ID), {"entry_id": ENTRY_ID}
    )
    flow.hass = controls.hass
    flow.flow_id = "flow"
    flow.handler = DOMAIN
    flow.context = {}
    controls.async_read_repair_key = AsyncMock(
        side_effect=[CANDIDATE, CHANGED_AGAIN if outcome == "changed" else CANDIDATE]
    )
    controls.async_verify_repair_key = AsyncMock(
        side_effect=OSError("test failed") if outcome == "failed" else None
    )
    form = await flow.async_step_init()
    assert form["description_placeholders"] == {
        "host": "192.0.2.1",
        "saved": SAVED,
        "candidate": CANDIDATE,
    }
    assert form["data_schema"]({}) == {"trust_ssh_key": False}
    controls.async_verify_repair_key.assert_not_awaited()
    if outcome == "stale":
        controls._entry.data["unrelated"] = "new setting"
    result = await flow.async_step_confirm({"trust_ssh_key": outcome != "unchecked"})
    save = controls.hass.config_entries.async_update_entry
    if outcome == "success":
        assert result["type"] == "create_entry"
        controls.async_verify_repair_key.assert_awaited_once_with(CANDIDATE)
        save.assert_called_once_with(
            controls._entry,
            data={CONF_WIFI_OPTIMIZATION_FINGERPRINT: CANDIDATE, "unrelated": "keep"},
        )
    else:
        save.assert_not_called()
        if outcome in ("unchecked", "changed"):
            controls.async_verify_repair_key.assert_not_awaited()
        if outcome == "changed":
            assert result["description_placeholders"]["candidate"] == CHANGED_AGAIN


def test_repair_connection_check_pins_the_candidate_and_only_reads(controls):
    client = Mock()
    connection = Mock()
    connection.__enter__ = Mock(return_value=client)
    connection.__exit__ = Mock()
    controls._new_client = Mock(return_value=connection)
    controls._execute_repair_check(CANDIDATE)
    controls._new_client.assert_called_once_with(CANDIDATE)
    client.get.assert_called_once_with("device_list")
    client.set.assert_not_called()


@pytest.mark.asyncio
async def test_satellite_repair_targets_only_its_coordinator(controls):
    mac = "satellite"
    satellite = Mock(
        repair_endpoint=("https://192.0.2.2", SAVED),
        async_read_repair_key=AsyncMock(return_value=CANDIDATE),
        async_verify_repair_key=AsyncMock(),
        async_save_repair_key=Mock(return_value=True),
    )
    hass = controls.hass
    hass.data[DOMAIN][ENTRY_ID][SATELLITE_PERFORMANCE_KEY] = {mac: satellite}
    flow = await async_create_fix_flow(
        hass, satellite_repair_id(ENTRY_ID, mac), {"entry_id": ENTRY_ID, "mac": mac}
    )
    flow.hass = hass
    flow.flow_id = "flow"
    flow.handler = DOMAIN
    flow.context = {}
    form = await flow.async_step_init()
    assert form["description_placeholders"]["host"] == "https://192.0.2.2"
    result = await flow.async_step_confirm({"trust_ssh_key": True})
    assert result["type"] == "create_entry"
    satellite.async_verify_repair_key.assert_awaited_once_with(CANDIDATE)
    satellite.async_save_repair_key.assert_called_once_with(
        controls._entry.data, CANDIDATE
    )
