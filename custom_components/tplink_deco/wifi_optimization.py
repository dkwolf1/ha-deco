"""Opt-in, on-demand Wi-Fi optimization on the main Deco."""

import asyncio
from dataclasses import dataclass
from dataclasses import field
import hashlib
from secrets import token_hex
import socket
from time import monotonic
from time import sleep
from urllib.parse import urlsplit

from homeassistant.components.button import ButtonEntity
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.exceptions import Unauthorized
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later
from homeassistant.requirements import async_process_requirements

from .client_block import write_client_blocked
from .const import CONF_ALLOW_WIFI_AUTOMATIONS
from .const import CONF_WIFI_OPTIMIZATION_FINGERPRINT
from .const import DOMAIN
from .device import create_device_info
from .exceptions import UnexpectedApiException
from .wireless_toggle import writable_wireless_flags

TMP_REQUIREMENT = (
    "pydeco-tmp @ https://github.com/mthsg/pydeco-tmp/archive/"
    "ee0fc9bb3184c8087f2341db88bb1e267a76e747.zip"
)
OPTIMIZE_OPCODE = 0x4266
TMP_SSH_PORT = 20001
AUTOMATION_SCAN_INTERVAL = 300
AUTOMATION_SCAN_VALIDITY = 300
_WIFI_RUNTIME_KEY = f"{DOMAIN}_wifi_runtime"
TMP_GUEST_BANDS = ("band2_4", "band5_1")
VERDICTS = ("optimal", "optimizable")
ADVICE_STATES = (*VERDICTS, "scanning", "confirm_optimization", "optimizing")
SSH_REPAIR_KEY = "ssh_host_key_changed"


def ssh_repair_id(entry_id: str) -> str:
    return f"{SSH_REPAIR_KEY}_{entry_id}"


class DecoSshKeyChanged(HomeAssistantError):
    """The main Deco presented an unexpected SSH host key."""

    def __init__(self):
        super().__init__(translation_domain=DOMAIN, translation_key=SSH_REPAIR_KEY)


def read_ssh_fingerprint(host: str) -> str:
    """Read the server key without sending authentication credentials."""
    from paramiko import SSHException
    from paramiko import Transport

    try:
        with socket.create_connection((host, TMP_SSH_PORT), timeout=5) as sock:
            with Transport(sock) as transport:
                transport.start_client(timeout=5)
                key = transport.get_remote_server_key()
                return hashlib.sha256(key.asbytes()).hexdigest()
    except SSHException as err:
        raise OSError("Unable to read the Deco SSH host key") from err


def _wifi_error(key):
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


def _read_quality(client):
    result = client.get("network_quality", {"scan_type": ["network_quality"]})
    quality = result.get("network_quality") if isinstance(result, dict) else None
    if not isinstance(quality, dict):
        return None, None
    details = quality.get("detail")
    verdict = None
    if isinstance(details, list):
        for detail in details:
            if isinstance(detail, dict) and detail.get("type") == "channel_quality":
                verdict = detail.get("state")
                break
    state = quality.get("state")
    return (
        state if state in ("idle", "scanning", "waiting", "optimizing") else None,
        verdict if verdict in (*VERDICTS, "checking") else None,
    )


def _acknowledged(reply):
    return reply is True or (
        isinstance(reply, dict)
        and type(reply.get("error_code")) is int
        and reply["error_code"] == 0
    )


def _run_guest_operation(client, enabled: bool) -> None:
    """Change only the tested guest flags and verify them via TMP."""

    def read_flags():
        config = client.get("wifi_bands_info")
        if isinstance(config, dict):
            config = config.get("result", config)
        flags = writable_wireless_flags(config, "guest")
        if set(flags) != set(TMP_GUEST_BANDS):
            return {}
        for band in TMP_GUEST_BANDS:
            host = config[band].get("host")
            if not isinstance(host, dict) or host.get("enable") is not True:
                return {}
        return flags

    try:
        client.connect()
        before = read_flags()
        if not before or len(set(before.values())) != 1:
            raise _wifi_error("optional_wifi_unavailable")
        if all(value is enabled for value in before.values()):
            return
        client.set(
            "guest_network_set",
            {band: {"guest": {"enable": enabled}} for band in TMP_GUEST_BANDS},
            confirm=True,
        )
        if read_flags() != dict.fromkeys(TMP_GUEST_BANDS, enabled):
            raise _wifi_error("optional_wifi_unverified")
    finally:
        client.close()


def _run_iot_operation(client, enabled: bool) -> None:
    """Change only 2.4 GHz, the tested IoT configuration."""

    def read_state():
        config = client.get("wifi_bands_info")
        if isinstance(config, dict):
            config = config.get("result", config)
        if not isinstance(config, dict):
            return None
        if {key for key in config if key.startswith("band")} != set(TMP_GUEST_BANDS):
            return None
        untouched = {}
        for band in TMP_GUEST_BANDS:
            radio = config[band]
            if not isinstance(radio, dict) or any(
                not isinstance(radio.get(key), dict) for key in ("host", "guest", "iot")
            ):
                return None
            host, guest, iot = (radio[key] for key in ("host", "guest", "iot"))
            if host.get("enable") is not True or type(guest.get("enable")) is not bool:
                return None
            if band == "band5_1" and iot.get("enable") is not False:
                return None
            untouched[band] = (
                guest["enable"],
                {
                    key: iot[key]
                    for key in ("ssid", "password", "encryption_mode", "encryption")
                    if key in iot
                },
            )
        flag = config["band2_4"]["iot"].get("enable")
        return (flag, untouched) if type(flag) is bool else None

    try:
        client.connect()
        before = read_state()
        if before is None:
            raise _wifi_error("iot_wifi_band_unsupported")
        state, untouched = before
        if state is enabled:
            return
        # The TMP library names the shared wireless write after its guest capture.
        client.set(
            "guest_network_set",
            {"band2_4": {"iot": {"enable": enabled}}},
            confirm=True,
        )
        if read_state() != (enabled, untouched):
            raise _wifi_error("optional_wifi_unverified")
    finally:
        client.close()


def _run_wifi_operation(client, optimize, *, confirm_scan=False):
    """Use one TMP session and never retry a write."""
    try:
        client.connect()
        state, before = _read_quality(client)
        if state != "idle" or (optimize and before != "optimizable"):
            return {
                "advice": before if state == "idle" else None,
                "outcome": "not_started",
            }
        if optimize:
            reply = client.raw(OPTIMIZE_OPCODE)
        else:
            reply = client.set(
                "avira_scan_start", {"scan_type": ["network_quality"]}, confirm=True
            )
        accepted = _acknowledged(reply)
        if reply is False:
            return {"advice": before, "outcome": "rejected", "acknowledged": False}

        deadline = monotonic() + 60
        observed = False
        scanning_observed = False
        advice = None
        for attempt in range(30):
            if attempt:
                sleep(min(2, max(0, deadline - monotonic())))
            if monotonic() >= deadline:
                break
            state, verdict = _read_quality(client)
            if not optimize and state == "optimizing":
                return {
                    "advice": None,
                    "outcome": "unconfirmed",
                    "acknowledged": accepted,
                }
            if state in ("scanning", "waiting", "optimizing"):
                observed = True
                scanning_observed |= state == "scanning"
                advice = None
            elif state == "idle" and verdict in VERDICTS:
                advice = verdict
                if optimize and advice == "optimal":
                    return {
                        "advice": advice,
                        "outcome": "advice_cleared",
                        "acknowledged": accepted,
                    }
                scan_ready = (
                    scanning_observed
                    if confirm_scan
                    else observed or (accepted and advice != before)
                )
                if not optimize and scan_ready:
                    return {
                        "advice": advice,
                        "outcome": "scan_observed" if observed else "advice_changed",
                        "acknowledged": accepted,
                        "scanning_observed": scanning_observed,
                    }

        if not optimize and accepted and advice in VERDICTS:
            return {
                "advice": advice,
                "outcome": "scan_not_observed",
                "acknowledged": True,
            }
        return {"advice": None, "outcome": "unconfirmed", "acknowledged": accepted}
    finally:
        client.close()


@dataclass
class _WifiRuntime:
    """Keep write serialization and scan timing across config entry reloads."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    job: asyncio.Future | None = None
    next_automation_scan: float = 0.0
    ssh_issue_active: bool = False


@callback
def async_remove_wifi_runtime(hass, entry_id):
    """Forget runtime state only when the config entry is removed."""
    hass.data.get(_WIFI_RUNTIME_KEY, {}).pop(entry_id, None)
    ir.async_delete_issue(hass, DOMAIN, ssh_repair_id(entry_id))


class DecoWifiOptimization:
    """Keep preview state separate from regular Deco polling."""

    def __init__(
        self, hass, entry, decos, wireless, host, email, password, fingerprint
    ):
        self.hass = hass
        self.decos = decos
        self.wireless = wireless
        self._host = urlsplit(host).hostname
        self._email = email
        self._password = password
        self._fingerprint = fingerprint.lower()
        self._signal = f"{DOMAIN}_wifi_optimization_{entry.entry_id}"
        self._entry = entry
        runtimes = hass.data.setdefault(_WIFI_RUNTIME_KEY, {})
        self._runtime = runtimes.setdefault(entry.entry_id, _WifiRuntime())
        self._optimization_ticket = None
        self._closed = False
        self._cancel_confirmation = None
        self._confirming_user = None
        self._library_ready = False
        self.advice = None
        self.activity = None
        self.result = {}
        entry.async_on_unload(self._close)

    @property
    def available(self):
        return not self._closed and self.decos.data.master_deco is not None

    @property
    def busy(self):
        return self._runtime.lock.locked() or (
            self._runtime.job is not None and not self._runtime.job.done()
        )

    @property
    def state(self):
        if self.activity:
            return self.activity
        if self._cancel_confirmation is not None:
            return "confirm_optimization"
        return self.advice

    @callback
    def async_listen(self, listener):
        return async_dispatcher_connect(self.hass, self._signal, listener)

    @callback
    def _publish(self):
        async_dispatcher_send(self.hass, self._signal)

    @callback
    def _clear_confirmation(self):
        if self._cancel_confirmation is not None:
            self._cancel_confirmation()
            self._cancel_confirmation = None
        self._confirming_user = None

    @callback
    def _expire_confirmation(self, _now):
        self._clear_confirmation()
        self._publish()

    @callback
    def _close(self):
        self._closed = True
        self._optimization_ticket = None
        self._clear_confirmation()

    def _new_client(self, fingerprint=None):
        from pydeco import DecoClient

        return DecoClient(
            self._host,
            self._email,
            self._password,
            host_key_sha256=self._fingerprint if fingerprint is None else fingerprint,
            timeout=30,
        )

    def _execute(self, optimize):
        return _run_wifi_operation(self._new_client(), optimize)

    def _execute_automation_scan(self):
        return _run_wifi_operation(self._new_client(), False, confirm_scan=True)

    def _execute_guest(self, enabled):
        _run_guest_operation(self._new_client(), enabled)

    def _execute_iot(self, enabled):
        _run_iot_operation(self._new_client(), enabled)

    def _execute_led_read(self):
        with self._new_client() as client:
            return tuple(
                client.get(name)
                for name in ("device_list", "led_schedule", "device_led_category")
            )

    def _execute_led_write(self, operation, *args):
        with self._new_client() as client:
            return operation(client, *args)

    async def async_write_led(self, master_mac, operation, *args):
        """Serialize a single LED write with the other pinned TMP operations."""
        if self.busy or self._cancel_confirmation is not None:
            raise _wifi_error("wifi_optimization_busy")
        async with self._runtime.lock:
            master = self.decos.data.master_deco
            if (
                self._closed
                or self.decos.paused
                or master is None
                or master.mac != master_mac
                or not master.online
            ):
                raise _wifi_error("optional_wifi_unavailable")
            await self._ensure_library()
            return await self._async_execute(self._execute_led_write, operation, *args)

    async def async_set_client_blocked(self, mac, blocked):
        """Block or unblock one client in the serialized, pinned TMP session."""
        master = self.decos.data.master_deco
        if master is None:
            raise _wifi_error("optional_wifi_unavailable")
        try:
            return await self.async_write_led(
                master.mac, write_client_blocked, mac, blocked
            )
        except (HomeAssistantError, UnexpectedApiException):
            raise
        except Exception:
            # Never expose the account, session or router reply.
            raise UnexpectedApiException("The TMP client block failed") from None

    async def async_read_led(self):
        """Read LED data without overlapping an optimization or another TMP job."""
        if self.busy or self._cancel_confirmation is not None:
            return None
        async with self._runtime.lock:
            if self._closed or self.decos.paused:
                return None
            await self._ensure_library()
            return await self._async_execute(self._execute_led_read)

    async def _ensure_library(self):
        if not self._library_ready:
            await async_process_requirements(self.hass, DOMAIN, [TMP_REQUIREMENT])
            self._library_ready = True

    async def _async_execute(self, operation, *args):
        try:
            result = await self._async_executor_job(operation, *args)
        except (ConnectionError, TimeoutError):
            raise
        except Exception:
            if not self._closed and await self._async_check_ssh_key():
                raise DecoSshKeyChanged() from None
            raise
        if not self._closed:
            self.async_clear_pin_repair()
        return result

    async def _async_executor_job(self, operation, *args):
        # HA may cancel the caller, but it cannot cancel a running TMP write.
        job = self._runtime.job = asyncio.ensure_future(
            self.hass.async_add_executor_job(operation, *args)
        )
        job.add_done_callback(self._finish_executor_job)
        return await asyncio.shield(job)

    @property
    def repair_endpoint(self):
        """Return the host and pin this controller was configured with."""
        return self._host, self._fingerprint

    async def _async_check_ssh_key(self):
        try:
            observed = await self.hass.async_add_executor_job(
                read_ssh_fingerprint, self._host
            )
        except OSError:
            return False
        if self._closed or observed == self._fingerprint:
            return False
        self._runtime.ssh_issue_active = True
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ssh_repair_id(self._entry.entry_id),
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=SSH_REPAIR_KEY,
            data={"entry_id": self._entry.entry_id},
            translation_placeholders={"host": self._host},
        )
        return True

    @callback
    def async_clear_pin_repair(self):
        """Clear the issue after a successful operation using the saved key."""
        if self._runtime.ssh_issue_active:
            self._runtime.ssh_issue_active = False
            ir.async_delete_issue(
                self.hass, DOMAIN, ssh_repair_id(self._entry.entry_id)
            )

    async def async_read_repair_key(self):
        """Read a repair candidate without sending credentials."""
        async with self._runtime.lock:
            if self._closed:
                raise OSError("The Deco entry was reloaded")
            await self._ensure_library()
            return await self.hass.async_add_executor_job(
                read_ssh_fingerprint, self._host
            )

    def _execute_repair_check(self, fingerprint):
        with self._new_client(fingerprint) as client:
            client.get("device_list")

    async def async_verify_repair_key(self, fingerprint):
        """Authenticate with the confirmed candidate pinned, then do a read only."""
        async with self._runtime.lock:
            if self._closed or (
                self._runtime.job is not None and not self._runtime.job.done()
            ):
                raise OSError("The Deco entry was reloaded or is busy")
            await self._ensure_library()
            await self._async_executor_job(self._execute_repair_check, fingerprint)

    @callback
    def async_save_repair_key(self, entry_data, fingerprint):
        """Store only a verified key if the entry has not changed meanwhile."""
        if self._closed or self._entry.data != entry_data:
            return False
        self.hass.config_entries.async_update_entry(
            self._entry,
            data={**entry_data, CONF_WIFI_OPTIMIZATION_FINGERPRINT: fingerprint},
        )
        self._runtime.ssh_issue_active = False
        return True

    def _finish_executor_job(self, job):
        if not job.cancelled():
            job.exception()
        if self._runtime.job is job:
            self._runtime.job = None
        # A replacement controller may already be listening on the same signal.
        self._publish()

    async def async_set_network_enabled(
        self, network: str, master_mac: str, enabled: bool
    ) -> None:
        """Use the same pinned account and serialized TMP session as scanning."""
        operation = {"guest": self._execute_guest, "iot": self._execute_iot}[network]
        if self.busy:
            raise _wifi_error("wifi_optimization_busy")
        async with self._runtime.lock:
            await self._ensure_library()
            master = self.decos.data.master_deco
            if (
                self._closed
                or self.decos.paused
                or master is None
                or master.mac != master_mac
            ):
                raise _wifi_error("optional_wifi_unavailable")
            self._optimization_ticket = None
            await self._async_execute(operation, enabled)

    def _automation_master(self):
        if self._entry.data.get(CONF_ALLOW_WIFI_AUTOMATIONS) is not True:
            raise _wifi_error("wifi_automation_disabled")
        master = self.decos.data.master_deco
        if (
            self._closed
            or self.decos.paused
            or not self.decos.last_update_success
            or master is None
            or master.online is not True
        ):
            raise _wifi_error("optional_wifi_unavailable")
        return master.mac

    async def async_run_automation(self, *, optimize, scan_id=None):
        """Run an explicitly enabled, entry-scoped workflow without a UI user."""
        master_mac = self._automation_master()
        if self.busy or self._cancel_confirmation is not None:
            raise _wifi_error("wifi_optimization_busy")
        now = monotonic()
        if optimize:
            ticket = self._optimization_ticket
            if (
                ticket is None
                or ticket[0] != scan_id
                or ticket[1] != master_mac
                or now >= ticket[2]
            ):
                raise _wifi_error("wifi_automation_scan_required")
        else:
            if now < self._runtime.next_automation_scan:
                raise _wifi_error("wifi_automation_scan_throttled")
            self._runtime.next_automation_scan = now + AUTOMATION_SCAN_INTERVAL

        result = await self._async_run(optimize, automation_master=master_mac)
        if not optimize and self._automation_master() != master_mac:
            raise _wifi_error("optional_wifi_unavailable")
        response = {
            key: result[key]
            for key in ("outcome", "advice", "acknowledged")
            if key in result
        }
        if not optimize:
            ready = (
                result["outcome"] == "scan_observed"
                and result.get("scanning_observed") is True
                and result.get("acknowledged") is True
                and result.get("advice") == "optimizable"
            )
            response["can_optimize"] = ready
            if ready:
                response["scan_id"] = token_hex(16)
                self._optimization_ticket = (
                    response["scan_id"],
                    master_mac,
                    monotonic() + AUTOMATION_SCAN_VALIDITY,
                )
        return response

    async def async_press(self, optimize, user_id):
        if self.busy or not self.available:
            raise _wifi_error("wifi_optimization_busy")
        if optimize:
            if self.advice != "optimizable":
                raise _wifi_error("wifi_optimization_not_recommended")
            if self._confirming_user != user_id or self._cancel_confirmation is None:
                self._clear_confirmation()
                self._confirming_user = user_id
                self._cancel_confirmation = async_call_later(
                    self.hass, 30, self._expire_confirmation
                )
                self._publish()
                return

        self._clear_confirmation()
        await self._async_run(optimize)

    async def _async_run(self, optimize, *, automation_master=None):
        self._optimization_ticket = None
        try:
            async with self._runtime.lock:
                self.activity = "optimizing" if optimize else "scanning"
                self._publish()
                await self._ensure_library()
                if self._closed:
                    raise _wifi_error("optional_wifi_unavailable")
                if (
                    automation_master is not None
                    and self._automation_master() != automation_master
                ):
                    raise _wifi_error("optional_wifi_unavailable")
                if automation_master is not None and not optimize:
                    self.result = await self._async_execute(
                        self._execute_automation_scan
                    )
                else:
                    self.result = await self._async_execute(self._execute, optimize)
                self.advice = self.result["advice"]
                if self.result["outcome"] in ("unconfirmed", "rejected"):
                    raise _wifi_error("wifi_optimization_unconfirmed")
                if self.result["outcome"] == "not_started":
                    raise _wifi_error(
                        "wifi_optimization_not_recommended"
                        if optimize
                        else "wifi_optimization_busy"
                    )
                if optimize:
                    self.wireless.reset_retry()
                    await self.wireless.async_refresh()
                return self.result
        except HomeAssistantError:
            raise
        except Exception:
            self.advice = None
            self.result = {"outcome": "request_failed"}
            raise _wifi_error("wifi_optimization_unconfirmed") from None
        finally:
            self.activity = None
            self._publish()


class _DecoWifiEntity:
    _attr_has_entity_name = True

    def __init__(self, controls, entry_id, key):
        self.controls = controls
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry_id}_{key}"

    @property
    def device_info(self):
        master = self.controls.decos.data.master_deco
        if master is None:
            return None
        return create_device_info(master, master, self.controls.decos)

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.controls.async_listen(self.async_write_ha_state))
        self.async_on_remove(
            self.controls.decos.async_add_listener(self.async_write_ha_state)
        )


class DecoWifiAdviceSensor(_DecoWifiEntity, SensorEntity):
    """Expose the last reported advice and distinguish it from a scan result."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(ADVICE_STATES)
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:wifi-check"

    def __init__(self, controls, entry_id):
        super().__init__(controls, entry_id, "wifi_optimization_advice")

    @property
    def available(self):
        return self.controls.available

    @property
    def native_value(self):
        return self.controls.state

    @property
    def extra_state_attributes(self):
        return {
            key: self.controls.result[key]
            for key in ("outcome", "acknowledged")
            if key in self.controls.result
        }


class DecoWifiOptimizationButton(_DecoWifiEntity, ButtonEntity):
    """Start an on-demand scan or confirm and apply the Deco's advice."""

    def __init__(self, controls, entry_id, *, optimize):
        key = "wifi_optimize" if optimize else "wifi_scan"
        super().__init__(controls, entry_id, key)
        self._optimize = optimize
        self._attr_entity_category = EntityCategory.CONFIG if optimize else None
        self._attr_icon = "mdi:wifi-cog" if optimize else "mdi:wifi-sync"

    @property
    def available(self):
        return (
            self.controls.available
            and not self.controls.busy
            and (not self._optimize or self.controls.advice == "optimizable")
        )

    async def async_press(self):
        context = self._context
        user_id = context.user_id if context is not None else None
        user = await self.hass.auth.async_get_user(user_id) if user_id else None
        if user is None or not user.is_admin:
            raise Unauthorized()
        await self.controls.async_press(self._optimize, user_id)
