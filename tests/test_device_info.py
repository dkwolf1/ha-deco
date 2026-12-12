"""Tests for linking satellite Decos to their main Deco."""

from dataclasses import is_dataclass
from unittest.mock import Mock

import pytest

from custom_components.tplink_deco import device
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.coordinator import TpLinkDeco


@pytest.fixture
def decos():
    """Return a satellite and a main Deco."""
    return TpLinkDeco("AA:BB:CC:DD:EE:01"), TpLinkDeco("AA:BB:CC:DD:EE:02")


def test_legacy_satellite_uses_main_deco_identifier(monkeypatch, decos):
    satellite, main = decos
    monkeypatch.delattr(
        device.device_registry, "async_get_device_id_by_identifier", raising=False
    )
    monkeypatch.setattr(device, "DeviceInfo", dict)

    info = device.create_device_info(satellite, main)

    assert info["via_device"] == (DOMAIN, main.mac)
    assert "via_device_id" not in info
    assert "via_device" not in device.create_device_info(main, main)


def test_satellite_uses_registered_device_id_without_mapping_writes(monkeypatch, decos):
    satellite, main = decos
    coordinator = Mock()
    registry = Mock()
    registry.async_get_or_create.return_value.id = "main-device-id"
    monkeypatch.setattr(
        device.device_registry, "async_get", Mock(return_value=registry)
    )
    monkeypatch.setattr(
        device.device_registry,
        "async_get_device_id_by_identifier",
        Mock(),
        raising=False,
    )

    if is_dataclass(device.DeviceInfo):

        def reject_mapping_write(*_args):
            pytest.fail("DeviceInfo must not be changed using dictionary syntax")

        monkeypatch.setattr(
            device.DeviceInfo, "__setitem__", reject_mapping_write, raising=False
        )
    else:
        monkeypatch.setattr(device, "DeviceInfo", dict)

    info = device.create_device_info(satellite, main, coordinator)

    if is_dataclass(info):
        assert info.via_device_id == "main-device-id"
    else:
        assert info["via_device_id"] == "main-device-id"
    kwargs = registry.async_get_or_create.call_args.kwargs
    assert kwargs["identifiers"] == {(DOMAIN, main.mac)}
    assert kwargs["config_entry_id"] == coordinator.config_entry.entry_id
    device.create_device_info(main, main, coordinator)
    registry.async_get_or_create.assert_called_once()
