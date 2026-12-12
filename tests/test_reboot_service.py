"""Verify that the legacy reboot action targets the correct mesh."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import Mock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.tplink_deco import services
from custom_components.tplink_deco.const import COORDINATOR_DECOS_KEY
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.const import SERVICE_REBOOT_DECO


@pytest.mark.asyncio
async def test_reboot_uses_only_the_loaded_mesh_that_owns_the_devices(monkeypatch):
    hass = Mock()
    hass.async_run_hass_job.side_effect = lambda job, call: job.target(call)
    hass.auth.async_get_user = AsyncMock(return_value=SimpleNamespace(is_admin=False))
    hass.config_entries.async_entries.return_value = [
        SimpleNamespace(entry_id=entry_id, state=ConfigEntryState.LOADED)
        for entry_id in ("first", "second")
    ]
    devices = {
        "first-node": SimpleNamespace(
            identifiers={(DOMAIN, "mac-first")}, config_entries={"first"}
        ),
        "second-node": SimpleNamespace(
            identifiers={(DOMAIN, "mac-second")}, config_entries={"second"}
        ),
        "client": SimpleNamespace(
            identifiers={(DOMAIN, "mac-client")}, config_entries={"first"}
        ),
    }
    registry = Mock()
    registry.async_get.side_effect = devices.get
    monkeypatch.setattr(
        services.device_registry, "async_get", Mock(return_value=registry)
    )
    first = AsyncMock()
    second = AsyncMock()
    hass.data = {
        DOMAIN: {
            entry_id: {
                COORDINATOR_DECOS_KEY: SimpleNamespace(
                    api=SimpleNamespace(async_reboot_decos=handler),
                    data=SimpleNamespace(decos={f"mac-{entry_id}": object()}),
                )
            }
            for entry_id, handler in (("first", first), ("second", second))
        }
    }
    services.async_setup_services(hass)
    handler = next(
        call.args[2]
        for call in hass.services.async_register.call_args_list
        if call.args[1] == SERVICE_REBOOT_DECO
    )

    async def reboot(ids, user_id=None):
        await handler(
            SimpleNamespace(data={"device_id": ids}, context=Context(user_id=user_id))
        )

    with pytest.raises(ServiceValidationError, match="same mesh"):
        await reboot(["first-node", "second-node"])
    with pytest.raises(ServiceValidationError, match="known Deco"):
        await reboot(["client"])
    first.assert_not_awaited()
    second.assert_not_awaited()
    await reboot(["first-node"], user_id="member")
    first.assert_awaited_once_with(["mac-first"])
    second.assert_not_awaited()
    hass.auth.async_get_user.assert_not_awaited()
