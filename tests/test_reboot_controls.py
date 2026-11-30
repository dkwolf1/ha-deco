"""Tests for optional device and mesh reboot buttons."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import Unauthorized
import pytest

from custom_components.tplink_deco import reboot_controls
from custom_components.tplink_deco.api import TplinkDecoApi
from custom_components.tplink_deco.button import async_setup_entry
from custom_components.tplink_deco.const import COORDINATOR_DECOS_KEY
from custom_components.tplink_deco.const import DOMAIN


def _controls(monkeypatch, *, prefix="a"):
    main = SimpleNamespace(mac=f"{prefix}1", online=True)
    satellite = SimpleNamespace(mac=f"{prefix}2", online=True)
    api = MagicMock(async_reboot_decos=AsyncMock())
    coordinator = SimpleNamespace(
        api=api,
        paused=False,
        last_update_success=True,
        data=SimpleNamespace(
            master_deco=main, decos={main.mac: main, satellite.mac: satellite}
        ),
        async_request_device_refresh=AsyncMock(),
    )
    entry = MagicMock(entry_id=prefix)
    event = MagicMock(side_effect=lambda *_: MagicMock())
    monkeypatch.setattr(reboot_controls, "async_call_later", event)
    return reboot_controls.DecoRebootControls(MagicMock(), entry, coordinator), event


@pytest.mark.asyncio
async def test_mesh_reboot_is_scoped_to_own_online_nodes(monkeypatch):
    other, _ = _controls(monkeypatch, prefix="b")
    controls, event = _controls(monkeypatch)
    controls.coordinator.data.decos["a3"] = SimpleNamespace(mac="a3", online=False)
    assert controls.targets("a2", True) == ()
    assert controls.targets("b1", False) == ()
    with pytest.raises(HomeAssistantError) as err:
        await controls.async_press("a1", True, "admin")
    assert err.value.translation_key == "reboot_press_again"
    assert err.value.translation_placeholders == {"seconds": "30", "count": "2"}
    controls.coordinator.api.async_reboot_decos.assert_not_awaited()
    await controls.async_press("a1", True, "admin")
    controls.coordinator.api.async_reboot_decos.assert_awaited_once_with(
        ["a1", "a2"], retry=False
    )
    other.coordinator.api.async_reboot_decos.assert_not_awaited()
    assert [call.args[1] for call in event.call_args_list] == [15, 45, 90]


@pytest.mark.asyncio
async def test_confirmation_restarts_after_timeout_or_another_user(monkeypatch):
    controls, _ = _controls(monkeypatch)
    monkeypatch.setattr(
        reboot_controls, "monotonic", MagicMock(side_effect=[0, 31, 32, 33])
    )
    for user in ("a", "a", "b"):
        with pytest.raises(HomeAssistantError):
            await controls.async_press("a2", False, user)
    controls.coordinator.api.async_reboot_decos.assert_not_awaited()
    await controls.async_press("a2", False, "b")
    controls.coordinator.api.async_reboot_decos.assert_awaited_once_with(
        ["a2"], retry=False
    )


@pytest.mark.asyncio
async def test_topology_change_requires_new_confirmation(monkeypatch):
    controls, _ = _controls(monkeypatch)
    with pytest.raises(HomeAssistantError):
        await controls.async_press("a1", True, "admin")
    controls.coordinator.data.decos["a3"] = SimpleNamespace(mac="a3", online=True)
    with pytest.raises(HomeAssistantError) as err:
        await controls.async_press("a1", True, "admin")
    assert err.value.translation_placeholders["count"] == "3"
    controls.coordinator.api.async_reboot_decos.assert_not_awaited()


@pytest.mark.asyncio
async def test_error_schedules_only_reads_and_unload_cancels_them(monkeypatch):
    controls, event = _controls(monkeypatch)
    controls.coordinator.api.async_reboot_decos.side_effect = TimeoutError
    with pytest.raises(HomeAssistantError):
        await controls.async_press("a1", False, "admin")
    with pytest.raises(HomeAssistantError) as err:
        await controls.async_press("a1", False, "admin")
    assert err.value.translation_key == "reboot_not_verified"
    controls.coordinator.api.async_reboot_decos.assert_awaited_once()
    event.call_args.args[2](None)
    task = controls.entry.async_create_background_task.call_args.args[1]
    await task
    controls.coordinator.async_request_device_refresh.assert_awaited_once()
    cancel = controls._cancel_refreshes[-1]
    controls._close()
    cancel.assert_called_once()
    assert controls.targets("a1", False) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("user_id", ["not-admin", None])
async def test_device_button_requires_admin_context(monkeypatch, user_id):
    controls, _ = _controls(monkeypatch)
    deco = controls.coordinator.data.master_deco
    monkeypatch.setattr(reboot_controls, "create_device_info", MagicMock())
    button = reboot_controls.DecoRebootButton(controls, deco, deco, mesh=False)
    button.hass = controls.hass
    button.async_set_context(Context(user_id=user_id))
    button.hass.auth.async_get_user = AsyncMock(
        return_value=SimpleNamespace(is_admin=False)
    )
    with pytest.raises(Unauthorized):
        await button.async_press()
    controls.coordinator.api.async_reboot_decos.assert_not_awaited()


@pytest.mark.asyncio
async def test_pausing_polling_invalidates_confirmation(monkeypatch):
    controls, _ = _controls(monkeypatch)
    with pytest.raises(HomeAssistantError):
        await controls.async_press("a2", False, "admin")
    controls.coordinator.paused = True
    with pytest.raises(HomeAssistantError) as err:
        await controls.async_press("a2", False, "admin")
    assert err.value.translation_key == "reboot_unavailable"
    controls.coordinator.paused = False
    with pytest.raises(HomeAssistantError) as err:
        await controls.async_press("a2", False, "admin")
    assert err.value.translation_key == "reboot_press_again"
    controls.coordinator.api.async_reboot_decos.assert_not_awaited()


@pytest.mark.asyncio
async def test_register_mesh_button_when_satellite_is_discovered(monkeypatch):
    controls, _ = _controls(monkeypatch)
    coordinator = controls.coordinator
    coordinator.config_entry = controls.entry
    coordinator.async_add_listener = MagicMock()
    satellite = coordinator.data.decos.pop("a2")
    controls.hass.data = {
        DOMAIN: {controls.entry.entry_id: {COORDINATOR_DECOS_KEY: coordinator}}
    }
    monkeypatch.setattr(reboot_controls, "create_device_info", MagicMock())
    add_entities = MagicMock()

    await async_setup_entry(controls.hass, controls.entry, add_entities)
    buttons = add_entities.call_args.args[0]
    assert [button.translation_key for button in buttons] == ["reboot_deco"]
    assert not buttons[0].entity_registry_enabled_default

    coordinator.data.decos[satellite.mac] = satellite
    update = coordinator.async_add_listener.call_args.args[0]
    update()
    buttons = add_entities.call_args.args[0]
    assert [button.translation_key for button in buttons] == [
        "reboot_deco",
        "reboot_mesh",
    ]
    assert not buttons[1].entity_registry_enabled_default
    calls = add_entities.call_count
    update()
    assert add_entities.call_count == calls


@pytest.mark.asyncio
async def test_button_api_does_not_repeat_ambiguous_write():
    api = TplinkDecoApi(MagicMock(), "http://192.0.2.1", "admin", "test", False)
    api._async_reboot_decos = AsyncMock(side_effect=TimeoutError)
    api._async_call_with_retry = AsyncMock()
    with pytest.raises(TimeoutError):
        await api.async_reboot_decos(["a1"], retry=False)
    api._async_reboot_decos.assert_awaited_once_with(["a1"])
    api._async_call_with_retry.assert_not_awaited()
