"""Tests for Deco node and client trackers."""

from types import SimpleNamespace
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest

from custom_components.tplink_deco import device_tracker
from custom_components.tplink_deco.const import ATTR_CONNECTION_TYPE
from custom_components.tplink_deco.const import ATTR_DECO_DEVICE
from custom_components.tplink_deco.const import ATTR_DECO_MAC
from custom_components.tplink_deco.const import ATTR_RESERVED_IP
from custom_components.tplink_deco.const import ATTR_UPLINK_SOURCE
from custom_components.tplink_deco.const import CONF_CLIENT_POSTFIX
from custom_components.tplink_deco.const import CONF_CLIENT_PREFIX
from custom_components.tplink_deco.const import CONF_DECO_POSTFIX
from custom_components.tplink_deco.const import CONF_DECO_PREFIX
from custom_components.tplink_deco.const import CONF_ENABLE_NEW_CLIENT_TRACKERS
from custom_components.tplink_deco.const import COORDINATOR_CLIENTS_KEY
from custom_components.tplink_deco.const import COORDINATOR_DECOS_KEY
from custom_components.tplink_deco.const import COORDINATOR_RESERVATIONS_KEY
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.coordinator import TpLinkDeco
from custom_components.tplink_deco.coordinator import TpLinkDecoClient
from custom_components.tplink_deco.coordinator import TpLinkDecoData
from custom_components.tplink_deco.reservations import (
    TplinkDecoReservationsUpdateCoordinator,
)


def _node(number, name, **fields):
    deco = TpLinkDeco(f"02:00:00:00:00:{number:02x}")
    deco.update({"group_status": "connected", "custom_nickname": name, **fields})
    return deco


def _topology(*nodes):
    return TpLinkDecoData(
        next((node for node in nodes if node.master), None),
        {node.mac: node for node in nodes},
    )


def test_client_tracker_clears_ambiguous_attachment_attributes():
    main = _node(1, "Main", role="master")
    client = TpLinkDecoClient("02:00:00:00:01:01")
    client.online = True
    client.deco_mac = main.mac
    client.connection_type = "band5"
    tracker = device_tracker.TplinkDecoClientDeviceTracker(
        MagicMock(data=_topology(main)),
        MagicMock(),
        client,
        "",
        "",
        False,
        enabled_by_default=True,
    )
    assert tracker.extra_state_attributes[ATTR_DECO_DEVICE] == "Main"

    client.deco_mac = None
    client.connection_type = None
    client.ambiguous_deco_macs = frozenset({main.mac, "02:00:00:00:00:02"})
    assert tracker._update_from_client()

    assert tracker.is_connected
    assert tracker.extra_state_attributes[ATTR_DECO_MAC] is None
    assert tracker.extra_state_attributes[ATTR_DECO_DEVICE] is None
    assert tracker.extra_state_attributes[ATTR_CONNECTION_TYPE] is None


def test_satellite_tracker_reports_actual_uplink_in_wireless_chain():
    main = _node(1, "Cellar", role="master", bssid_5g="00:00:00:26:B2:75")
    lounge = _node(
        2, "Lounge", bssid_5g="00:00:00:05:78:41", bssid_sta_5g="02-00-00-26-b2-75"
    )
    study = _node(3, "Study", bssid_sta_5g="02-00-00-05-78-41")
    coordinator = MagicMock(data=_topology(study, main, lounge))
    tracker = device_tracker.TplinkDecoDeviceTracker(coordinator, study, "", "")
    assert coordinator.data.uplinks == {lounge.mac: main.mac, study.mac: lounge.mac}
    assert tracker.extra_state_attributes[ATTR_DECO_MAC] == lounge.mac
    assert tracker.extra_state_attributes[ATTR_DECO_DEVICE] == "Lounge"

    lounge.online = False
    coordinator.data = _topology(study, main, lounge)
    assert ATTR_DECO_MAC not in tracker.extra_state_attributes
    assert ATTR_DECO_DEVICE not in tracker.extra_state_attributes


def test_explicit_uplink_takes_priority_and_works_on_ethernet():
    main = _node(1, "Main", role="master", bssid_5g="02:00:00:00:01:01")
    parent = _node(2, "Switch side", device_id="parent")
    child = _node(
        3,
        "Child",
        parent_device_id="parent",
        connection_type=["ethernet"],
        bssid_sta_5g=main.bssid_band5,
    )
    assert _topology(main, parent, child).uplinks == {child.mac: parent.mac}
    child.parent_device_id = None
    assert _topology(main, parent, child).uplinks == {}


def test_manual_uplink_only_fills_unreported_wired_links_and_labels_source():
    main = _node(1, "Main", role="master", device_id="main")
    parent = _node(2, "Hallway", connection_type=["wired"], device_id="hall")
    garage = _node(3, "Garage", parent_device_id="hall", connection_type=["band5"])
    decos = {n.mac: n for n in (main, parent, garage)}
    manual = {parent.mac: main.mac, garage.mac: main.mac}
    coordinator = MagicMock(data=TpLinkDecoData(main, decos, manual))
    hall_tracker = device_tracker.TplinkDecoDeviceTracker(coordinator, parent, "", "")
    garage_tracker = device_tracker.TplinkDecoDeviceTracker(coordinator, garage, "", "")
    assert hall_tracker.extra_state_attributes[ATTR_DECO_MAC] == main.mac
    assert hall_tracker.extra_state_attributes[ATTR_UPLINK_SOURCE] == "manual"
    assert garage_tracker.extra_state_attributes[ATTR_DECO_MAC] == parent.mac
    assert garage_tracker.extra_state_attributes[ATTR_UPLINK_SOURCE] == "reported"

    parent.parent_device_id = "main"
    coordinator.data = TpLinkDecoData(main, decos, {parent.mac: garage.mac})
    assert hall_tracker.extra_state_attributes[ATTR_UPLINK_SOURCE] == "reported"
    assert hall_tracker.extra_state_attributes[ATTR_DECO_MAC] == main.mac

    parent.parent_device_id = None
    main.online = False
    coordinator.data = TpLinkDecoData(main, decos, manual)
    assert ATTR_DECO_MAC not in hall_tracker.extra_state_attributes
    assert ATTR_UPLINK_SOURCE not in hall_tracker.extra_state_attributes


def test_manual_uplink_does_not_create_cycles_or_attach_wireless_nodes():
    first = _node(1, "First", device_id="first", connection_type=["lan"])
    second = _node(2, "Second", parent_device_id="first", connection_type=["band5"])
    wireless = _node(3, "Third", connection_type=["band5"])
    decos = {n.mac: n for n in (first, second, wireless)}
    data = TpLinkDecoData(
        decos=decos, manual_uplinks={first.mac: second.mac, wireless.mac: first.mac}
    )
    assert data.uplinks == {second.mac: first.mac}
    assert not data.manual_uplinks


def test_exact_bssid_match_wins_over_unique_suffix_and_ambiguity_is_not_guessed():
    main = _node(1, "Main", role="master", bssid_5g="00:00:00:00:01:01")
    parent = _node(2, "Parent", bssid_5g="02:00:00:00:01:01")
    child = _node(3, "Child", bssid_sta_5g="02:00:00:00:01:01")
    assert _topology(main, parent, child).uplinks == {child.mac: parent.mac}
    child.backhaul_bssid_band5 = "06:00:00:00:01:01"
    assert _topology(main, parent, child).uplinks == {}


def test_conflicting_band_matches_are_not_guessed():
    main = _node(1, "Main", role="master", bssid_2g="02:00:00:00:01:01")
    parent = _node(2, "Parent", bssid_5g="02:00:00:00:01:02")
    child = _node(
        3, "Child", bssid_sta_2g=main.bssid_band2_4, bssid_sta_5g=parent.bssid_band5
    )
    assert _topology(main, parent, child).uplinks == {}


@pytest.mark.parametrize(
    "bssid", [None, "00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF", "bad"]
)
def test_placeholder_or_invalid_bssid_does_not_match(bssid):
    main = _node(1, "Main", role="master", bssid_5g=bssid)
    child = _node(2, "Child", bssid_sta_5g=bssid)
    assert _topology(main, child).uplinks == {}


def test_explicit_cycles_and_self_links_are_ignored():
    main = _node(1, "Main", role="master")
    first = _node(2, "First", device_id="first", parent_device_id="second")
    second = _node(3, "Second", device_id="second", parent_device_id="first")
    third = _node(4, "Third", device_id="third", parent_device_id="third")
    assert _topology(main, first, second, third).uplinks == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("setting", [None, False, True])
@pytest.mark.parametrize("inherited_default", [False, True])
async def test_tracker_default_applies_to_initial_and_later_discovery(
    setting, inherited_default, monkeypatch
):
    monkeypatch.setattr(
        device_tracker.ScannerEntity,
        "entity_registry_enabled_default",
        property(lambda self: inherited_default),
    )
    expected = setting is True or inherited_default
    first = TpLinkDecoClient("AA:BB:CC:DD:EE:01")
    second = TpLinkDecoClient("AA:BB:CC:DD:EE:02")
    clients = MagicMock()
    clients.data = {first.mac: first}
    decos = MagicMock()
    entry_data = {
        CONF_CLIENT_PREFIX: "",
        CONF_CLIENT_POSTFIX: "",
        CONF_DECO_PREFIX: "",
        CONF_DECO_POSTFIX: "",
    }
    if setting is not None:
        entry_data[CONF_ENABLE_NEW_CLIENT_TRACKERS] = setting
    entry = SimpleNamespace(entry_id="deco-entry", data=entry_data)
    hass = SimpleNamespace(
        data={
            DOMAIN: {
                entry.entry_id: {
                    COORDINATOR_CLIENTS_KEY: clients,
                    COORDINATOR_DECOS_KEY: decos,
                    COORDINATOR_RESERVATIONS_KEY: MagicMock(data=None),
                }
            }
        }
    )
    add_entities = MagicMock()

    with (
        patch.object(device_tracker, "_async_setup_decos") as setup_decos,
        patch.object(device_tracker, "async_dispatcher_connect"),
    ):
        await device_tracker.async_setup_entry(hass, entry, add_entities)

    setup_decos.assert_called_once_with(hass, add_entities, decos, "", "")
    (initial,) = add_entities.call_args.args[0]
    assert initial.entity_registry_enabled_default is expected

    clients.data[second.mac] = second
    (on_update,) = clients.async_add_listener.call_args.args
    on_update()

    assert add_entities.call_count == 2
    (discovered,) = add_entities.call_args.args[0]
    assert discovered.unique_id == second.mac
    assert discovered.entity_registry_enabled_default is expected


@pytest.mark.parametrize(
    ("reservations", "expected"),
    [
        (
            {"reservations": [{"mac": "02:00:00:00:01:01", "ip": "10.0.0.5"}]},
            "10.0.0.5",
        ),
        ({"reservations": [{"mac": "02:00:00:00:01:02", "ip": "10.0.0.6"}]}, None),
    ],
)
def test_client_tracker_reports_reserved_ip(reservations, expected):
    main = _node(1, "Main", role="master")
    client = TpLinkDecoClient("02-00-00-00-01-01")
    client.deco_mac = main.mac
    coordinator_reservations = object.__new__(TplinkDecoReservationsUpdateCoordinator)
    coordinator_reservations.data = reservations
    tracker = device_tracker.TplinkDecoClientDeviceTracker(
        MagicMock(data=_topology(main)),
        MagicMock(),
        client,
        "",
        "",
        False,
        enabled_by_default=True,
        coordinator_reservations=coordinator_reservations,
    )

    assert tracker.extra_state_attributes[ATTR_RESERVED_IP] == expected


@pytest.mark.parametrize("coordinator_reservations", [None, MagicMock(data=None)])
def test_client_tracker_omits_reserved_ip_without_table(coordinator_reservations):
    main = _node(1, "Main", role="master")
    client = TpLinkDecoClient("02:00:00:00:01:01")
    client.deco_mac = main.mac
    tracker = device_tracker.TplinkDecoClientDeviceTracker(
        MagicMock(data=_topology(main)),
        MagicMock(),
        client,
        "",
        "",
        False,
        enabled_by_default=True,
        coordinator_reservations=coordinator_reservations,
    )

    assert ATTR_RESERVED_IP not in tracker.extra_state_attributes
