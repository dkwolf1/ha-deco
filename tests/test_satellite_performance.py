"""Tests for optional, separately authenticated satellite performance."""

from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import Mock

from homeassistant.helpers.update_coordinator import UpdateFailed
import pytest

from custom_components.tplink_deco import satellite_performance as performance
from custom_components.tplink_deco.exceptions import LoginInvalidException
from custom_components.tplink_deco.tls import DecoTlsPinError

PIN = "ab" * 32


def mesh():
    master = SimpleNamespace(ip_address="192.168.1.1", master=True, online=True)
    sat = SimpleNamespace(ip_address="192.168.1.2", master=False, online=True)
    other = SimpleNamespace(ip_address="192.168.1.3", master=False, online=True)
    return SimpleNamespace(
        master_deco=master, decos={"main": master, "sat": sat, "other": other}
    )


def test_satellite_addresses_never_target_the_main_deco_or_a_shared_address():
    data = mesh()
    main = "https://192.168.1.1"
    assert performance.satellite_host(data, "sat", main) == "https://192.168.1.2"
    assert performance.satellite_host(data, "main", main) is None
    assert performance.satellite_host(data, "sat", "https://192.168.1.2") is None
    data.decos["other"].ip_address = data.decos["sat"].ip_address
    assert performance.satellite_host(data, "sat", main) is None
    data.decos["sat"].ip_address = "203.0.113.1"
    assert performance.satellite_host(data, "sat", main) is None


def test_performance_preserves_zero_and_ignores_invalid_metrics():
    assert performance.performance_percentages(
        {"result": {"cpu_usage": 0, "mem_usage": 0.471}}
    ) == {"cpu_usage": 0, "mem_usage": 47.1}
    assert (
        performance.performance_percentages(
            {"result": {"cpu_usage": True, "mem_usage": 1.1}}
        )
        == {}
    )


@pytest.mark.asyncio
async def test_satellites_use_distinct_pins_and_sessions_and_fail_independently(
    monkeypatch,
):
    failed = SimpleNamespace(
        async_get_performance=AsyncMock(side_effect=DecoTlsPinError("tls_pin_mismatch"))
    )
    healthy = SimpleNamespace(
        async_get_performance=AsyncMock(
            return_value={"result": {"cpu_usage": 0.1, "mem_usage": 0.4}}
        )
    )
    api_factory = Mock(side_effect=[failed, healthy])
    monkeypatch.setattr(performance, "TplinkDecoApi", api_factory)
    monkeypatch.setattr(performance, "async_get_clientsession", Mock())
    create_issue = Mock()
    monkeypatch.setattr(performance.ir, "async_create_issue", create_issue)
    decos = SimpleNamespace(data=mesh(), paused=False)
    entry = Mock(
        data={
            "host": "https://192.168.1.1",
            "username": "admin",
            "password": "test",
            "satellite_performance": {"sat": PIN, "other": "cd" * 32, "main": PIN},
        },
    )
    hass = Mock(async_add_executor_job=AsyncMock(return_value="ef" * 32))
    coordinators = performance.create_satellite_coordinators(hass, entry, decos)
    assert set(coordinators) == {"sat", "other"}
    with pytest.raises(UpdateFailed, match="certificate"):
        await coordinators["sat"]._async_update_data()
    with pytest.raises(UpdateFailed, match="certificate"):
        await coordinators["sat"]._async_update_data()
    failed.async_get_performance.assert_awaited_once()
    create_issue.assert_called_once()
    assert create_issue.call_args.kwargs["data"]["mac"] == "sat"
    assert await coordinators["other"]._async_update_data() == {
        "cpu_usage": 10,
        "mem_usage": 40,
    }
    assert [call.args[1] for call in api_factory.call_args_list] == [
        "https://192.168.1.2",
        "https://192.168.1.3",
    ]
    assert [call.kwargs["tls_fingerprint"] for call in api_factory.call_args_list] == [
        PIN,
        "cd" * 32,
    ]
    decos.paused = True
    await coordinators["other"]._async_update_data()
    healthy.async_get_performance.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["changed", "credentials"])
async def test_satellite_recovery_only_retries_auth_with_a_trusted_pin(
    monkeypatch, failure
):
    error = (
        DecoTlsPinError("tls_pin_mismatch")
        if failure == "changed"
        else LoginInvalidException("login rejected")
    )
    initial = Mock(async_get_performance=AsyncMock(side_effect=error))
    recovered = Mock(
        async_get_performance=AsyncMock(return_value={"result": {"cpu_usage": 0.1}})
    )
    monkeypatch.setattr(
        performance, "TplinkDecoApi", Mock(side_effect=[initial, recovered])
    )
    monkeypatch.setattr(performance, "async_get_clientsession", Mock())
    create, delete = Mock(), Mock()
    monkeypatch.setattr(performance.ir, "async_create_issue", create)
    monkeypatch.setattr(performance.ir, "async_delete_issue", delete)
    hass = Mock(async_add_executor_job=AsyncMock(return_value=PIN))
    entry = Mock(
        data={"host": "https://192.168.1.1", "username": "admin", "password": "test"}
    )
    controller = performance.SatellitePerformanceCoordinator(
        hass, entry, SimpleNamespace(data=mesh(), paused=False), "sat", PIN
    )
    with pytest.raises(UpdateFailed):
        await controller._async_update_data()
    if failure == "changed":
        assert await controller._async_update_data() == {"cpu_usage": 10}
        hass.async_add_executor_job.assert_awaited_once_with(
            performance.read_https_fingerprint, "https://192.168.1.2"
        )
        create.assert_called_once()
        delete.assert_called_once()
    else:
        with pytest.raises(UpdateFailed, match="login rejected"):
            await controller._async_update_data()
        create.assert_not_called()
        hass.async_add_executor_job.assert_not_awaited()
    initial.async_get_performance.assert_awaited_once()


def test_satellite_pin_save_changes_only_the_selected_satellite():
    hass = Mock()
    entry = Mock(data={"satellite_performance": {"sat": PIN, "other": "cd" * 32}})
    controller = performance.SatellitePerformanceCoordinator(
        hass, entry, Mock(), "sat", PIN
    )
    assert controller.async_save_repair_key(dict(entry.data), "ef" * 32)
    hass.config_entries.async_update_entry.assert_called_once_with(
        entry, data={"satellite_performance": {"sat": "ef" * 32, "other": "cd" * 32}}
    )
