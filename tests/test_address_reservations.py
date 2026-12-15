"""Tests for optional DHCP address reservation support."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.update_coordinator import UpdateFailed
import pytest
from voluptuous import Invalid

from custom_components.tplink_deco import sensor
from custom_components.tplink_deco.api import ReservationPreconditionError
from custom_components.tplink_deco.api import TplinkDecoApi
from custom_components.tplink_deco.api import normalize_mac
from custom_components.tplink_deco.const import CONF_EXPERIMENTAL_DHCP_RESERVATIONS
from custom_components.tplink_deco.const import COORDINATOR_CLIENTS_KEY
from custom_components.tplink_deco.const import COORDINATOR_DECOS_KEY
from custom_components.tplink_deco.const import COORDINATOR_MOBILE_KEY
from custom_components.tplink_deco.const import COORDINATOR_RESERVATIONS_KEY
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.const import OPERATING_MODE_ACCESS_POINT
from custom_components.tplink_deco.const import OPERATING_MODE_ROUTER
from custom_components.tplink_deco.const import OPERATING_MODE_UNKNOWN
from custom_components.tplink_deco.const import SERVICE_RESUME_POLLING
from custom_components.tplink_deco.coordinator import TpLinkDeco
from custom_components.tplink_deco.coordinator import TpLinkDecoClient
from custom_components.tplink_deco.coordinator import TpLinkDecoData
from custom_components.tplink_deco.diagnostics import _reservations_diagnostics
from custom_components.tplink_deco.exceptions import LoginForbiddenException
from custom_components.tplink_deco.exceptions import LoginInvalidException
from custom_components.tplink_deco.exceptions import TimeoutException
from custom_components.tplink_deco.exceptions import UnexpectedApiException
from custom_components.tplink_deco.exceptions import UnsupportedFirmwareException
from custom_components.tplink_deco.reservations import (
    TplinkDecoReservationsUpdateCoordinator,
)
from custom_components.tplink_deco.reservations import RESERVATIONS_UPDATE_INTERVAL
from custom_components.tplink_deco.sensor import TplinkAddressReservationsSensor
from custom_components.tplink_deco.sensor import TplinkDecoOperatingModeSensor
from custom_components.tplink_deco.services import SERVICE_REMOVE_DHCP_RESERVATION
from custom_components.tplink_deco.services import SERVICE_RESERVE_CURRENT_IP
from custom_components.tplink_deco.services import async_setup_services

TABLE = {
    "reservations": [
        {"mac": "AA:BB:CC:DD:EE:01", "ip": "192.168.68.10"},
        {"mac": "AA:BB:CC:DD:EE:02", "ip": "192.168.68.11"},
    ],
    "max_count": 200,
}
TEST_MAC = "02:00:00:00:00:01"
TEST_IP = "192.168.68.10"


def _api(response: dict) -> TplinkDecoApi:
    api = TplinkDecoApi(
        session=MagicMock(),
        host="http://192.168.1.1",
        username="admin",
        password="password",
        verify_ssl=False,
    )
    api.async_login_if_needed = AsyncMock()
    api._encode_payload = MagicMock(return_value="payload")
    api._async_post = AsyncMock(return_value={"data": "encrypted"})
    api._decrypt_data = MagicMock(return_value=response)
    api._check_authenticated_data_error_code = MagicMock()
    return api


def _coordinator(data=None) -> TplinkDecoReservationsUpdateCoordinator:
    coordinator = object.__new__(TplinkDecoReservationsUpdateCoordinator)
    coordinator.api = MagicMock()
    coordinator._deco_coordinator = MagicMock(paused=False)
    coordinator.update_interval = RESERVATIONS_UPDATE_INTERVAL
    coordinator.data = data
    return coordinator


@pytest.mark.asyncio
async def test_list_address_reservations_parses_and_normalizes():
    api = _api(
        {
            "error_code": 0,
            "result": {
                "reservation_list": [
                    {"mac": "aa-bb-cc-dd-ee-01", "ip": "192.168.68.10"},
                    {"mac": "AA:BB:CC:DD:EE:02", "ip": "192.168.68.11"},
                    {"mac": "not-a-mac", "ip": "192.168.68.12"},
                    {"mac": "GG-BB-CC-DD-EE-04", "ip": "192.168.68.13"},
                    {"mac": "AA-BB-CC-DD-EE-03"},
                    {"mac": "AA-BB-CC-DD-EE-05", "ip": ""},
                    {"mac": "AA-BB-CC-DD-EE-06", "ip": "not-an-address"},
                    {"mac": "AA-BB-CC-DD-EE-07", "ip": "::1"},
                    "garbage",
                ],
                "reservation_list_max_count": 200,
            },
        }
    )

    assert await api._async_list_address_reservations() == TABLE
    api._async_post.assert_awaited_once_with(
        "List address reservations",
        "http://192.168.1.1/cgi-bin/luci/;stok=None/admin/client",
        params={"form": "addr_reservation"},
        data="payload",
    )
    api._encode_payload.assert_called_once_with({"operation": "getlist"})
    api._check_authenticated_data_error_code.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("scenario", "expected_operations"),
    [
        ("removed", ["getlist", "remove", "getlist"]),
        ("absent", ["getlist"]),
        ("ambiguous", ["getlist"]),
        ("incomplete", ["getlist"]),
        ("still_present", ["getlist", "remove", "getlist"]),
        ("lost_reply", ["getlist", "remove"]),
    ],
)
async def test_remove_reservation_checks_table_and_never_replays(
    scenario, expected_operations
):
    api = _api({"result": {"sysmode": "Router"}})
    target = {"mac": TEST_MAC, "ip": TEST_IP}
    other = {"mac": "02:00:00:00:00:02", "ip": "192.168.68.11"}
    before = [other]
    if scenario != "absent":
        before.append(target)
    if scenario == "ambiguous":
        before.append(target)
    if scenario == "incomplete":
        before.append({"mac": "invalid"})
    after = before if scenario == "still_present" else [other]
    api._async_client_request = AsyncMock(
        side_effect=[
            {"result": {"reservation_list": before}},
            TimeoutException() if scenario == "lost_reply" else {"error_code": 0},
            {"result": {"reservation_list": after}},
        ]
    )

    if scenario == "lost_reply":
        with pytest.raises(TimeoutException):
            await api.async_remove_address_reservation(TEST_MAC)
    elif scenario in {"ambiguous", "incomplete", "still_present"}:
        with pytest.raises(UnexpectedApiException):
            await api.async_remove_address_reservation(TEST_MAC)
    else:
        ip, changed, table = await api.async_remove_address_reservation(TEST_MAC)
        assert (ip, changed) == (
            (TEST_IP, True) if scenario == "removed" else (None, False)
        )
        assert table["reservations"] == [other]

    requests = api._async_client_request.await_args_list
    assert [call.args[2]["operation"] for call in requests] == expected_operations
    if "remove" in expected_operations:
        assert requests[1].args[1:] == (
            "addr_reservation",
            {
                "operation": "remove",
                "params": {"reservation_list": ["02-00-00-00-00-01"]},
            },
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("before", "online", "after", "result", "writes"),
    [
        ([], True, True, True, 1),
        ([{"mac": TEST_MAC, "ip": TEST_IP}], True, True, False, 0),
        ([{"mac": TEST_MAC, "ip": "192.168.68.99"}], True, True, ValueError, 0),
        ([{"mac": "02:00:00:00:00:02", "ip": TEST_IP}], True, True, ValueError, 0),
        ([{"mac": "bad", "ip": TEST_IP}], True, True, UnexpectedApiException, 0),
        ([], False, True, ValueError, 0),
        ([], True, False, UnexpectedApiException, 1),
    ],
)
async def test_reserve_current_ip_validates_and_reads_back(
    before, online, after, result, writes
):
    api = _api({"result": {"sysmode": "Router"}})
    written = False

    async def request(context, form, payload):
        nonlocal written
        assert api._operation_lock.locked()
        if form == "client_list":
            return {
                "result": {
                    "client_list": [{"mac": TEST_MAC, "ip": TEST_IP, "online": online}]
                }
            }
        assert form == "addr_reservation"
        if payload["operation"] == "add":
            assert not written
            assert payload["params"] == {
                "reservation_list": [{"mac": TEST_MAC.replace(":", "-"), "ip": TEST_IP}]
            }
            written = True
            return {"error_code": 0}
        assert payload["operation"] == "getlist"
        rows = [{"mac": TEST_MAC, "ip": TEST_IP}] if written and after else before
        return {"result": {"reservation_list": rows}}

    api._async_client_request = AsyncMock(side_effect=request)
    if isinstance(result, type):
        with pytest.raises(result):
            await api.async_reserve_current_ip(TEST_MAC)
    else:
        ip, changed, table = await api.async_reserve_current_ip(TEST_MAC)
        assert (ip, changed) == (TEST_IP, result)
        assert table["reservations"] == [{"mac": TEST_MAC, "ip": TEST_IP}]
    assert written == bool(writes)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "error_key"),
    [
        ("AP", "reservation_access_point"),
        ("Mobile_AP", "reservation_access_point"),
        ("unknown", "reservation_mode_unknown"),
        (None, "reservation_mode_unknown"),
    ],
)
@pytest.mark.parametrize(
    "method", ["async_reserve_current_ip", "async_remove_address_reservation"]
)
async def test_reservation_writes_require_router_mode(mode, error_key, method):
    api = _api({"result": {"sysmode": mode}})
    with pytest.raises(ReservationPreconditionError, match=error_key):
        await getattr(api, method)(TEST_MAC)
    api._async_post.assert_awaited_once_with(
        "Read Deco operating mode",
        "http://192.168.1.1/cgi-bin/luci/;stok=None/admin/device",
        params={"form": "mode"},
        data="payload",
    )
    api._encode_payload.assert_called_once_with({"operation": "read"})


@pytest.mark.asyncio
async def test_reserve_current_ip_stops_when_mode_read_fails():
    api = _api({})
    api._async_post.side_effect = UnexpectedApiException()
    with pytest.raises(ReservationPreconditionError, match="reservation_mode_unknown"):
        await api.async_reserve_current_ip(TEST_MAC)
    assert api._async_post.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "table", [{}, {"reservation_list": None}, {"reservation_list": False}]
)
async def test_reserve_current_ip_refuses_an_unconfirmed_table(table):
    api = _api({"result": {"sysmode": "Router"}})
    api._async_client_request = AsyncMock(return_value={"result": table})
    with pytest.raises(UnexpectedApiException):
        await api.async_reserve_current_ip(TEST_MAC)
    api._async_client_request.assert_awaited_once_with(
        "List address reservations", "addr_reservation", {"operation": "getlist"}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("reply_lost", [True, False])
async def test_reserve_current_ip_never_replays_a_write(reply_lost):
    api = _api({"result": {"sysmode": "Router"}})
    api._async_client_request = AsyncMock(
        side_effect=[
            {"result": {"reservation_list": []}},
            {
                "result": {
                    "client_list": [{"mac": TEST_MAC, "ip": TEST_IP, "online": True}]
                }
            },
            TimeoutException() if reply_lost else {"error_code": 0},
            {"result": {"reservation_list": []}},
        ]
    )
    with pytest.raises(TimeoutException if reply_lost else UnexpectedApiException):
        await api.async_reserve_current_ip(TEST_MAC)
    operations = [
        call.args[2]["operation"] for call in api._async_client_request.await_args_list
    ]
    assert operations == (
        ["getlist", "read", "add"]
        if reply_lost
        else ["getlist", "read", "add", "getlist"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("remove", [False, True])
@pytest.mark.parametrize(
    ("client_known", "access_point", "enabled"),
    [
        (True, False, True),
        (False, False, True),
        (True, True, True),
        (True, False, False),
    ],
)
async def test_reservation_action_uses_only_the_trackers_entry(
    client_known, access_point, enabled, remove
):
    tracker = SimpleNamespace(
        domain="device_tracker",
        platform=DOMAIN,
        config_entry_id="mesh-a",
        unique_id=TEST_MAC,
    )
    operation = AsyncMock(return_value=(TEST_IP, True, TABLE))
    api = SimpleNamespace()
    if remove:
        api.async_remove_address_reservation = operation
    else:
        api.async_reserve_current_ip = operation
    if access_point:
        operation.side_effect = ReservationPreconditionError("reservation_access_point")
    reservations = MagicMock()
    hass = MagicMock(
        data={
            DOMAIN: {
                "mesh-a": {
                    COORDINATOR_DECOS_KEY: SimpleNamespace(api=api),
                    COORDINATOR_CLIENTS_KEY: SimpleNamespace(
                        data={TEST_MAC: object()} if client_known else {}
                    ),
                    COORDINATOR_RESERVATIONS_KEY: reservations,
                }
            }
        }
    )
    registry = MagicMock()
    registry.async_get.return_value = tracker
    with (
        patch(
            "custom_components.tplink_deco.services.entity_registry.async_get",
            return_value=registry,
        ),
        patch(
            "custom_components.tplink_deco.services.async_get_target_entry",
            return_value=SimpleNamespace(
                entry_id="mesh-a",
                data={CONF_EXPERIMENTAL_DHCP_RESERVATIONS: True} if enabled else {},
            ),
        ) as target,
        patch(
            "custom_components.tplink_deco.services.async_register_admin_service"
        ) as register,
    ):
        async_setup_services(hass)
        registration = next(
            call
            for call in register.call_args_list
            if call.args[2]
            == (
                SERVICE_REMOVE_DHCP_RESERVATION
                if remove
                else SERVICE_RESERVE_CURRENT_IP
            )
        )
        action = registration.args[3]
        call = SimpleNamespace(data={"entity_id": "device_tracker.test"})
        if remove:
            schema = registration.kwargs["schema"]
            for fields in ({}, {"confirm": False}):
                with pytest.raises(Invalid):
                    schema({**call.data, **fields})
            call.data = schema({**call.data, "confirm": True})
        if not enabled:
            with pytest.raises(ServiceValidationError) as err:
                await action(call)
            assert err.value.translation_key == "reservation_writes_disabled"
            operation.assert_not_awaited()
        elif access_point:
            with pytest.raises(ServiceValidationError) as err:
                await action(call)
            assert err.value.translation_key == "reservation_access_point"
            reservations.async_set_updated_data.assert_not_called()
        elif client_known:
            assert await action(call) == {
                "removed_ip" if remove else "reserved_ip": TEST_IP,
                "changed": True,
            }
            operation.assert_awaited_once_with(TEST_MAC)
            reservations.async_set_updated_data.assert_called_once_with(TABLE)
        else:
            with pytest.raises(ServiceValidationError):
                await action(call)
            operation.assert_not_awaited()
        target.assert_called_once_with(hass, "mesh-a")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sysmode", "expected"),
    [
        ("AP", OPERATING_MODE_ACCESS_POINT),
        (" Router ", OPERATING_MODE_ROUTER),
        (None, OPERATING_MODE_UNKNOWN),
    ],
)
async def test_mode_read_and_diagnostic_sensor(sysmode, expected):
    api = _api({"result": {"sysmode": sysmode, "workmode": "FAP"}})
    mode = await api.async_get_operating_mode()
    assert mode == expected

    master = TpLinkDeco(TEST_MAC)
    decos = MagicMock(data=TpLinkDecoData(master, {TEST_MAC: master}))
    mode_coordinator = MagicMock(data=(TEST_MAC, mode), last_update_success=True)
    entity = TplinkDecoOperatingModeSensor(mode_coordinator, decos, master)
    assert entity.available
    assert entity.native_value == expected
    mode_coordinator.data = ("other-master", OPERATING_MODE_ROUTER)
    assert entity.native_value == OPERATING_MODE_UNKNOWN


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "result",
    [{"reservation_list": {}}, {"reservation_list": []}, {}],
)
async def test_list_address_reservations_accepts_empty_table(result):
    api = _api({"error_code": 0, "result": result})

    assert await api._async_list_address_reservations() == {
        "reservations": [],
        "max_count": None,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("max_count", [True, "200", None, 1.5])
async def test_list_address_reservations_ignores_invalid_max_count(max_count):
    api = _api(
        {
            "result": {
                "reservation_list": [],
                "reservation_list_max_count": max_count,
            }
        }
    )

    assert (await api._async_list_address_reservations())["max_count"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        {},
        {"result": "x"},
        {"result": {"reservation_list": "x"}},
        {"result": {"reservation_list": False}},
    ],
)
async def test_list_address_reservations_rejects_invalid_response(response):
    api = _api(response)

    with pytest.raises(UnexpectedApiException):
        await api._async_list_address_reservations()


@pytest.mark.asyncio
async def test_list_address_reservations_refuses_legacy_firmware():
    api = _api({"result": {"reservation_list": []}})
    api._outer_id = "outer-session"

    with pytest.raises(UnsupportedFirmwareException):
        await api._async_list_address_reservations()
    api._async_post.assert_not_awaited()


@pytest.mark.asyncio
async def test_public_list_holds_operation_lock_and_uses_retry():
    api = _api({})
    calls = []

    async def fake_retry(func):
        calls.append((func, api._operation_lock.locked()))
        return TABLE

    api._async_call_with_retry = fake_retry

    assert await api.async_list_address_reservations() == TABLE
    assert calls == [(api._async_list_address_reservations, True)]
    assert not api._operation_lock.locked()


@pytest.mark.asyncio
async def test_coordinator_respects_polling_pause():
    coordinator = _coordinator(TABLE)
    coordinator._deco_coordinator.paused = True
    coordinator.api.async_list_address_reservations = AsyncMock()

    assert await coordinator._async_update_data() == TABLE
    coordinator.api.async_list_address_reservations.assert_not_awaited()


@pytest.mark.asyncio
async def test_coordinator_returns_table_and_keeps_polling():
    coordinator = _coordinator()
    coordinator.update_interval = None
    coordinator.api.async_list_address_reservations = AsyncMock(return_value=TABLE)

    assert await coordinator._async_update_data() == TABLE
    assert coordinator.update_interval == RESERVATIONS_UPDATE_INTERVAL


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        UnexpectedApiException("error_code=-1"),
        UnsupportedFirmwareException("legacy"),
    ],
)
async def test_coordinator_stops_polling_when_unsupported(error):
    coordinator = _coordinator()
    coordinator.api.async_list_address_reservations = AsyncMock(side_effect=error)

    assert await coordinator._async_update_data() is None
    assert coordinator.update_interval is None


@pytest.mark.asyncio
async def test_coordinator_reports_failure_after_success():
    coordinator = _coordinator(TABLE)
    coordinator.api.async_list_address_reservations = AsyncMock(
        side_effect=UnexpectedApiException("error_code=-1")
    )

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    assert coordinator.update_interval == RESERVATIONS_UPDATE_INTERVAL


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [LoginInvalidException(3), LoginForbiddenException()])
async def test_coordinator_raises_auth_failures(error):
    coordinator = _coordinator()
    coordinator.api.async_list_address_reservations = AsyncMock(side_effect=error)

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()


@pytest.mark.asyncio
async def test_coordinator_leaves_transport_errors_to_the_update_coordinator():
    coordinator = _coordinator()
    error = TimeoutException()
    coordinator.api.async_list_address_reservations = AsyncMock(side_effect=error)

    with pytest.raises(TimeoutException):
        await coordinator._async_update_data()
    assert coordinator.update_interval == RESERVATIONS_UPDATE_INTERVAL


def test_reserved_ip_lookup_ignores_mac_notation():
    coordinator = _coordinator(TABLE)

    assert coordinator.reserved_ip_for("aa-bb-cc-dd-ee-01") == "192.168.68.10"
    assert coordinator.reserved_ip_for("AA:BB:CC:DD:EE:03") is None
    assert coordinator.reserved_ip_for(None) is None
    assert _coordinator().reserved_ip_for("AA:BB:CC:DD:EE:01") is None


@pytest.mark.parametrize(
    "mac,expected",
    [
        ("aa-bb-cc-dd-ee-01", "AA:BB:CC:DD:EE:01"),
        ("AA:BB:CC:DD:EE:01", "AA:BB:CC:DD:EE:01"),
        ("AABBCCDDEE01", "AA:BB:CC:DD:EE:01"),
        ("GG:BB:CC:DD:EE:01", None),
        ("short", None),
        (None, None),
    ],
)
def test_normalize_mac(mac, expected):
    assert normalize_mac(mac) == expected


def _sensor_coordinators():
    master_deco = TpLinkDeco("AA:BB:CC:DD:EE:00")
    master_deco.name = "Living Room"
    coordinator_decos = MagicMock()
    coordinator_decos.data = TpLinkDecoData(master_deco, {master_deco.mac: master_deco})
    client = TpLinkDecoClient("AA-BB-CC-DD-EE-01")
    client.name = "Printer"
    coordinator_clients = MagicMock()
    coordinator_clients.data = {client.mac: client}
    coordinator_clients.has_successful_refresh = False
    coordinator_reservations = MagicMock(last_update_success=True)
    coordinator_reservations.data = TABLE
    return master_deco, coordinator_decos, coordinator_clients, coordinator_reservations


def test_address_reservations_sensor():
    master_deco, decos, clients, reservations = _sensor_coordinators()

    entity = TplinkAddressReservationsSensor(
        decos, clients, reservations, master_deco.mac
    )

    assert entity.unique_id == f"{master_deco.mac}_address_reservations"
    assert entity.translation_key == "address_reservations"
    assert entity.available
    assert entity.native_value == 2
    assert entity.extra_state_attributes == {
        "max_count": 200,
        "reservations": [
            {"mac": "AA:BB:CC:DD:EE:01", "ip": "192.168.68.10", "name": "Printer"},
            {"mac": "AA:BB:CC:DD:EE:02", "ip": "192.168.68.11", "name": None},
        ],
    }

    reservations.data = None
    assert not entity.available
    assert entity.native_value is None

    reservations.data = TABLE
    reservations.last_update_success = False
    assert not entity.available


@pytest.mark.asyncio
@pytest.mark.parametrize("has_master", [True, False])
async def test_sensor_platform_adds_reservation_sensor_once(has_master):
    master_deco, decos, clients, reservations = _sensor_coordinators()
    if not has_master:
        decos.data.master_deco = None
    reservations.data = None
    entry = MagicMock(entry_id="deco-entry")
    hass = SimpleNamespace(
        data={
            DOMAIN: {
                entry.entry_id: {
                    COORDINATOR_DECOS_KEY: decos,
                    COORDINATOR_CLIENTS_KEY: clients,
                    COORDINATOR_MOBILE_KEY: MagicMock(data=None),
                    COORDINATOR_RESERVATIONS_KEY: reservations,
                }
            }
        }
    )
    registry = MagicMock()
    registry.async_get_entity_id.return_value = None
    entities = []

    with (
        patch.object(sensor.er, "async_get", return_value=registry),
        patch.object(sensor, "async_dispatcher_connect"),
    ):
        await sensor.async_setup_entry(hass, entry, entities.extend)

    def reservation_sensors():
        return [e for e in entities if isinstance(e, TplinkAddressReservationsSensor)]

    assert reservation_sensors() == []

    (on_update,) = reservations.async_add_listener.call_args.args
    reservations.data = TABLE
    on_update()
    on_update()

    assert len(reservation_sensors()) == (1 if has_master else 0)


@pytest.mark.parametrize(
    "data,expected",
    [
        (
            TABLE,
            {
                "last_update_success": True,
                "supported": True,
                "update_interval_seconds": 300.0,
                "count": 2,
                "max_count": 200,
            },
        ),
        (
            None,
            {
                "last_update_success": True,
                "supported": False,
                "update_interval_seconds": None,
                "count": None,
                "max_count": None,
            },
        ),
    ],
)
def test_reservations_diagnostics(data, expected):
    coordinator = MagicMock(
        data=data,
        last_update_success=True,
        update_interval=timedelta(minutes=5) if data is not None else None,
    )

    assert _reservations_diagnostics(coordinator) == expected


@pytest.mark.asyncio
async def test_resume_polling_refreshes_reservations():
    decos = MagicMock(paused=True)
    decos.async_request_refresh = AsyncMock()
    reservations = MagicMock()
    reservations.async_request_refresh = AsyncMock()
    entry = MagicMock(entry_id="deco-entry")
    hass = MagicMock(
        data={
            DOMAIN: {
                entry.entry_id: {
                    COORDINATOR_DECOS_KEY: decos,
                    COORDINATOR_RESERVATIONS_KEY: reservations,
                }
            }
        }
    )

    with (
        patch(
            "custom_components.tplink_deco.services.async_get_target_entry",
            return_value=entry,
        ),
        patch("custom_components.tplink_deco.services.async_register_admin_service"),
    ):
        async_setup_services(hass)
        handler = next(
            call.args[2]
            for call in hass.services.async_register.call_args_list
            if call.args[:2] == (DOMAIN, SERVICE_RESUME_POLLING)
        )
        await handler(SimpleNamespace(data={}, service=SERVICE_RESUME_POLLING))

    assert decos.paused is False
    reservations.async_request_refresh.assert_awaited_once_with()
