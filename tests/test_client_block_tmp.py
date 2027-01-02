"""Tests for blocking one client over TMP, as the Deco app does."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import call

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.tplink_deco.client_block import BLOCK_CLIENT_OPCODE
from custom_components.tplink_deco.client_block import UNBLOCK_CLIENT_OPCODE
from custom_components.tplink_deco.client_block import write_client_blocked
from custom_components.tplink_deco.const import COORDINATOR_CLIENTS_KEY
from custom_components.tplink_deco.const import COORDINATOR_DECOS_KEY
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.const import SERVICE_SET_CLIENT_BLOCKED
from custom_components.tplink_deco.const import WIFI_OPTIMIZATION_KEY
from custom_components.tplink_deco.exceptions import UnexpectedApiException
from custom_components.tplink_deco.services import async_setup_services
from custom_components.tplink_deco.wifi_optimization import DecoWifiOptimization

MAC = "02:00:00:00:00:01"
WIRE_MAC = "02-00-00-00-00-01"
ENTRY = {"mac": WIRE_MAC, "name": "VGVzdA==", "client_type": "iot_device"}
OTHER = {"mac": "02-00-00-00-00-02", "name": "T3RoZXI=", "client_type": "phone"}
CLIENTS = {"client_list": [OTHER, {**ENTRY, "online": True, "ip": "192.0.2.5"}]}


def _client(*blocked_lists, clients=CLIENTS):
    """Return a TMP client that reports these block lists one after another."""
    client = MagicMock()
    lists = iter(blocked_lists)
    client.get.side_effect = lambda name: (
        {"client_list": next(lists)} if name == "blocked_list" else clients
    )
    return client


def test_block_copies_the_reported_client_and_verifies_it():
    client = _client({}, [ENTRY])
    assert write_client_blocked(client, MAC, True) is True
    client.raw.assert_called_once_with(BLOCK_CLIENT_OPCODE, {"client_list": [ENTRY]})


def test_unblock_sends_only_the_mac_and_verifies_it():
    client = _client([OTHER, ENTRY], [OTHER])
    assert write_client_blocked(client, MAC, False) is True
    client.raw.assert_called_once_with(
        UNBLOCK_CLIENT_OPCODE, {"client_list": [WIRE_MAC]}
    )


@pytest.mark.parametrize(("blocked", "current"), [(True, [ENTRY]), (False, {})])
def test_no_write_when_nothing_changes(blocked, current):
    client = _client(current)
    assert write_client_blocked(client, MAC, blocked) is False
    client.raw.assert_not_called()


@pytest.mark.parametrize(
    "clients",
    [
        {"client_list": [OTHER]},
        {"client_list": [{"mac": WIRE_MAC, "name": "VGVzdA=="}]},
        {"client_list": [ENTRY, ENTRY]},
        {"client_list": None},
        None,
    ],
)
def test_incomplete_client_data_is_not_written(clients):
    client = _client({}, clients=clients)
    with pytest.raises(UnexpectedApiException):
        write_client_blocked(client, MAC, True)
    client.raw.assert_not_called()


@pytest.mark.parametrize("reply", [None, "text", [None], [ENTRY, ENTRY]])
def test_unknown_block_list_is_not_written(reply):
    client = _client(reply)
    with pytest.raises(UnexpectedApiException, match="blocked_list"):
        write_client_blocked(client, MAC, False)
    client.raw.assert_not_called()


def test_problems_with_other_clients_do_not_matter():
    clients = {"client_list": [OTHER, OTHER, {"mac": None}, ENTRY]}
    client = _client({}, [ENTRY], clients=clients)
    assert write_client_blocked(client, MAC, True) is True


def test_unconfirmed_write_fails_without_a_retry():
    client = _client({}, {})
    with pytest.raises(UnexpectedApiException, match="did not confirm"):
        write_client_blocked(client, MAC, True)
    assert client.raw.call_args_list == [
        call(BLOCK_CLIENT_OPCODE, {"client_list": [ENTRY]})
    ]


def _controller(result):
    controller = object.__new__(DecoWifiOptimization)
    master = SimpleNamespace(mac="02-00-00-00-00-FF")
    controller.decos = SimpleNamespace(data=SimpleNamespace(master_deco=master))
    controller.async_write_led = AsyncMock(side_effect=result)
    return controller


@pytest.mark.asyncio
async def test_controller_uses_the_serialized_session_and_hides_details():
    controller = _controller([True, RuntimeError("user@example.com secret")])
    assert await controller.async_set_client_blocked(MAC, True) is True
    controller.async_write_led.assert_awaited_once_with(
        "02-00-00-00-00-FF", write_client_blocked, MAC, True
    )
    with pytest.raises(UnexpectedApiException) as error:
        await controller.async_set_client_blocked(MAC, True)
    assert "secret" not in str(error.value) and error.value.__cause__ is None


@pytest.mark.asyncio
async def test_controller_keeps_translated_errors():
    controller = _controller([HomeAssistantError("busy")])
    with pytest.raises(HomeAssistantError, match="busy"):
        await controller.async_set_client_blocked(MAC, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_tmp", [True, False])
async def test_action_prefers_tmp_when_it_is_configured(with_tmp):
    api = SimpleNamespace(async_set_client_blocked=AsyncMock(return_value=True))
    tmp = SimpleNamespace(async_set_client_blocked=AsyncMock(return_value=True))
    data = {
        COORDINATOR_DECOS_KEY: SimpleNamespace(api=api),
        COORDINATOR_CLIENTS_KEY: SimpleNamespace(
            data={WIRE_MAC: SimpleNamespace(name="Test")}
        ),
    }
    if with_tmp:
        data[WIFI_OPTIMIZATION_KEY] = tmp
    action = _action(data)

    assert (await action(True))["changed"] is True
    used, unused = (tmp, api) if with_tmp else (api, tmp)
    used.async_set_client_blocked.assert_awaited_once()
    unused.async_set_client_blocked.assert_not_awaited()

    if with_tmp:
        tmp.async_set_client_blocked.side_effect = UnexpectedApiException("x")
        with pytest.raises(ServiceValidationError, match="did not verify"):
            await action(False)
        api.async_set_client_blocked.assert_not_awaited()


def _action(data):
    """Register the actions and return the administrator-only block action."""
    entry = SimpleNamespace(entry_id="test-entry", state=ConfigEntryState.LOADED)
    hass = MagicMock()
    hass.config_entries.async_entries.return_value = [entry]
    hass.auth.async_get_user = AsyncMock(return_value=SimpleNamespace(is_admin=True))
    hass.async_run_hass_job.side_effect = lambda job, call: job.target(call)
    hass.data = {DOMAIN: {entry.entry_id: data}}
    async_setup_services(hass)
    handler = next(
        registration.args[2]
        for registration in hass.services.async_register.call_args_list
        if registration.args[:2] == (DOMAIN, SERVICE_SET_CLIENT_BLOCKED)
    )
    return lambda blocked: handler(
        SimpleNamespace(
            data={"mac": MAC, "blocked": blocked}, context=Context(user_id="id")
        )
    )
