"""Read Deco LED profiles from the authenticated TMP session."""

from datetime import timedelta
import logging

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.helpers.update_coordinator import UpdateFailed

from .api import normalize_mac
from .device import create_device_info
from .wifi_optimization import DecoSshKeyChanged

_LOGGER = logging.getLogger(__name__)
_ID_FIELDS = ("device_id", "deviceId", "device_mac", "deviceMac", "mac")
_MODES = ("always_on", "always_off", "scheduled_off", "follows_main")
WRITABLE_LED_MODES = _MODES[:3]


class LedProfileError(ValueError):
    """Firmware or topology does not allow a verified single-node change."""


def _payload(value):
    if isinstance(value, dict):
        if value.get("error_code", 0) != 0:
            return None
        return value.get("result", value)
    return value


def _identity(value):
    return normalize_mac(value) or (
        value.strip() if isinstance(value, str) and value.strip() else None
    )


def _records(value, key, depth=0):
    if depth > 7:
        return
    if isinstance(value, dict):
        if key in value:
            yield value
        else:
            for item in value.values():
                yield from _records(item, key, depth + 1)
    elif isinstance(value, list):
        for item in value[:256]:
            yield from _records(item, key, depth + 1)


def _matched(rows, identities):
    by_mac = {}
    ambiguous = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        matches = {
            identities[key]
            for field in _ID_FIELDS
            if (key := _identity(row.get(field))) in identities
        }
        if len(matches) != 1:
            continue
        mac = matches.pop()
        if mac in by_mac:
            ambiguous.add(mac)
        by_mac[mac] = row
    return {mac: row for mac, row in by_mac.items() if mac not in ambiguous}


def _profile(row):
    if row.get("enable") is False:
        return {"mode": "always_off"}
    if row.get("enable") is not True:
        return None
    if row.get("enable_night_mode") is False:
        return {"mode": "always_on"}
    if row.get("enable_night_mode") is not True:
        return None
    begin, end = row.get("time_begin"), row.get("time_end")
    if not all(type(value) is int and 0 <= value < 1440 for value in (begin, end)):
        return None
    return {
        "mode": "scheduled_off",
        "off_from": f"{begin // 60:02d}:{begin % 60:02d}",
        "off_until": f"{end // 60:02d}:{end % 60:02d}",
    }


def led_profiles(inventory, settings, category, master_mac):
    """Resolve profiles by identity, not order or global defaults in individual mode."""
    inventory, settings, category = map(_payload, (inventory, settings, category))
    if not isinstance(inventory, dict) or not isinstance(settings, dict):
        return {}
    rows = inventory.get("device_list")
    individual = settings.get("led_individual_control")
    if not isinstance(rows, list) or type(individual) is not bool:
        return {}
    identities = {}
    ambiguous = set()
    for row in rows:
        if not isinstance(row, dict) or not (
            mac := normalize_mac(row.get("mac")) or normalize_mac(row.get("device_mac"))
        ):
            continue
        for field in _ID_FIELDS:
            if key := _identity(row.get(field)):
                if key in identities and identities[key] != mac:
                    ambiguous.add(key)
                identities[key] = mac
    for key in ambiguous:
        identities.pop(key, None)

    categories = _matched(_records(category, "led_category"), identities)
    result = {}
    if individual:
        profiles = settings.get("schedule")
        for mac, row in _matched(
            profiles if isinstance(profiles, list) else [], identities
        ).items():
            if (profile := _profile(row)) is not None:
                result[mac] = profile
    elif (profile := _profile(settings)) is not None:
        for mac in set(identities.values()):
            if mac == master_mac or categories.get(mac, {}).get("led_category") is True:
                result[mac] = dict(profile)
    for mac, row in categories.items():
        if (
            mac != master_mac
            and mac not in result
            and row.get("led_category") is False
            and master_mac in result
        ):
            result[mac] = {
                "mode": "follows_main",
                "main_mode": result[master_mac]["mode"],
                **{
                    key: result[master_mac][key]
                    for key in ("off_from", "off_until")
                    if key in result[master_mac]
                },
            }
    return result


def _schedule_rows(settings):
    if (
        not isinstance(settings, dict)
        or settings.get("led_individual_control") is not True
    ):
        raise LedProfileError("Enable individual LED control in the Deco app first.")
    rows = settings.get("schedule")
    if not isinstance(rows, list) or not rows:
        raise LedProfileError("The Deco did not supply individual LED profiles.")
    result = {}
    for row in rows:
        key = row.get("device_id") if isinstance(row, dict) else None
        if not isinstance(key, str) or not key or key in result:
            raise LedProfileError("The Deco supplied ambiguous LED profile IDs.")
        result[key] = row
    return result


def _device_id(inventory, mac, master_mac):
    rows = inventory.get("device_list") if isinstance(inventory, dict) else None
    if not isinstance(rows, list):
        raise LedProfileError("The Deco did not supply a device list.")
    matches = [
        row
        for row in rows
        if isinstance(row, dict)
        and (normalize_mac(row.get("mac")) or normalize_mac(row.get("device_mac")))
        == mac
    ]
    key = matches[0].get("device_id") if len(matches) == 1 else None
    if (
        not isinstance(key, str)
        or not key
        or sum(row.get("device_id") == key for row in rows if isinstance(row, dict))
        != 1
    ):
        raise LedProfileError("The selected Deco has no unique LED device ID.")
    if matches[0].get("role") != ("master" if mac == master_mac else "slave"):
        raise LedProfileError("The selected Deco's role could not be verified.")
    return key


def led_writable_nodes(inventory, settings, category, master_mac):
    """Provide a conservative UI hint; writes still validate a fresh snapshot."""
    inventory, settings, category = map(_payload, (inventory, settings, category))
    if master_mac is None or not isinstance(inventory, dict):
        return set()
    try:
        profiles = _schedule_rows(settings)
    except LedProfileError:
        return set()
    categories = list(_records(category, "led_category"))
    if any(
        not isinstance(row.get("device_id"), str) or row["device_id"] not in profiles
        for row in categories
        if row.get("led_category") is True
    ):
        return set()
    result = set()
    for row in (
        inventory["device_list"]
        if isinstance(inventory.get("device_list"), list)
        else ()
    ):
        if not isinstance(row, dict):
            continue
        mac = normalize_mac(row.get("mac")) or normalize_mac(row.get("device_mac"))
        if mac is None:
            continue
        try:
            key = _device_id(inventory, mac, master_mac)
        except LedProfileError:
            continue
        flags = [
            row["led_category"] for row in categories if row.get("device_id") == key
        ]
        if (
            len(flags) == 1
            and flags[0] is True
            and key in profiles
            and _profile(profiles[key])
        ):
            result.add(mac)
    return result


def _led_update(row, mode, begin, end):
    update = {
        "device_id": row["device_id"],
        "enable": mode != "always_off",
        "enable_night_mode": mode == "scheduled_off",
    }
    if mode == "scheduled_off":
        if not all(type(value) is int and 0 <= value < 1440 for value in (begin, end)):
            raise LedProfileError("Provide valid start and end times.")
        if begin == end:
            raise LedProfileError("Choose different start and end times.")
        update.update(time_begin=begin, time_end=end)
    elif mode not in WRITABLE_LED_MODES:
        raise LedProfileError("Select an LED mode.")
    return update


def write_led_profile(client, mac, mode, begin=None, end=None, master_mac=None):
    """Write one app-style profile and verify the whole LED snapshot."""
    inventory = _payload(client.get("device_list"))
    if mac is None:
        raise LedProfileError("The selected Deco has no valid MAC address.")
    key = _device_id(inventory, mac, master_mac)
    category = _payload(client.get("device_led_category"))
    matching = [
        row for row in _records(category, "led_category") if row.get("device_id") == key
    ]
    if len(matching) != 1 or matching[0].get("led_category") is not True:
        raise LedProfileError("The selected Deco has no independent LED control.")

    before = _payload(client.get("led_schedule"))
    rows = _schedule_rows(before)
    if key not in rows or _profile(rows[key]) is None:
        raise LedProfileError("The selected Deco has no valid existing LED profile.")
    update = _led_update(rows[key], mode, begin, end)
    if all(rows[key].get(name) == value for name, value in update.items()):
        return {
            "changed": False,
            "other_profiles_unchanged": True,
            **_profile(rows[key]),
        }

    # The app sends only edited rows when all supported nodes already have profiles.
    supported = [
        row.get("device_id")
        for row in _records(category, "led_category")
        if row.get("led_category") is True
    ]
    if not all(isinstance(item, str) and item in rows for item in supported):
        raise LedProfileError(
            "Not every independently controlled Deco has a readable profile."
        )
    reply = client.set(
        "led_set", {"led_individual_control": True, "schedule": [update]}, confirm=True
    )
    after = _payload(client.get("led_schedule"))
    try:
        new_rows = _schedule_rows(after)
    except LedProfileError:
        raise LedProfileError(
            "The LED change could not be verified. Check the Deco app."
        ) from None
    if {name: value for name, value in before.items() if name != "schedule"} != {
        name: value for name, value in after.items() if name != "schedule"
    } or {item: row for item, row in rows.items() if item != key} != {
        item: row for item, row in new_rows.items() if item != key
    }:
        raise LedProfileError(
            "Other LED settings changed. Stop testing and check the Deco app."
        )
    if (
        reply is False
        or (isinstance(reply, dict) and reply.get("error_code", 0) != 0)
        or key not in new_rows
        or any(new_rows[key].get(name) != value for name, value in update.items())
    ):
        raise LedProfileError(
            "The LED change could not be verified. Check the Deco app."
        )
    return {
        "changed": True,
        "other_profiles_unchanged": True,
        **_profile(new_rows[key]),
    }


class DecoLedCoordinator(DataUpdateCoordinator[dict]):
    """Keep optional LED reads separate from main polling."""

    def __init__(self, hass, entry, decos, wifi):
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Deco LED status",
            update_interval=timedelta(minutes=2),
        )
        self.decos = decos
        self.wifi = wifi

    async def async_set_mode(self, deco, mode, begin, end):
        master = self.decos.data.master_deco
        if master is None or not master.online or not deco.online:
            raise LedProfileError("Choose an online Deco with an online main Deco.")
        try:
            return await self.wifi.async_write_led(
                master.mac,
                write_led_profile,
                normalize_mac(deco.mac),
                mode,
                begin,
                end,
                normalize_mac(master.mac),
            )
        finally:
            await self.async_request_refresh()

    async def _async_update_data(self):
        master = self.decos.data.master_deco
        if self.decos.paused or master is None or not master.online:
            return self.data or {}
        try:
            raw = await self.wifi.async_read_led()
        except DecoSshKeyChanged:
            raise UpdateFailed(
                "The Deco SSH host key changed; review it in Home Assistant Repairs"
            ) from None
        except Exception as error:
            # No credentials, device IDs or raw replies in the log.
            raise UpdateFailed(
                f"Deco LED read failed ({type(error).__name__})"
            ) from None
        if raw is None:
            return self.data or {}
        result = led_profiles(*raw, normalize_mac(master.mac))
        if not result:
            raise UpdateFailed("Deco did not report recognizable LED profiles")
        writable = led_writable_nodes(*raw, normalize_mac(master.mac))
        for mac, profile in result.items():
            profile["can_control"] = mac in writable
        return result


class DecoLedModeSensor(CoordinatorEntity, SensorEntity):
    """Display the configured LED mode, not the physical light's live state."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_options = list(_MODES)
    _attr_translation_key = "led_mode"

    def __init__(self, coordinator, deco):
        super().__init__(coordinator)
        self._mac = normalize_mac(deco.mac)
        self._attr_unique_id = f"{deco.mac}_led_mode"
        decos = coordinator.decos
        self._attr_device_info = create_device_info(deco, decos.data.master_deco, decos)

    @property
    def _profile(self):
        return (self.coordinator.data or {}).get(self._mac, {})

    @property
    def native_value(self):
        return self._profile.get("mode")

    @property
    def available(self):
        return super().available and self.native_value is not None

    @property
    def extra_state_attributes(self):
        attributes = {
            key: value for key, value in self._profile.items() if key != "mode"
        }
        decos = self.coordinator.decos
        attributes["can_control"] = bool(
            attributes.get("can_control")
            and self.available
            and not decos.paused
            and any(
                normalize_mac(deco.mac) == self._mac and deco.online
                for deco in decos.data.decos.values()
            )
        )
        return attributes
