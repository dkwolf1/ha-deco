"""Verify that LED profiles are attributed only to identified nodes."""

from copy import deepcopy
from unittest.mock import Mock

import pytest
from voluptuous import Invalid

from custom_components.tplink_deco.led_status import LedProfileError
from custom_components.tplink_deco.led_status import led_profiles
from custom_components.tplink_deco.led_status import led_writable_nodes
from custom_components.tplink_deco.led_status import write_led_profile
from custom_components.tplink_deco.services import SET_DECO_LED_SCHEDULE_SCHEMA
from custom_components.tplink_deco.services import SET_DECO_LED_SCHEMA

MAIN = "02:00:00:00:00:01"
STUDY = "02:00:00:00:00:02"
HALL = "02:00:00:00:00:03"
GARAGE = "02:00:00:00:00:04"
DEVICES = {
    "device_list": [
        {"device_id": name, "mac": mac, "role": "master" if name == "main" else "slave"}
        for name, mac in (
            ("garage", GARAGE),
            ("hall", HALL),
            ("main", MAIN),
            ("study", STUDY),
        )
    ]
}
CATEGORY = {"devices": [{"device_id": "garage", "led_category": False}]}


def scheduled(node, start):
    return {
        "device_id": node,
        "enable": True,
        "enable_night_mode": True,
        "time_begin": start,
        "time_end": 420,
    }


@pytest.mark.parametrize("missing", ["off_from", "off_until"])
def test_led_schedule_requires_both_times(missing):
    data = {
        "device_id": "test",
        "confirm": True,
        "off_from": "22:30",
        "off_until": "07:00",
    }
    assert SET_DECO_LED_SCHEDULE_SCHEMA(data)["off_from"].hour == 22
    data.pop(missing)
    with pytest.raises(Invalid):
        SET_DECO_LED_SCHEDULE_SCHEMA(data)


def test_led_on_off_does_not_accept_a_schedule():
    data = {"device_id": "test", "confirm": True}
    assert SET_DECO_LED_SCHEMA({**data, "mode": "always_off"})["mode"] == "always_off"
    with pytest.raises(Invalid):
        SET_DECO_LED_SCHEMA({**data, "mode": "scheduled_off"})
    with pytest.raises(Invalid):
        SET_DECO_LED_SCHEMA({**data, "mode": "always_on", "off_from": "22:30"})


def test_individual_profiles_use_device_ids_ignore_global_and_show_follower():
    settings = {
        "led_individual_control": True,
        "enable": False,
        "enable_night_mode": False,
        "schedule": [
            scheduled("study", 1380),
            scheduled("main", 1260),
            {"mac": HALL.replace(":", "-"), "enable": False, "time_begin": 1320},
            scheduled("unknown", 600),
        ],
    }
    assert led_profiles(DEVICES, settings, CATEGORY, MAIN) == {
        MAIN: {"mode": "scheduled_off", "off_from": "21:00", "off_until": "07:00"},
        STUDY: {"mode": "scheduled_off", "off_from": "23:00", "off_until": "07:00"},
        HALL: {"mode": "always_off"},
        GARAGE: {
            "mode": "follows_main",
            "main_mode": "scheduled_off",
            "off_from": "21:00",
            "off_until": "07:00",
        },
    }


def test_shared_profile_does_not_assign_unknown_nodes():
    category = {"devices": [{"device_id": "study", "led_category": True}]}
    settings = {
        "led_individual_control": False,
        "enable": True,
        "enable_night_mode": False,
    }
    assert led_profiles(DEVICES, settings, category, MAIN) == {
        MAIN: {"mode": "always_on"},
        STUDY: {"mode": "always_on"},
    }


def test_led_writable_hint_includes_individual_profiles_but_not_followers():
    settings = {
        "led_individual_control": True,
        "schedule": [
            scheduled("main", 1260),
            scheduled("study", 1380),
            scheduled("hall", 0),
        ],
    }
    categories = {
        "device_list": [
            {"device_id": node, "led_category": node != "garage"}
            for node in ("main", "study", "hall", "garage")
        ]
    }
    assert led_writable_nodes(DEVICES, settings, categories, MAIN) == {
        MAIN,
        STUDY,
        HALL,
    }
    settings["schedule"].pop()
    assert not led_writable_nodes(DEVICES, settings, categories, MAIN)
    settings["led_individual_control"] = False
    assert not led_writable_nodes(DEVICES, settings, categories, MAIN)


@pytest.mark.parametrize("start", [-1, 1440, None, "1380"])
def test_duplicate_ids_and_invalid_times_do_not_become_a_sensor_value(start):
    settings = {
        "led_individual_control": True,
        "schedule": [
            scheduled("main", start),
            scheduled("study", 30),
            scheduled("study", 60),
        ],
    }
    assert led_profiles(DEVICES, settings, CATEGORY, MAIN) == {}


@pytest.mark.parametrize(
    "scenario",
    [
        "ok",
        "other_changed",
        "global",
        "follower",
        "no_change",
        "master",
        "role_mismatch",
    ],
)
def test_write_led_is_scoped_and_verifies_other_profiles(scenario):
    settings = {
        "led_individual_control": scenario != "global",
        "enable": False,
        "schedule": [
            scheduled("main", 1260),
            scheduled("study", 1380),
            scheduled("hall", 0),
        ],
    }
    after = deepcopy(settings)
    after["schedule"][0 if scenario == "master" else 1]["time_begin"] = 1350
    after["schedule"].reverse()
    if scenario == "other_changed":
        after["schedule"][0]["enable"] = False
    category = {
        "device_list": [
            {"device_id": name, "led_category": name != "garage"}
            for name in ("main", "study", "hall", "garage")
        ]
    }
    client = Mock()
    client.get.side_effect = [DEVICES, category, settings, after]
    client.set.return_value = None
    target = {"follower": GARAGE, "master": MAIN, "role_mismatch": MAIN}.get(
        scenario, STUDY
    )
    master_mac = HALL if scenario == "role_mismatch" else MAIN
    begin = 1380 if scenario == "no_change" else 1350
    if scenario in ("global", "follower", "role_mismatch"):
        with pytest.raises(LedProfileError):
            write_led_profile(client, target, "scheduled_off", begin, 420, master_mac)
        client.set.assert_not_called()
        return
    if scenario == "other_changed":
        with pytest.raises(LedProfileError, match="Other LED settings changed"):
            write_led_profile(client, target, "scheduled_off", begin, 420)
    else:
        result = write_led_profile(
            client, target, "scheduled_off", begin, 420, master_mac
        )
        assert result["changed"] == (scenario != "no_change")
        assert result["other_profiles_unchanged"] is True
        if scenario == "master":
            before_profiles = led_profiles(DEVICES, settings, category, MAIN)
            after_profiles = led_profiles(DEVICES, after, category, MAIN)
            assert after_profiles[STUDY] == before_profiles[STUDY]
            assert after_profiles[HALL] == before_profiles[HALL]
            assert after_profiles[MAIN]["off_from"] == "22:30"
            assert after_profiles[GARAGE]["mode"] == "follows_main"
            assert after_profiles[GARAGE]["off_from"] == "22:30"
    if scenario == "no_change":
        client.set.assert_not_called()
    else:
        node = "main" if scenario == "master" else "study"
        client.set.assert_called_once_with(
            "led_set",
            {"led_individual_control": True, "schedule": [scheduled(node, 1350)]},
            confirm=True,
        )
