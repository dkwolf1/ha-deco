"""Tests for on-demand Deco mesh health checks."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import Mock

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import State
from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.tplink_deco import mesh_health
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.const import MESH_HEALTH_KEY
from custom_components.tplink_deco.coordinator import TpLinkDeco
from custom_components.tplink_deco.services import async_setup_services


def _deco(index, address, *, master=False):
    deco = TpLinkDeco(f"00:11:22:33:44:{index:02X}")
    deco.name = f"Deco {index}"
    deco.master = master
    deco.ip_address = address
    return deco


def _health(*decos):
    coordinator = SimpleNamespace(
        config_entry=SimpleNamespace(entry_id="entry"),
        hass=Mock(),
        data=SimpleNamespace(
            master_deco=next((deco for deco in decos if deco.master), None),
            decos={deco.mac: deco for deco in decos},
        ),
    )
    return mesh_health.DecoMeshHealth(coordinator)


@pytest.mark.parametrize(
    ("backhaul", "expected"),
    [
        ("wired", ["LAN"]),
        ("Ethernet", ["LAN"]),
        ("band2_4", ["2.4 GHz"]),
        ("band5", ["5 GHz"]),
        ("band5_2, band2_4, band5_1", ["2.4 GHz", "5 GHz"]),
        ("band6", ["6 GHz"]),
        ("wireless", []),
        (None, []),
    ],
)
def test_connection_labels_follow_reported_backhaul(backhaul, expected):
    assert mesh_health._connection_labels(backhaul) == expected


@pytest.mark.asyncio
async def test_mesh_check_reports_partial_loss_no_reply_and_unavailable(monkeypatch):
    main = _deco(1, "192.0.2.1", master=True)
    satellite = _deco(2, "192.0.2.2")
    satellite.connection_type = ["band5", "band2_4"]
    unavailable = _deco(3, "192.0.2.3")
    no_address = _deco(4, None)
    multicast = _deco(5, "224.0.0.1")
    not_sent = _deco(6, "192.0.2.6")
    health = _health(main, satellite, unavailable, no_address, multicast, not_sent)
    probe = AsyncMock(
        side_effect=[
            SimpleNamespace(packets_sent=5, packets_received=2, avg_rtt=18.9),
            SimpleNamespace(packets_sent=5, packets_received=0, avg_rtt=0),
            PermissionError,
            SimpleNamespace(packets_sent=0, packets_received=0, avg_rtt=0),
        ]
    )
    monkeypatch.setattr(mesh_health, "async_ping", probe)
    dispatcher = Mock()
    monkeypatch.setattr(mesh_health, "async_dispatcher_send", dispatcher)
    sensor = mesh_health.DecoMeshHealthSensor(health)
    button = mesh_health.DecoMeshHealthButton(health)
    assert sensor.native_value is None
    info = button.device_info
    identifiers = info["identifiers"] if isinstance(info, dict) else info.identifiers
    assert identifiers == {(DOMAIN, main.mac)}
    await button.async_press()

    nodes = sensor.extra_state_attributes["nodes"]
    assert sensor.native_value.isoformat() == health.result["checked_at"]
    assert sensor.extra_state_attributes["nodes_responding"] == 1
    assert sensor.extra_state_attributes["nodes_total"] == 6
    assert nodes[0]["role"] == "main"
    assert nodes[0]["connections"] == []
    assert nodes[0]["packets_missed"] == 3
    assert nodes[0]["packet_loss_percent"] == 60
    assert nodes[0]["average_latency_ms"] == 18.9
    assert nodes[1]["status"] == "no_reply"
    assert nodes[1]["average_latency_ms"] is None
    assert nodes[1]["backhaul"] == "band5, band2_4"
    assert nodes[1]["connections"] == ["2.4 GHz", "5 GHz"]
    assert [node["status"] for node in nodes[2:]] == [
        "probe_unavailable",
        "no_address",
        "no_address",
        "probe_unavailable",
    ]
    assert all(call.kwargs["privileged"] is False for call in probe.await_args_list)
    assert [call.args[0] for call in probe.await_args_list] == [
        "192.0.2.1",
        "192.0.2.2",
        "192.0.2.3",
        "192.0.2.6",
    ]
    dispatcher.assert_called_once_with(health.coordinator.hass, health.signal)


@pytest.mark.asyncio
async def test_overlapping_requests_do_not_start_another_check(monkeypatch):
    health = _health(_deco(1, "192.0.2.1", master=True))
    started = asyncio.Event()
    release = asyncio.Event()

    async def probe(*args, **kwargs):
        started.set()
        await release.wait()
        return SimpleNamespace(packets_sent=5, packets_received=5, avg_rtt=1)

    monkeypatch.setattr(mesh_health, "async_ping", probe)
    monkeypatch.setattr(mesh_health, "async_dispatcher_send", Mock())
    task = asyncio.create_task(health.async_check())
    await started.wait()
    assert await health.async_check() == {"status": "running"}
    release.set()
    assert (await task)["nodes_responding"] == 1
    assert not health.running


@pytest.mark.asyncio
async def test_mesh_action_requires_explicit_target_with_multiple_entries():
    hass = Mock()
    entries = {
        key: SimpleNamespace(domain=DOMAIN, state=ConfigEntryState.LOADED, entry_id=key)
        for key in ("first", "second")
    }
    hass.config_entries.async_entries.return_value = list(entries.values())
    hass.config_entries.async_get_entry.side_effect = entries.get
    first = AsyncMock(return_value={"status": "completed"})
    second = AsyncMock()
    hass.data = {
        DOMAIN: {
            "first": {MESH_HEALTH_KEY: SimpleNamespace(async_check=first)},
            "second": {MESH_HEALTH_KEY: SimpleNamespace(async_check=second)},
        }
    }
    async_setup_services(hass)
    handler = next(
        call.args[2]
        for call in hass.services.async_register.call_args_list
        if call.args[1] == "check_mesh_health"
    )
    with pytest.raises(ServiceValidationError, match="choose one"):
        await handler(SimpleNamespace(data={}))
    assert await handler(SimpleNamespace(data={"config_entry_id": "first"})) == {
        "status": "completed"
    }
    first.assert_awaited_once()
    second.assert_not_awaited()


RESTORED_ATTRIBUTES = {
    "status": "completed",
    "nodes_total": 2,
    "nodes_responding": 2,
    "nodes": [{"mac": "00:11:22:33:44:01", "status": "replied"}],
    "device_class": "timestamp",
    "friendly_name": "Deco Last mesh check",
}


async def _restored_sensor(state):
    health = _health(_deco(1, "192.0.2.1", master=True))
    sensor = mesh_health.DecoMeshHealthSensor(health)
    sensor.async_get_last_state = AsyncMock(return_value=state)
    await sensor._async_restore_last_check()
    return health, sensor


@pytest.mark.asyncio
async def test_last_mesh_check_is_restored_after_restart():
    health, sensor = await _restored_sensor(
        State(
            "sensor.deco_last_mesh_check",
            "2026-12-13T14:42:21+00:00",
            RESTORED_ATTRIBUTES,
        )
    )

    assert sensor.native_value.isoformat() == "2026-12-13T14:42:21+00:00"
    assert health.result["checked_at"] == "2026-12-13T14:42:21+00:00"
    assert sensor.extra_state_attributes == {
        "status": "completed",
        "nodes_total": 2,
        "nodes_responding": 2,
        "nodes": [{"mac": "00:11:22:33:44:01", "status": "replied"}],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state",
    [
        None,
        State("sensor.deco_last_mesh_check", "unknown"),
        State("sensor.deco_last_mesh_check", "unavailable"),
        State("sensor.deco_last_mesh_check", "not a timestamp"),
    ],
)
async def test_last_mesh_check_stays_unknown_without_a_usable_old_state(state):
    health, sensor = await _restored_sensor(state)

    assert sensor.native_value is None
    assert sensor.extra_state_attributes is None
    assert health.result is None


@pytest.mark.asyncio
async def test_restore_does_not_replace_a_check_from_this_session(monkeypatch):
    health = _health(_deco(1, "192.0.2.1", master=True))
    monkeypatch.setattr(
        mesh_health,
        "async_ping",
        AsyncMock(
            return_value=SimpleNamespace(packets_sent=5, packets_received=5, avg_rtt=1)
        ),
    )
    monkeypatch.setattr(mesh_health, "async_dispatcher_send", Mock())
    await health.async_check()
    checked_at = health.checked_at
    sensor = mesh_health.DecoMeshHealthSensor(health)
    sensor.async_get_last_state = AsyncMock(
        return_value=State(
            "sensor.deco_last_mesh_check",
            "2026-12-13T14:42:21+00:00",
            RESTORED_ATTRIBUTES,
        )
    )

    await sensor._async_restore_last_check()

    assert health.checked_at == checked_at
    sensor.async_get_last_state.assert_not_awaited()
