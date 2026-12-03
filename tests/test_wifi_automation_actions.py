"""Verify service targeting and Home Assistant's scheduled action context."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import Mock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.exceptions import Unauthorized
import pytest
import voluptuous as vol

from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.const import WIFI_OPTIMIZATION_KEY
from custom_components.tplink_deco.services import async_setup_services


@pytest.mark.asyncio
async def test_scheduled_wifi_actions_scope_to_one_entry_and_reject_non_admin():
    hass = Mock()
    hass.auth.async_get_user = AsyncMock(return_value=SimpleNamespace(is_admin=False))
    hass.async_run_hass_job.side_effect = lambda job, call: job.target(call)
    hass.config_entries.async_get_entry.side_effect = lambda entry_id: SimpleNamespace(
        domain=DOMAIN, state=ConfigEntryState.LOADED, entry_id=entry_id
    )
    first = Mock(async_run_automation=AsyncMock())
    second = Mock(async_run_automation=AsyncMock())
    hass.data = {
        DOMAIN: {
            "first": {WIFI_OPTIMIZATION_KEY: first},
            "second": {WIFI_OPTIMIZATION_KEY: second},
        }
    }
    async_setup_services(hass)
    actions = {
        call.args[1]: call.args[2:4]
        for call in hass.services.async_register.call_args_list
    }
    scan, scan_schema = actions["scan_wifi"]
    optimize, optimize_schema = actions["optimize_wifi"]
    with pytest.raises(vol.Invalid):
        scan_schema({})
    with pytest.raises(vol.Invalid):
        optimize_schema({"config_entry_id": "first"})
    with pytest.raises(Unauthorized):
        await scan(
            SimpleNamespace(
                service="scan_wifi",
                context=Context(user_id="member"),
                data=scan_schema({"config_entry_id": "first"}),
            )
        )
    first.async_run_automation.assert_not_awaited()
    for service, handler, data in (
        ("scan_wifi", scan, scan_schema({"config_entry_id": "first"})),
        (
            "optimize_wifi",
            optimize,
            optimize_schema({"config_entry_id": "first", "scan_id": "a" * 32}),
        ),
    ):
        await handler(SimpleNamespace(service=service, context=Context(), data=data))
    assert first.async_run_automation.await_args_list[0].kwargs == {
        "optimize": False,
        "scan_id": None,
    }
    first.async_run_automation.assert_awaited_with(optimize=True, scan_id="a" * 32)
    second.async_run_automation.assert_not_awaited()
