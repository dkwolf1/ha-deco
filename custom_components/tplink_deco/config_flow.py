"""Adds config flow for TP-Link Deco."""

import asyncio
import logging
import re
from typing import Any
from urllib.parse import urlsplit

from homeassistant import config_entries
from homeassistant.components.device_tracker.const import CONF_CONSIDER_HOME
from homeassistant.components.device_tracker.const import CONF_SCAN_INTERVAL
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.const import CONF_PASSWORD
from homeassistant.const import CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import selector
from homeassistant.helpers.translation import async_get_translations
from homeassistant.requirements import RequirementsNotFound
from homeassistant.requirements import async_process_requirements
import voluptuous as vol

from .__init__ import async_create_and_refresh_coordinators
from .const import CONF_ALLOW_WIFI_AUTOMATIONS
from .const import CONF_CLIENT_POSTFIX
from .const import CONF_CLIENT_PREFIX
from .const import CONF_DECO_POSTFIX
from .const import CONF_DECO_PREFIX
from .const import CONF_DEVICE_LIST_INTERVAL
from .const import CONF_ENABLE_NEW_CLIENT_TRACKERS
from .const import CONF_EXPERIMENTAL_CLIENT_BLOCK_CONTROLS
from .const import CONF_EXPERIMENTAL_CLIENT_RENAME_CONTROLS
from .const import CONF_EXPERIMENTAL_DHCP_RESERVATIONS
from .const import CONF_EXPERIMENTAL_LED_STATUS
from .const import CONF_EXPERIMENTAL_WIFI_OPTIMIZATION
from .const import CONF_EXPOSE_WIFI_SSIDS
from .const import CONF_LINK_CLIENT_DEVICES
from .const import CONF_MANUAL_UPLINKS
from .const import CONF_SATELLITE_PERFORMANCE
from .const import CONF_SYSLOG_ENABLED
from .const import CONF_SYSLOG_HOST
from .const import CONF_SYSLOG_INTERVAL
from .const import CONF_SYSLOG_LOG_LEVEL
from .const import CONF_SYSLOG_PORT
from .const import CONF_SYSLOG_PROTOCOL
from .const import CONF_SYSLOG_RESTAMP_OLD
from .const import CONF_TIMEOUT_ERROR_RETRIES
from .const import CONF_TIMEOUT_SECONDS
from .const import CONF_TLS_FINGERPRINT
from .const import CONF_VERIFY_SSL
from .const import CONF_WIFI_OPTIMIZATION_EMAIL
from .const import CONF_WIFI_OPTIMIZATION_FINGERPRINT
from .const import COORDINATOR_CLIENTS_KEY
from .const import COORDINATOR_DECOS_KEY
from .const import COORDINATOR_MOBILE_KEY
from .const import COORDINATOR_WIRELESS_KEY
from .const import DEFAULT_CONSIDER_HOME
from .const import DEFAULT_DECO_POSTFIX
from .const import DEFAULT_ENABLE_NEW_CLIENT_TRACKERS
from .const import DEFAULT_EXPOSE_WIFI_SSIDS
from .const import DEFAULT_LINK_CLIENT_DEVICES
from .const import DEFAULT_SCAN_INTERVAL
from .const import DEFAULT_SYSLOG_ENABLED
from .const import DEFAULT_SYSLOG_INTERVAL
from .const import DEFAULT_SYSLOG_LOG_LEVEL
from .const import DEFAULT_SYSLOG_PORT
from .const import DEFAULT_SYSLOG_PROTOCOL
from .const import DEFAULT_TIMEOUT_ERROR_RETRIES
from .const import DEFAULT_TIMEOUT_SECONDS
from .const import DOMAIN
from .const import MIN_SYSLOG_INTERVAL
from .const import SYSLOG_PROTOCOL_TCP
from .const import SYSLOG_PROTOCOL_UDP
from .coordinator import TpLinkDecoData
from .coordinator import has_wired_backhaul
from .exceptions import TimeoutException
from .satellite_performance import satellite_host
from .system_log import SystemLogLevel
from .tls import DecoTlsPinError
from .tls import is_https_origin
from .tls import normalize_tls_fingerprint
from .tls import read_https_fingerprint
from .wifi_optimization import TMP_REQUIREMENT
from .wifi_optimization import read_ssh_fingerprint

_LOGGER: logging.Logger = logging.getLogger(__name__)
SCAN_INTERVAL_OPTIONS = [10, 30, 60, 120]
SCAN_INTERVAL_SELECTOR_OPTIONS = [str(value) for value in SCAN_INTERVAL_OPTIONS]
RENEW_WIFI_FINGERPRINT = "renew_wifi_fingerprint"
CONFIRM_TLS_FINGERPRINT = "confirm_tls_fingerprint"
REMOVE_TLS_FINGERPRINT = "remove_tls_fingerprint"
FETCH_TLS_FINGERPRINT = "fetch_tls_fingerprint"
TRUST_TLS_FINGERPRINT = "trust_tls_fingerprint"
SHOW_ADVANCED_POLLING = "show_advanced_polling"
TLS_MODE = "tls_mode"
TLS_MODES = ["standard", "retrieve", "manual", "unverified"]
CONFIRM_UNVERIFIED_HTTPS = "confirm_unverified_https"
ADDRESS_FIELDS = (CONF_HOST, CONF_USERNAME, CONF_PASSWORD)
CONNECTION_SETTINGS = (
    CONF_HOST,
    CONF_USERNAME,
    CONF_PASSWORD,
    CONF_VERIFY_SSL,
    CONF_TLS_FINGERPRINT,
)
CONNECTION_FIELDS = (
    CONF_HOST,
    CONF_USERNAME,
    CONF_PASSWORD,
    CONF_VERIFY_SSL,
    CONF_TLS_FINGERPRINT,
    FETCH_TLS_FINGERPRINT,
    CONFIRM_TLS_FINGERPRINT,
    REMOVE_TLS_FINGERPRINT,
)
POLLING_DETAILS = (
    CONF_DEVICE_LIST_INTERVAL,
    CONF_CONSIDER_HOME,
    CONF_TIMEOUT_ERROR_RETRIES,
    CONF_TIMEOUT_SECONDS,
)
CLIENT_NAMES = (
    CONF_CLIENT_PREFIX,
    CONF_CLIENT_POSTFIX,
    CONF_DECO_PREFIX,
    CONF_DECO_POSTFIX,
)
CLIENT_FIELDS = (
    CONF_ENABLE_NEW_CLIENT_TRACKERS,
    CONF_LINK_CLIENT_DEVICES,
    CONF_EXPERIMENTAL_CLIENT_BLOCK_CONTROLS,
    CONF_EXPERIMENTAL_CLIENT_RENAME_CONTROLS,
    CONF_EXPERIMENTAL_DHCP_RESERVATIONS,
)
WIFI_FIELDS = (
    CONF_EXPOSE_WIFI_SSIDS,
    CONF_EXPERIMENTAL_WIFI_OPTIMIZATION,
)
LED_FIELDS = (CONF_EXPERIMENTAL_LED_STATUS,)
WIFI_DETAILS = (
    CONF_WIFI_OPTIMIZATION_EMAIL,
    CONF_ALLOW_WIFI_AUTOMATIONS,
    RENEW_WIFI_FINGERPRINT,
)
SYSLOG_DETAILS = (
    CONF_SYSLOG_HOST,
    CONF_SYSLOG_PORT,
    CONF_SYSLOG_PROTOCOL,
    CONF_SYSLOG_LOG_LEVEL,
    CONF_SYSLOG_INTERVAL,
    CONF_SYSLOG_RESTAMP_OLD,
)
WIKI_ROOT = "https://github.com/dkwolf1/ha-deco/wiki/"
CONNECTION_WIKI = "Configuration#connection-settings"
POLLING_WIKI = "Configuration#polling-settings"
WIKI_HELP_PAGES = {
    "user": CONNECTION_WIKI,
    "connection": CONNECTION_WIKI,
    "connection_http": CONNECTION_WIKI,
    "connection_https": CONNECTION_WIKI,
    "connection_manual": CONNECTION_WIKI,
    "setup_polling": POLLING_WIKI,
    "setup_polling_advanced": POLLING_WIKI,
    "reauth_confirm": "Configuration#username-and-password",
    "polling": POLLING_WIKI,
    "updates_and_logs": POLLING_WIKI,
    "client_settings": "Configuration#device-and-entity-settings",
    "clients": "Configuration#device-and-entity-settings",
    "naming": "Configuration#name-prefixes-and-postfixes",
    "wifi": "Configuration#experimental-wi-fi-optimization",
    "wifi_details": "Configuration#wifi-scan-and-optimization-automations",
    "led": "Configuration#deco-leds",
    "led_setup_required": "Configuration#deco-leds",
    "mesh": "Configuration#mesh-topology",
    "logs": "Syslog",
    "log_details": "Syslog#configure-the-entry",
}
CONNECTION_LABELS = {
    "http": "HTTP (legacy)",
    "https_pinned": "HTTPS with a fingerprint",
    "https_standard": "HTTPS with standard verification",
    "https_unverified": "HTTPS without certificate verification",
    "pin_kept": "The stored fingerprint stays the same.",
    "pin_added": "A new fingerprint will be saved.",
    "pin_replaced": "The stored fingerprint will be replaced.",
    "pin_removed": "The stored fingerprint will be removed.",
    "no_pin": "No fingerprint is stored with this choice.",
    "edit_https": "HTTPS (current) - edit",
    "edit_http": "HTTP (current) - edit",
    "switch_https": "Switch to HTTPS",
    "switch_http": "Switch to legacy HTTP",
}


def _wiki_placeholders(step_id: str) -> dict[str, str]:
    page = WIKI_HELP_PAGES.get(step_id)
    return {"wiki_url": f"{WIKI_ROOT}{page}"} if page else {}


def _connection_method(data):
    if not data.get(CONF_HOST, "").startswith("https://"):
        return "http"
    if data.get(CONF_TLS_FINGERPRINT):
        return "https_pinned"
    return "https_standard" if data.get(CONF_VERIFY_SSL, True) else "https_unverified"


def _pin_change(before, after):
    if before and after:
        return "pin_kept" if before == after else "pin_replaced"
    if before:
        return "pin_removed"
    return "pin_added" if after else "no_pin"


def _get_scan_interval(data: dict[str, Any]) -> str:
    scan_interval = data.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    try:
        scan_interval = int(scan_interval)
    except (TypeError, ValueError):
        scan_interval = DEFAULT_SCAN_INTERVAL

    if scan_interval not in SCAN_INTERVAL_OPTIONS:
        scan_interval = DEFAULT_SCAN_INTERVAL

    return str(scan_interval)


def _normalize_intervals(data: dict[str, Any]) -> None:
    if CONF_SCAN_INTERVAL in data:
        data[CONF_SCAN_INTERVAL] = int(data[CONF_SCAN_INTERVAL])
    if CONF_DEVICE_LIST_INTERVAL in data:
        data[CONF_DEVICE_LIST_INTERVAL] = int(data[CONF_DEVICE_LIST_INTERVAL])


def _validate_intervals(data: dict[str, Any]) -> dict[str, str]:
    """Keep the disjoint interval constraint out of the serialized schema."""
    interval = data.get(CONF_DEVICE_LIST_INTERVAL)
    if interval is not None and interval != 0 and interval < 10:
        return {CONF_DEVICE_LIST_INTERVAL: "invalid_device_list_interval"}
    return {}


def _get_auth_schema(data: dict[str, Any]):
    if data is None:
        data = {}
    return {
        vol.Required(CONF_USERNAME, default=data.get(CONF_USERNAME, "admin")): str,
        vol.Required(CONF_PASSWORD, default=data.get(CONF_PASSWORD, "")): str,
    }


def _validate_tls_settings(data, original=None):
    """Keep transient confirmation fields out of config entries."""
    confirmed = data.pop(CONFIRM_TLS_FINGERPRINT, False)
    remove = data.pop(REMOVE_TLS_FINGERPRINT, False)
    previous = (original or {}).get(CONF_TLS_FINGERPRINT)
    raw = (data.get(CONF_TLS_FINGERPRINT) or "").strip()
    if remove:
        fingerprint = None
    elif raw:
        try:
            fingerprint = normalize_tls_fingerprint(raw)
        except ValueError:
            return {CONF_TLS_FINGERPRINT: "invalid_tls_fingerprint"}
    else:
        fingerprint = previous
    if fingerprint is not None:
        if not is_https_origin(data.get(CONF_HOST)):
            return {CONF_TLS_FINGERPRINT: "tls_fingerprint_requires_https"}
        if data.get(CONF_VERIFY_SSL, True):
            return {CONF_TLS_FINGERPRINT: "tls_fingerprint_requires_pin_mode"}
    if previous != fingerprint and not confirmed:
        return {CONFIRM_TLS_FINGERPRINT: "tls_fingerprint_not_confirmed"}
    if fingerprint is None:
        data.pop(CONF_TLS_FINGERPRINT, None)
    else:
        data[CONF_TLS_FINGERPRINT] = fingerprint
    return {}


def _get_schema(data: dict[str, Any], *, wifi_options: bool = False):
    if data is None:
        data = {}
    auth = _get_auth_schema(data)
    schema = {}
    scan_interval = _get_scan_interval(data)
    device_list_interval = data.get(CONF_DEVICE_LIST_INTERVAL, scan_interval)
    try:
        device_list_interval = int(device_list_interval)
    except (TypeError, ValueError):
        device_list_interval = int(scan_interval)
    if device_list_interval < 0:
        device_list_interval = int(scan_interval)

    schema.update(
        {
            vol.Required(
                CONF_HOST, default=data.get(CONF_HOST, "http://192.168.0.1")
            ): str,
            **auth,
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=scan_interval,
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=SCAN_INTERVAL_SELECTOR_OPTIONS,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_DEVICE_LIST_INTERVAL,
                default=device_list_interval,
            ): vol.All(vol.Coerce(int), vol.Range(min=0)),
            vol.Required(
                CONF_CONSIDER_HOME,
                default=data.get(CONF_CONSIDER_HOME, DEFAULT_CONSIDER_HOME),
            ): vol.All(vol.Coerce(int), vol.Range(min=0)),
            vol.Required(
                CONF_TIMEOUT_ERROR_RETRIES,
                default=data.get(
                    CONF_TIMEOUT_ERROR_RETRIES, DEFAULT_TIMEOUT_ERROR_RETRIES
                ),
            ): vol.All(vol.Coerce(int), vol.Range(min=0)),
            vol.Required(
                CONF_TIMEOUT_SECONDS,
                default=data.get(CONF_TIMEOUT_SECONDS, DEFAULT_TIMEOUT_SECONDS),
            ): vol.All(vol.Coerce(int), vol.Range(min=5)),
            vol.Required(
                CONF_VERIFY_SSL,
                default=data.get(CONF_VERIFY_SSL, True),
            ): bool,
            vol.Optional(
                CONF_TLS_FINGERPRINT,
                description={"suggested_value": data.get(CONF_TLS_FINGERPRINT, "")},
            ): str,
            vol.Optional(CONFIRM_TLS_FINGERPRINT, default=False): bool,
            vol.Optional(FETCH_TLS_FINGERPRINT, default=False): bool,
            **(
                {vol.Optional(REMOVE_TLS_FINGERPRINT, default=False): bool}
                if wifi_options and data.get(CONF_TLS_FINGERPRINT)
                else {}
            ),
            vol.Required(
                CONF_LINK_CLIENT_DEVICES,
                default=data.get(CONF_LINK_CLIENT_DEVICES, DEFAULT_LINK_CLIENT_DEVICES),
            ): bool,
            vol.Required(
                CONF_ENABLE_NEW_CLIENT_TRACKERS,
                default=data.get(
                    CONF_ENABLE_NEW_CLIENT_TRACKERS, DEFAULT_ENABLE_NEW_CLIENT_TRACKERS
                ),
            ): bool,
            vol.Required(
                CONF_EXPERIMENTAL_CLIENT_BLOCK_CONTROLS,
                default=data.get(CONF_EXPERIMENTAL_CLIENT_BLOCK_CONTROLS, False),
            ): bool,
            vol.Required(
                CONF_EXPERIMENTAL_CLIENT_RENAME_CONTROLS,
                default=data.get(CONF_EXPERIMENTAL_CLIENT_RENAME_CONTROLS, False),
            ): bool,
            vol.Required(
                CONF_EXPERIMENTAL_DHCP_RESERVATIONS,
                default=data.get(CONF_EXPERIMENTAL_DHCP_RESERVATIONS, False),
            ): bool,
            vol.Required(
                CONF_EXPOSE_WIFI_SSIDS,
                default=data.get(CONF_EXPOSE_WIFI_SSIDS, DEFAULT_EXPOSE_WIFI_SSIDS),
            ): bool,
            vol.Optional(
                CONF_CLIENT_PREFIX,
                description={"suggested_value": data.get(CONF_CLIENT_PREFIX, "")},
            ): str,
            vol.Optional(
                CONF_CLIENT_POSTFIX,
                description={"suggested_value": data.get(CONF_CLIENT_POSTFIX, "")},
            ): str,
            vol.Optional(
                CONF_DECO_PREFIX,
                description={"suggested_value": data.get(CONF_DECO_PREFIX, "")},
            ): str,
            vol.Optional(
                CONF_DECO_POSTFIX,
                description={
                    "suggested_value": data.get(CONF_DECO_POSTFIX, DEFAULT_DECO_POSTFIX)
                },
            ): str,
            vol.Required(
                CONF_SYSLOG_ENABLED,
                default=data.get(CONF_SYSLOG_ENABLED, DEFAULT_SYSLOG_ENABLED),
            ): bool,
            vol.Optional(
                CONF_SYSLOG_HOST,
                description={"suggested_value": data.get(CONF_SYSLOG_HOST, "")},
            ): vol.All(str, vol.Strip),
            vol.Required(
                CONF_SYSLOG_PORT,
                default=data.get(CONF_SYSLOG_PORT, DEFAULT_SYSLOG_PORT),
            ): vol.All(vol.Coerce(int), vol.Range(min=1, max=65535)),
            vol.Required(
                CONF_SYSLOG_PROTOCOL,
                default=data.get(CONF_SYSLOG_PROTOCOL, DEFAULT_SYSLOG_PROTOCOL),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[SYSLOG_PROTOCOL_UDP, SYSLOG_PROTOCOL_TCP],
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_SYSLOG_LOG_LEVEL,
                default=data.get(CONF_SYSLOG_LOG_LEVEL, DEFAULT_SYSLOG_LOG_LEVEL),
            ): selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=list(SystemLogLevel.__members__),
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(
                CONF_SYSLOG_INTERVAL,
                default=data.get(CONF_SYSLOG_INTERVAL, DEFAULT_SYSLOG_INTERVAL),
            ): vol.All(vol.Coerce(int), vol.Range(min=MIN_SYSLOG_INTERVAL)),
            vol.Optional(
                CONF_SYSLOG_RESTAMP_OLD,
                default=data.get(CONF_SYSLOG_RESTAMP_OLD, False),
            ): bool,
        }
    )
    if wifi_options:
        schema.update(
            {
                vol.Required(
                    CONF_EXPERIMENTAL_WIFI_OPTIMIZATION,
                    default=data.get(CONF_EXPERIMENTAL_WIFI_OPTIMIZATION, False),
                ): bool,
                vol.Optional(
                    CONF_EXPERIMENTAL_LED_STATUS,
                    default=data.get(CONF_EXPERIMENTAL_LED_STATUS, False),
                ): bool,
                vol.Optional(
                    CONF_WIFI_OPTIMIZATION_EMAIL,
                    description={
                        "suggested_value": data.get(CONF_WIFI_OPTIMIZATION_EMAIL, "")
                    },
                ): vol.All(str, vol.Strip),
                vol.Optional(RENEW_WIFI_FINGERPRINT, default=False): bool,
                vol.Optional(
                    CONF_ALLOW_WIFI_AUTOMATIONS,
                    default=data.get(CONF_ALLOW_WIFI_AUTOMATIONS, False),
                ): bool,
            }
        )
    return schema


def _section_schema(data, fields, *, extra=None, options=False):
    schema = {
        key: validator
        for key, validator in _get_schema(data, wifi_options=options).items()
        if key.schema in fields
    }
    if extra:
        schema.update(extra)
    return vol.Schema(schema)


def _submitted_fields(user_input, fields):
    return {key: value for key, value in user_input.items() if key in fields}


def _validate_wifi_optimization(data):
    if not data.get(CONF_EXPERIMENTAL_WIFI_OPTIMIZATION):
        return {}
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", data.get(CONF_WIFI_OPTIMIZATION_EMAIL, "")):
        return {CONF_WIFI_OPTIMIZATION_EMAIL: "wifi_optimization_email_required"}
    return {}


def _led_setup_ready(data) -> bool:
    return bool(
        data.get(CONF_EXPERIMENTAL_WIFI_OPTIMIZATION)
        and not _validate_wifi_optimization(data)
        and re.fullmatch(
            r"[0-9a-fA-F]{64}", data.get(CONF_WIFI_OPTIMIZATION_FINGERPRINT) or ""
        )
    )


def _wifi_host(data) -> str | None:
    try:
        return urlsplit(data.get(CONF_HOST, "")).hostname
    except ValueError:
        return None


def _validate_syslog(data: dict[str, Any]) -> dict[str, str]:
    """Require a syslog host when forwarding is enabled."""
    if data.get(CONF_SYSLOG_ENABLED) and not data.get(CONF_SYSLOG_HOST):
        return {CONF_SYSLOG_HOST: "syslog_host_required"}
    return {}


# We need to make sure the optional keys are set so that they get updated in update_listener async_update_entry() call
def _ensure_user_input_optionals(data: dict[str, Any]) -> None:
    for key in [
        CONF_CLIENT_PREFIX,
        CONF_CLIENT_POSTFIX,
        CONF_DECO_PREFIX,
        CONF_DECO_POSTFIX,
        CONF_SYSLOG_HOST,
    ]:
        if key not in data:
            data[key] = ""


async def _async_test_credentials(
    hass: HomeAssistant,
    data: dict[str, Any],
    *,
    topology_snapshot: list[TpLinkDecoData] | None = None,
):
    """Return true if credentials is valid."""
    try:
        coordinators = await async_create_and_refresh_coordinators(
            hass,
            data,
        )
        if topology_snapshot is not None:
            topology_snapshot.append(coordinators[COORDINATOR_DECOS_KEY].data)
        await asyncio.gather(
            coordinators[COORDINATOR_DECOS_KEY].async_shutdown(),
            coordinators[COORDINATOR_CLIENTS_KEY].async_shutdown(),
            coordinators[COORDINATOR_MOBILE_KEY].async_shutdown(),
            coordinators[COORDINATOR_WIRELESS_KEY].async_shutdown(),
        )
        return {}
    except DecoTlsPinError as err:
        return {"base": err.translation_key}
    except TimeoutException:
        return {"base": "timeout_connect"}
    except ConfigEntryAuthFailed as err:
        _LOGGER.error("Error authenticating credentials: %s", err)
        return {"base": "invalid_auth"}
    except ConfigEntryNotReady as err:
        _LOGGER.error("Error connection to host: %s", err)
        return {"base": "invalid_host"}
    except Exception as err:
        _LOGGER.error("Error testing credentials: %s", err)
        return {"base": "unknown"}


class _TlsEnrollment:
    """Share the credential-free confirmation step across setup and options."""

    _pending_tls_enrollment = None
    _connection_draft = None
    _connection_protocol = None
    _connection_mode = None
    _connection_errors = None

    async def _async_connection_label_values(self, *keys):
        language = self.hass.config.language
        translations = (
            await async_get_translations(self.hass, language, "selector", [DOMAIN])
            if isinstance(language, str)
            else {}
        )
        return [
            translations.get(
                f"component.{DOMAIN}.selector.connection_summary.options.{key}",
                CONNECTION_LABELS[key],
            )
            for key in keys
        ]

    async def _async_connection_menu(self, step_id):
        original = self._connection_original()
        placeholders = {}
        menu_options = ["connection_https", "connection_http"]
        if original.get(CONF_HOST):
            method = _connection_method(original)
            http = method == "http"
            current, https_action, http_action = (
                await self._async_connection_label_values(
                    method,
                    "switch_https" if http else "edit_https",
                    "edit_http" if http else "switch_http",
                )
            )
            placeholders = {
                "current_method": current,
                # The frontend may still have the previous menu translation cached.
                "current_protocol": current,
                "https_action": https_action,
                "http_action": http_action,
            }
            menu_options = {
                "connection_https": https_action,
                "connection_http": http_action,
            }
        return self.async_show_menu(
            step_id=step_id,
            menu_options=menu_options,
            description_placeholders=_wiki_placeholders(step_id) | placeholders,
        )

    async def async_step_connection_http(self, user_input=None):
        return await self._async_connection_protocol("http", user_input)

    async def async_step_connection_https(self, user_input=None):
        return await self._async_connection_protocol("https", user_input)

    def _connection_original(self):
        return getattr(self, "_original_data", {})

    def _connection_error_form(self, data, errors):
        self._connection_errors = errors
        protocol = self._connection_protocol or (
            "https" if data.get(CONF_HOST, "").startswith("https://") else "http"
        )
        return self._show_connection_protocol(
            protocol,
            data,
            {
                key if key in ADDRESS_FIELDS else "base": value
                for key, value in errors.items()
            },
        )

    def _show_connection_protocol(self, protocol, data=None, errors=None):
        original = self._connection_original()
        if data is None:
            data = dict(original)
            if CONF_HOST in original and not original[CONF_HOST].startswith(
                f"{protocol}://"
            ):
                # The other protocol is a new choice, not another stored address.
                data[CONF_HOST] = ""
        else:
            data = dict(data)
        if CONF_HOST not in data:
            data[CONF_HOST] = f"{protocol}://192.168.0.1"
        extra = {}
        if protocol == "https":
            modes = list(TLS_MODES)
            saved_pin = original.get(CONF_TLS_FINGERPRINT)
            unverified = (
                original.get(CONF_HOST, "").startswith("https://")
                and original.get(CONF_VERIFY_SSL) is False
                and not saved_pin
            )
            if saved_pin:
                modes.insert(0, "keep")
                label = (
                    "Opgeslagen SHA-256"
                    if self.hass.config.language == "nl"
                    else "Saved SHA-256"
                )
                extra[vol.Optional("saved_tls_fingerprint")] = (
                    selector.ConstantSelector({"value": f"{label}: {saved_pin}"})
                )
            default = (
                "keep" if saved_pin else "unverified" if unverified else "standard"
            )
            extra[vol.Required(TLS_MODE, default=self._connection_mode or default)] = (
                selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=modes,
                        translation_key=TLS_MODE,
                        mode=selector.SelectSelectorMode.LIST,
                    )
                )
            )
        return self.async_show_form(
            step_id=f"connection_{protocol}",
            description_placeholders=_wiki_placeholders(f"connection_{protocol}"),
            data_schema=_section_schema(data, ADDRESS_FIELDS, extra=extra),
            errors=errors or {},
            last_step=False,
        )

    async def _async_connection_protocol(self, protocol, user_input):
        self._connection_protocol = protocol
        if user_input is None:
            self._connection_mode = None
            self._connection_draft = None
            return self._show_connection_protocol(protocol)

        data = _submitted_fields(user_input, ADDRESS_FIELDS)
        self._connection_mode = (
            user_input.get(TLS_MODE) if protocol == "https" else None
        )
        host = data.get(CONF_HOST, "")
        try:
            address = urlsplit(host)
            valid = address.scheme == protocol and bool(address.hostname)
        except ValueError:
            valid = False
        if not valid:
            return self._show_connection_protocol(
                protocol, data, {CONF_HOST: f"connection_requires_{protocol}"}
            )

        original = self._connection_original()
        if protocol == "http":
            # Keep the existing HTTPS-redirect policy for legacy HTTP entries.
            data[CONF_VERIFY_SSL] = (
                original.get(CONF_VERIFY_SSL, True)
                if original.get(CONF_HOST, "").startswith("http://")
                else True
            )
        elif self._connection_mode == "retrieve":
            data[FETCH_TLS_FINGERPRINT] = True
            return await self._async_submit_connection(data)
        elif self._connection_mode == "manual":
            self._connection_draft = data
            return await self.async_step_connection_manual()
        elif self._connection_mode == "keep" and original.get(CONF_TLS_FINGERPRINT):
            data[CONF_VERIFY_SSL] = False
            return await self._async_submit_connection(data)
        elif self._connection_mode == "unverified":
            self._connection_draft = data
            return await self.async_step_connection_unverified()
        else:
            data[CONF_VERIFY_SSL] = True

        if original.get(CONF_TLS_FINGERPRINT):
            self._connection_draft = data
            return await self.async_step_connection_remove_pin()
        return await self._async_submit_connection(data)

    async def async_step_connection_manual(self, user_input=None):
        assert self._connection_draft is not None
        data = self._connection_draft
        errors = {}
        if user_input is not None:
            values = _submitted_fields(
                user_input, (CONF_TLS_FINGERPRINT, CONFIRM_TLS_FINGERPRINT)
            )
            if values.get(CONF_TLS_FINGERPRINT):
                result = await self._async_submit_connection(
                    {**data, **values, CONF_VERIFY_SSL: False}
                )
                if result.get("step_id") not in (
                    "connection_https",
                    "connection",
                    "user",
                ):
                    return result
                errors = {
                    (
                        key
                        if key in (CONF_TLS_FINGERPRINT, CONFIRM_TLS_FINGERPRINT)
                        else "base"
                    ): value
                    for key, value in self._connection_errors.items()
                }
                data = data | values
            else:
                errors = {CONF_TLS_FINGERPRINT: "invalid_tls_fingerprint"}
        return self.async_show_form(
            step_id="connection_manual",
            description_placeholders=_wiki_placeholders("connection_manual"),
            data_schema=_section_schema(
                data, (CONF_TLS_FINGERPRINT, CONFIRM_TLS_FINGERPRINT)
            ),
            errors=errors,
            last_step=False,
        )

    async def async_step_connection_unverified(self, user_input=None):
        assert self._connection_draft is not None
        if user_input and user_input.get(CONFIRM_UNVERIFIED_HTTPS) is True:
            data = {**self._connection_draft, CONF_VERIFY_SSL: False}
            if self._connection_original().get(CONF_TLS_FINGERPRINT):
                data[REMOVE_TLS_FINGERPRINT] = True
                data[CONFIRM_TLS_FINGERPRINT] = True
            return await self._async_submit_connection(data)

        return self.async_show_form(
            step_id="connection_unverified",
            data_schema=vol.Schema(
                {vol.Required(CONFIRM_UNVERIFIED_HTTPS, default=False): bool}
            ),
            errors=(
                {CONFIRM_UNVERIFIED_HTTPS: "unverified_https_not_confirmed"}
                if user_input is not None
                else {}
            ),
            last_step=False,
        )

    async def async_step_connection_remove_pin(self, user_input=None):
        assert self._connection_draft is not None
        if user_input and user_input.get(CONFIRM_TLS_FINGERPRINT) is True:
            return await self._async_submit_connection(
                {
                    **self._connection_draft,
                    REMOVE_TLS_FINGERPRINT: True,
                    CONFIRM_TLS_FINGERPRINT: True,
                }
            )
        return self.async_show_form(
            step_id="connection_remove_pin",
            data_schema=vol.Schema(
                {vol.Required(CONFIRM_TLS_FINGERPRINT, default=False): bool}
            ),
            errors=(
                {CONFIRM_TLS_FINGERPRINT: "tls_fingerprint_not_confirmed"}
                if user_input is not None
                else {}
            ),
            last_step=False,
        )

    async def _async_offer_tls_fingerprint(
        self, data, next_step, errors, *, saved_fingerprint=None
    ):
        if data.get(REMOVE_TLS_FINGERPRINT):
            errors[FETCH_TLS_FINGERPRINT] = "tls_enrollment_conflict"
        elif not is_https_origin(data.get(CONF_HOST)):
            errors[FETCH_TLS_FINGERPRINT] = "tls_fingerprint_requires_https"
        if errors:
            return None

        try:
            fingerprint = await self.hass.async_add_executor_job(
                read_https_fingerprint, data[CONF_HOST]
            )
        except OSError:
            errors["base"] = "tls_pin_handshake"
            return None

        self._pending_tls_enrollment = (
            dict(data),
            fingerprint,
            next_step,
            saved_fingerprint,
        )
        return await self.async_step_tls_fingerprint()

    async def async_step_tls_fingerprint(self, user_input=None):
        """Only continue to the pinned login after explicit confirmation."""
        assert self._pending_tls_enrollment is not None
        data, fingerprint, next_step, saved_fingerprint = self._pending_tls_enrollment
        if user_input and user_input.get(TRUST_TLS_FINGERPRINT) is True:
            self._pending_tls_enrollment = None
            return await next_step(
                {
                    **data,
                    CONF_TLS_FINGERPRINT: fingerprint,
                    CONF_VERIFY_SSL: False,
                    CONFIRM_TLS_FINGERPRINT: True,
                }
            )

        host = data[CONF_HOST]
        matches = saved_fingerprint == fingerprint
        if self.hass.config.language == "nl":
            change = (
                "Er is nog geen vingerafdruk opgeslagen. Bevestigen slaat de gevonden waarde op."
                if not saved_fingerprint
                else (
                    "De vingerafdrukken zijn gelijk. De opgeslagen waarde blijft behouden."
                    if matches
                    else "De vingerafdrukken verschillen. Bevestigen vervangt de opgeslagen waarde."
                )
            )
            display = {
                "tls_review_host": f"HTTPS-adres van de Deco: {host}",
                "tls_review_saved": f"Opgeslagen SHA-256: {saved_fingerprint or 'Geen'}",
                "tls_review_retrieved": f"Opgehaalde SHA-256: {fingerprint}",
                "tls_review_change": change,
                "tls_review_warning": "Vergelijk de opgehaalde vingerafdruk met een onafhankelijk gecontroleerde waarde voordat je bevestigt.",
            }
        else:
            change = (
                "No saved pin. Confirming will save the retrieved fingerprint."
                if not saved_fingerprint
                else (
                    "Fingerprints match. Confirming will keep the same pin."
                    if matches
                    else "Fingerprints differ. Confirming will replace the saved pin."
                )
            )
            display = {
                "tls_review_host": f"Deco HTTPS address: {host}",
                "tls_review_saved": f"Saved SHA-256: {saved_fingerprint or 'None'}",
                "tls_review_retrieved": f"Retrieved SHA-256: {fingerprint}",
                "tls_review_change": change,
                "tls_review_warning": "Compare the retrieved fingerprint with an independently verified value before confirming.",
            }

        # Constants render even when the frontend's cached translations are stale.
        schema = {
            vol.Optional(key): selector.ConstantSelector({"value": value})
            for key, value in display.items()
        }
        schema[vol.Required(TRUST_TLS_FINGERPRINT, default=False)] = bool
        return self.async_show_form(
            step_id="tls_fingerprint",
            data_schema=vol.Schema(schema),
            description_placeholders={
                "host": host,
                "fingerprint": ":".join(
                    fingerprint[i : i + 2] for i in range(0, len(fingerprint), 2)
                ).upper(),
            },
            errors=(
                {TRUST_TLS_FINGERPRINT: "tls_fingerprint_not_confirmed"}
                if user_input is not None
                else {}
            ),
        )


class _TopologyEnrollment:
    """Edit one per-mesh Ethernet fallback at a time."""

    def _topology_view(self) -> tuple[TpLinkDecoData, dict[str, str]]:
        raise NotImplementedError

    async def _async_topology_done(self, links: dict[str, str]):
        raise NotImplementedError

    async def _async_topology_back(self):
        raise NotImplementedError

    def _topology_candidates(self) -> dict[str, str]:
        data, saved = self._topology_view()
        if len(data.decos) < 2:
            return {}
        return {
            mac: deco.name or mac
            for mac, deco in data.decos.items()
            if not deco.master
            and (
                mac in saved
                or (
                    deco.online
                    and has_wired_backhaul(deco)
                    and mac not in data.reported_uplinks
                )
            )
        }

    @staticmethod
    def _topology_selector(labels: dict[str, str], *, multiple=False):
        return selector.SelectSelector(
            selector.SelectSelectorConfig(
                options=[
                    {"value": mac, "label": name}
                    for mac, name in sorted(
                        labels.items(), key=lambda item: (item[1].casefold(), item[0])
                    )
                ],
                mode=selector.SelectSelectorMode.DROPDOWN,
                multiple=multiple,
            )
        )

    async def async_step_topology(self, user_input=None):
        candidates = self._topology_candidates()
        if not candidates:
            if user_input is not None:
                return await self._async_topology_back()
            return self.async_show_form(
                step_id="topology_unavailable", data_schema=vol.Schema({})
            )
        errors = {}
        if user_input is not None:
            mac = user_input.get("uplink_satellite")
            if mac in candidates:
                self._topology_satellite = mac
                return await self.async_step_topology_parent()
            errors["base"] = "invalid_topology_uplink"
        return self.async_show_form(
            step_id="topology",
            data_schema=vol.Schema(
                {vol.Required("uplink_satellite"): self._topology_selector(candidates)}
            ),
            errors=errors,
            last_step=False,
        )

    async def async_step_topology_unavailable(self, user_input=None):
        return await self._async_topology_back()

    async def async_step_topology_parent(self, user_input=None):
        data, saved = self._topology_view()
        mac = getattr(self, "_topology_satellite", None)
        candidates = self._topology_candidates()
        if mac not in candidates:
            return await self.async_step_topology()
        peers = {
            peer: deco.name or peer for peer, deco in data.decos.items() if peer != mac
        }
        errors = {}
        if user_input is not None:
            parent = user_input.get("uplink_parent")
            links = dict(saved)
            if user_input.get("forget_uplink") or parent is None:
                links.pop(mac, None)
                return await self._async_topology_done(links)
            if parent in peers:
                links[mac] = parent
                trial = TpLinkDecoData(data.master_deco, data.decos, links)
                if (
                    mac in trial.reported_uplinks
                    or mac in trial.manual_uplinks
                    or not data.decos[mac].online
                    or not data.decos[parent].online
                    or not has_wired_backhaul(data.decos[mac])
                ):
                    return await self._async_topology_done(links)
            errors["base"] = "invalid_topology_uplink"

        previous = saved.get(mac)
        fields = {
            vol.Optional(
                "uplink_parent",
                description=(
                    {"suggested_value": previous} if previous in peers else None
                ),
            ): self._topology_selector(peers)
        }
        if previous is not None:
            fields[vol.Optional("forget_uplink", default=False)] = bool
        return self.async_show_form(
            step_id="topology_parent",
            data_schema=vol.Schema(fields),
            description_placeholders={"satellite": candidates[mac]},
            errors=errors,
            last_step=False,
        )


class TplinkDecoFlowHandler(
    _TopologyEnrollment, _TlsEnrollment, config_entries.ConfigFlow, domain=DOMAIN
):
    """Config flow for tplink_deco."""

    VERSION = 7
    reauth_entry: ConfigEntry = None

    def __init__(self):
        """Initialize."""
        self._errors = {}
        self._setup_data = None
        self._setup_topology: list[TpLinkDecoData] = []

    async def async_step_user(self, user_input=None):
        """Choose the protocol before showing connection fields."""
        return await self._async_connection_menu("user")

    async def _async_submit_connection(self, user_input):
        self._errors = {}
        self._pending_tls_enrollment = None
        self._setup_data = None
        self._setup_topology.clear()
        data = _submitted_fields(user_input, CONNECTION_FIELDS)
        if data.pop(FETCH_TLS_FINGERPRINT, False):
            result = await self._async_offer_tls_fingerprint(
                data, self._async_submit_connection, self._errors
            )
            if result is not None:
                return result
        else:
            self._errors = _validate_tls_settings(data)
        if not self._errors:
            self._errors = await _async_test_credentials(
                self.hass,
                {
                    CONF_TIMEOUT_ERROR_RETRIES: DEFAULT_TIMEOUT_ERROR_RETRIES,
                    CONF_TIMEOUT_SECONDS: DEFAULT_TIMEOUT_SECONDS,
                    **data,
                },
                topology_snapshot=self._setup_topology,
            )
        if not self._errors:
            self._setup_data = data
            return await self.async_step_setup_polling()
        return self._connection_error_form(data, self._errors)

    async def async_step_setup_polling(self, user_input=None):
        assert self._setup_data is not None
        fields = (CONF_SCAN_INTERVAL, CONF_ENABLE_NEW_CLIENT_TRACKERS)
        if user_input is not None:
            data = _submitted_fields(user_input, fields)
            _normalize_intervals(data)
            self._setup_data.update(data)
            if user_input.get(SHOW_ADVANCED_POLLING):
                return await self.async_step_setup_polling_advanced()
            return await self._async_topology_back()
        return self.async_show_form(
            step_id="setup_polling",
            description_placeholders=_wiki_placeholders("setup_polling"),
            data_schema=_section_schema(
                self._setup_data,
                fields,
                extra={vol.Optional(SHOW_ADVANCED_POLLING, default=False): bool},
            ),
            errors={},
            last_step=False,
        )

    async def async_step_setup_polling_advanced(self, user_input=None):
        assert self._setup_data is not None
        errors = {}
        values = self._setup_data
        if user_input is not None:
            values = _submitted_fields(user_input, POLLING_DETAILS)
            _normalize_intervals(values)
            errors = _validate_intervals(values)
            if not errors:
                self._setup_data.update(values)
                return await self._async_topology_back()
        return self.async_show_form(
            step_id="setup_polling_advanced",
            description_placeholders=_wiki_placeholders("setup_polling_advanced"),
            data_schema=_section_schema(self._setup_data | values, POLLING_DETAILS),
            errors=errors,
            last_step=False,
        )

    def _topology_view(self):
        snapshot = self._setup_topology
        return (
            snapshot[-1] if snapshot else TpLinkDecoData(),
            (self._setup_data or {}).get(CONF_MANUAL_UPLINKS, {}),
        )

    async def _async_topology_done(self, links):
        self._setup_data[CONF_MANUAL_UPLINKS] = links
        return await self._async_topology_back()

    async def _async_topology_back(self):
        if self._topology_candidates():
            return await self.async_step_setup_topology()
        return await self.async_step_setup_finish()

    async def async_step_setup_topology(self, user_input=None):
        return self.async_show_menu(
            step_id="setup_topology",
            menu_options=["setup_finish", "topology"],
        )

    async def async_step_setup_finish(self, user_input=None):
        assert self._setup_data is not None
        if user_input is not None:
            defaults = vol.Schema(_get_schema(self._setup_data))({})
            data = defaults | self._setup_data
            _normalize_intervals(data)
            data.setdefault(CONF_DECO_POSTFIX, DEFAULT_DECO_POSTFIX)
            _ensure_user_input_optionals(data)
            for key in (FETCH_TLS_FINGERPRINT, CONFIRM_TLS_FINGERPRINT):
                data.pop(key, None)
            return self.async_create_entry(title=data[CONF_HOST], data=data)
        return self.async_show_form(
            step_id="setup_finish", data_schema=vol.Schema({}), last_step=True
        )

    async def async_step_reauth(self, user_input=None):
        """Perform reauth upon an API authentication error."""
        self.reauth_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Dialog that informs the user that reauth is required."""
        self._errors = {}

        if user_input is not None:
            data = dict(self.reauth_entry.data)
            data.update(user_input)

            self._errors = await _async_test_credentials(self.hass, data)
            if len(self._errors) == 0:
                self.hass.config_entries.async_update_entry(
                    self.reauth_entry, data=data
                )
                await self.hass.config_entries.async_reload(self.reauth_entry.entry_id)
                return self.async_abort(reason="reauth_successful")

        return self.async_show_form(
            step_id="reauth_confirm",
            description_placeholders=_wiki_placeholders("reauth_confirm"),
            data_schema=vol.Schema(_get_auth_schema(self.reauth_entry.data)),
            errors=self._errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry):
        return TplinkDecoOptionsFlowHandler(config_entry)


class TplinkDecoOptionsFlowHandler(
    _TopologyEnrollment, _TlsEnrollment, config_entries.OptionsFlow
):
    """Config flow options handler for tplink_deco."""

    def __init__(self, config_entry: ConfigEntry):
        """Initialize HACS options flow."""
        self.data = dict(config_entry.data)
        self._original_data = dict(self.data)
        self._pending_fingerprint: str | None = None
        self._pending_section = None

    async def _async_review_options(self, fields):
        self._pending_section = (tuple(fields), _submitted_fields(self.data, fields))
        return await self.async_step_review()

    async def async_step_review(self, user_input=None):
        return self.async_show_menu(
            step_id="review",
            menu_options=["save_settings", "back_to_settings"],
        )

    async def async_step_review_connection(self, user_input=None):
        if self._pending_section is None:
            return await self.async_step_init()
        fields, data = self._pending_section
        previous = self._original_data
        old_method, new_method, pin_change = await self._async_connection_label_values(
            _connection_method(previous),
            _connection_method(data),
            _pin_change(
                previous.get(CONF_TLS_FINGERPRINT), data.get(CONF_TLS_FINGERPRINT)
            ),
        )
        unchanged = all(previous.get(key) == data.get(key) for key in fields)
        return self.async_show_menu(
            step_id="connection_unchanged" if unchanged else "review_connection",
            menu_options=(
                ["back_to_settings"]
                if unchanged
                else ["save_settings", "back_to_settings"]
            ),
            description_placeholders={
                "old_method": old_method,
                "new_method": new_method,
                "pin_change": pin_change,
            },
        )

    async def async_step_connection_unchanged(self, user_input=None):
        return await self.async_step_review_connection()

    async def async_step_back_to_settings(self, user_input=None):
        return await self.async_step_init()

    async def async_step_save_settings(self, user_input=None):
        if self._pending_section is None:
            return await self.async_step_init()
        fields, updates = self._pending_section
        current = self.config_entry.data
        if all(current.get(key) == updates.get(key) for key in fields):
            return await self.async_step_init()
        if set(fields).intersection(CONNECTION_SETTINGS) and any(
            current.get(key) != self._original_data.get(key)
            for key in CONNECTION_SETTINGS
        ):
            # Another settings dialog may have replaced the pin since review.
            return await self.async_step_init()
        protected = {
            *CONNECTION_SETTINGS,
            *WIFI_FIELDS,
            *LED_FIELDS,
            CONF_WIFI_OPTIMIZATION_FINGERPRINT,
            CONF_MANUAL_UPLINKS,
            CONF_SATELLITE_PERFORMANCE,
        }
        if protected.intersection(fields) and current.get(
            CONF_HOST
        ) != self._original_data.get(CONF_HOST):
            return await self.async_step_init()
        if any(
            key in fields and current.get(key) != self._original_data.get(key)
            for key in (CONF_MANUAL_UPLINKS, CONF_SATELLITE_PERFORMANCE)
        ):
            return await self.async_step_init()
        if updates.get(CONF_EXPERIMENTAL_LED_STATUS) and not _led_setup_ready(current):
            return await self.async_step_init()
        self._pending_section = None
        data = {
            key: value for key, value in current.items() if key not in fields
        } | updates
        self.hass.config_entries.async_update_entry(
            entry=self.config_entry,
            title=data[CONF_HOST],
            data=data,
        )
        return self.async_create_entry(data={})

    def _show_section(self, step, fields, errors=None):
        return self.async_show_form(
            step_id=step,
            description_placeholders=_wiki_placeholders(step),
            data_schema=_section_schema(self.data, fields, options=True),
            errors=errors or {},
            last_step=False,
        )

    async def async_step_init(self, user_input=None):
        self._original_data = dict(self.config_entry.data)
        self.data = dict(self._original_data)
        self._pending_tls_enrollment = None
        self._pending_fingerprint = None
        self._pending_section = None
        self._pending_satellite_pins = {}
        return self.async_show_menu(
            step_id="init",
            menu_options=[
                "connection",
                "wifi",
                "led",
                "client_settings",
                "mesh",
                "updates_and_logs",
            ],
        )

    def _show_settings_menu(self, step, *choices):
        return self.async_show_menu(
            step_id=step,
            menu_options=[*choices, "back_to_settings"],
            description_placeholders=_wiki_placeholders(step),
        )

    async def async_step_client_settings(self, user_input=None):
        return self._show_settings_menu("client_settings", "clients", "naming")

    async def async_step_mesh(self, user_input=None):
        return self._show_settings_menu("mesh", "topology", "satellite_performance")

    async def async_step_updates_and_logs(self, user_input=None):
        return self._show_settings_menu("updates_and_logs", "polling", "logs")

    def _topology_view(self):
        entry_data = self.hass.data.get(DOMAIN, {}).get(self.config_entry.entry_id, {})
        coordinator = entry_data.get(COORDINATOR_DECOS_KEY)
        return (
            coordinator.data if coordinator is not None else TpLinkDecoData(),
            self.data.get(CONF_MANUAL_UPLINKS, {}),
        )

    async def _async_topology_done(self, links):
        self.data[CONF_MANUAL_UPLINKS] = links
        return await self._async_review_options((CONF_MANUAL_UPLINKS,))

    async def _async_topology_back(self):
        return await self.async_step_init()

    async def async_step_satellite_performance(self, user_input=None):
        return self.async_show_menu(
            step_id="satellite_performance",
            menu_options=[
                "satellite_performance_fetch",
                "satellite_performance_manual",
                "back_to_settings",
            ],
        )

    def _satellite_performance_candidates(self):
        mesh, _ = self._topology_view()
        pins = self.data.get(CONF_SATELLITE_PERFORMANCE, {})
        candidates = {
            mac: deco.name or mac
            for mac, deco in mesh.decos.items()
            if not deco.master
            and (mac in pins or satellite_host(mesh, mac, self.data[CONF_HOST]))
        }
        for mac in pins:
            if mac not in candidates:
                deco = mesh.decos.get(mac)
                candidates[mac] = (deco.name or mac) if deco else mac
        return mesh, candidates

    async def async_step_satellite_performance_fetch(self, user_input=None):
        mesh, candidates = self._satellite_performance_candidates()
        hosts = {
            mac: host
            for mac in candidates
            if (host := satellite_host(mesh, mac, self.data[CONF_HOST]))
        }
        if not hosts:
            return await self.async_step_satellite_performance_unavailable()
        errors = {}
        if user_input is not None:
            selection = user_input.get("performance_satellites", [])
            if (
                not selection
                or len(selection) > 8
                or not set(selection) <= hosts.keys()
            ):
                errors["performance_satellites"] = "satellite_performance_selection"
            else:
                selection = list(dict.fromkeys(selection))
                try:
                    fingerprints = await asyncio.gather(
                        *(
                            self.hass.async_add_executor_job(
                                read_https_fingerprint, hosts[mac]
                            )
                            for mac in selection
                        ),
                        return_exceptions=True,
                    )
                    self._pending_satellite_pins = {
                        mac: (hosts[mac], normalize_tls_fingerprint(pin))
                        for mac, pin in zip(selection, fingerprints, strict=True)
                        if isinstance(pin, str)
                    }
                except ValueError:
                    self._pending_satellite_pins = {}
                if len(self._pending_satellite_pins) == len(selection):
                    return await self.async_step_satellite_performance_trust()
                self._pending_satellite_pins = {}
                errors["base"] = "tls_pin_handshake"
        return self.async_show_form(
            step_id="satellite_performance_fetch",
            data_schema=vol.Schema(
                {
                    vol.Required("performance_satellites"): self._topology_selector(
                        {mac: candidates[mac] for mac in hosts}, multiple=True
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_satellite_performance_trust(self, user_input=None):
        mesh, candidates = self._satellite_performance_candidates()
        pending = self._pending_satellite_pins
        if not pending or any(
            satellite_host(mesh, mac, self.data[CONF_HOST]) != host
            for mac, (host, _) in pending.items()
        ):
            self._pending_satellite_pins = {}
            return await self.async_step_satellite_performance_fetch()
        saved = self.data.get(CONF_SATELLITE_PERFORMANCE, {})
        if user_input and user_input.get(TRUST_TLS_FINGERPRINT) is True:
            self.data[CONF_SATELLITE_PERFORMANCE] = saved | {
                mac: pin for mac, (_, pin) in pending.items()
            }
            self._pending_satellite_pins = {}
            return await self._async_review_options((CONF_SATELLITE_PERFORMANCE,))
        rows = []
        for mac, (host, pin) in pending.items():
            previous = saved.get(mac)
            compare = f"`{previous}` -> " if previous and previous != pin else ""
            rows.append(f"- {candidates[mac]} ({host}): {compare}`{pin}`")
        return self.async_show_form(
            step_id="satellite_performance_trust",
            data_schema=vol.Schema(
                {vol.Required(TRUST_TLS_FINGERPRINT, default=False): bool}
            ),
            description_placeholders={"satellites": "\n".join(rows)},
            errors=(
                {TRUST_TLS_FINGERPRINT: "tls_fingerprint_not_confirmed"}
                if user_input is not None
                else {}
            ),
        )

    async def async_step_satellite_performance_manual(self, user_input=None):
        _, candidates = self._satellite_performance_candidates()
        if not candidates:
            return await self.async_step_satellite_performance_unavailable()
        if user_input and user_input.get("performance_satellite") in candidates:
            self._performance_satellite = user_input["performance_satellite"]
            return await self.async_step_satellite_performance_pin()
        return self.async_show_form(
            step_id="satellite_performance_manual",
            data_schema=vol.Schema(
                {
                    vol.Required("performance_satellite"): self._topology_selector(
                        candidates
                    )
                }
            ),
        )

    async def async_step_satellite_performance_unavailable(self, user_input=None):
        if user_input is not None:
            return await self.async_step_init()
        return self.async_show_form(
            step_id="satellite_performance_unavailable", data_schema=vol.Schema({})
        )

    async def async_step_satellite_performance_pin(self, user_input=None):
        mesh, _ = self._topology_view()
        mac = self._performance_satellite
        deco = mesh.decos.get(mac)
        pins = dict(self.data.get(CONF_SATELLITE_PERFORMANCE, {}))
        errors = {}
        pin_field = "satellite_tls_fingerprint"
        host = satellite_host(mesh, mac, self.data[CONF_HOST])
        if user_input is not None:
            if user_input.get("remove_satellite_performance"):
                pins.pop(mac, None)
            elif host is None:
                return await self.async_step_satellite_performance_unavailable()
            else:
                try:
                    pins[mac] = normalize_tls_fingerprint(user_input.get(pin_field, ""))
                except ValueError:
                    errors[pin_field] = "invalid_tls_fingerprint"
            if not errors:
                self.data[CONF_SATELLITE_PERFORMANCE] = pins
                return await self._async_review_options((CONF_SATELLITE_PERFORMANCE,))
        return self.async_show_form(
            step_id="satellite_performance_pin",
            description_placeholders={
                "satellite": (deco.name or mac) if deco else mac,
                "host": host or "-",
            },
            data_schema=vol.Schema(
                {
                    vol.Optional(pin_field): str,
                    vol.Optional("remove_satellite_performance", default=False): bool,
                }
            ),
            errors=errors,
        )

    async def async_step_wifi_fingerprint(self, user_input=None):
        """Require explicit trust before storing the discovered key."""
        assert self._pending_fingerprint is not None
        if user_input and user_input.get("trust_fingerprint") is True:
            if _wifi_host(self.config_entry.data) != _wifi_host(self.data):
                return await self.async_step_init()
            self.data[CONF_WIFI_OPTIMIZATION_FINGERPRINT] = self._pending_fingerprint
            return await self._async_review_options(
                (*WIFI_FIELDS, *WIFI_DETAILS[:2], CONF_WIFI_OPTIMIZATION_FINGERPRINT)
            )

        return self.async_show_form(
            step_id="wifi_fingerprint",
            data_schema=vol.Schema(
                {vol.Required("trust_fingerprint", default=False): bool}
            ),
            description_placeholders={
                "host": _wifi_host(self.data),
                "fingerprint": self._pending_fingerprint,
            },
            errors=(
                {"base": "wifi_fingerprint_not_confirmed"}
                if user_input is not None
                else {}
            ),
        )

    async def async_step_connection(self, user_input=None):
        return await self._async_connection_menu("connection")

    async def _async_submit_connection(self, user_input):
        """Validate only connection settings, without changing unrelated options."""
        errors = {}
        if user_input is not None:
            self._pending_tls_enrollment = None
            self.data = self._original_data | _submitted_fields(
                user_input, CONNECTION_FIELDS
            )
            fetch_tls = self.data.pop(FETCH_TLS_FINGERPRINT, False)
            host_changed = _wifi_host(self.data) != _wifi_host(self._original_data)
            if host_changed and self.config_entry.data.get(
                CONF_EXPERIMENTAL_WIFI_OPTIMIZATION
            ):
                errors[CONF_HOST] = "disable_wifi_before_host_change"
            if fetch_tls:
                result = await self._async_offer_tls_fingerprint(
                    self.data,
                    self._async_submit_connection,
                    errors,
                    saved_fingerprint=self._original_data.get(CONF_TLS_FINGERPRINT),
                )
                if result is not None:
                    return result
                return self._connection_error_form(self.data, errors)
            errors |= _validate_tls_settings(self.data, self._original_data)
            if not errors and any(
                self.data.get(key) != self._original_data.get(key)
                for key in CONNECTION_SETTINGS
            ):
                errors = await _async_test_credentials(self.hass, self.data)
            if not errors:
                fields = CONNECTION_SETTINGS
                if host_changed:
                    self.data.pop(CONF_WIFI_OPTIMIZATION_FINGERPRINT, None)
                    fields = (*fields, CONF_WIFI_OPTIMIZATION_FINGERPRINT)
                self._pending_section = (fields, _submitted_fields(self.data, fields))
                return await self.async_step_review_connection()
        return self._connection_error_form(self.data, errors)

    async def async_step_polling(self, user_input=None):
        fields = (CONF_SCAN_INTERVAL, *POLLING_DETAILS)
        errors = {}
        if user_input is not None:
            updates = _submitted_fields(user_input, fields)
            _normalize_intervals(updates)
            self.data.update(updates)
            errors = _validate_intervals(updates)
            if not errors:
                return await self._async_review_options(fields)
        return self._show_section("polling", fields, errors)

    async def async_step_clients(self, user_input=None):
        if user_input is not None:
            self.data.update(_submitted_fields(user_input, CLIENT_FIELDS))
            return await self._async_review_options(CLIENT_FIELDS)
        return self._show_section("clients", CLIENT_FIELDS)

    async def async_step_naming(self, user_input=None):
        if user_input is not None:
            self.data.update({key: user_input.get(key, "") for key in CLIENT_NAMES})
            return await self._async_review_options(CLIENT_NAMES)
        return self._show_section("naming", CLIENT_NAMES)

    async def async_step_led(self, user_input=None):
        if not _led_setup_ready(self._original_data) and (
            not self._original_data.get(CONF_EXPERIMENTAL_LED_STATUS)
            or (user_input and user_input.get(CONF_EXPERIMENTAL_LED_STATUS))
        ):
            return await self.async_step_led_setup_required()
        if user_input is not None:
            self.data.update(_submitted_fields(user_input, LED_FIELDS))
            return await self._async_review_options(LED_FIELDS)
        return self._show_section("led", LED_FIELDS)

    async def async_step_led_setup_required(self, user_input=None):
        return self._show_settings_menu("led_setup_required", "wifi")

    async def async_step_wifi(self, user_input=None):
        if user_input is not None:
            self.data.update(_submitted_fields(user_input, WIFI_FIELDS))
            if self.data.get(CONF_EXPERIMENTAL_WIFI_OPTIMIZATION):
                return await self.async_step_wifi_details()
            self.data.pop(CONF_ALLOW_WIFI_AUTOMATIONS, None)
            return await self._async_review_options(
                (*WIFI_FIELDS, CONF_ALLOW_WIFI_AUTOMATIONS)
            )
        return self._show_section("wifi", WIFI_FIELDS)

    async def async_step_wifi_details(self, user_input=None):
        errors = {}
        if user_input is not None:
            if _wifi_host(self.config_entry.data) != _wifi_host(self.data):
                return await self.async_step_init()
            self.data.update(_submitted_fields(user_input, WIFI_DETAILS[:2]))
            errors = _validate_wifi_optimization(self.data)
            if not errors:
                saved = self._original_data.get(CONF_WIFI_OPTIMIZATION_FINGERPRINT)
                if not user_input.get(RENEW_WIFI_FINGERPRINT) and re.fullmatch(
                    r"[0-9a-fA-F]{64}", saved or ""
                ):
                    return await self._async_review_options(
                        (*WIFI_FIELDS, *WIFI_DETAILS[:2])
                    )
                host = _wifi_host(self.data)
                if host is None:
                    errors["base"] = "wifi_fingerprint_unavailable"
                else:
                    try:
                        await async_process_requirements(
                            self.hass, DOMAIN, [TMP_REQUIREMENT]
                        )
                        self._pending_fingerprint = (
                            await self.hass.async_add_executor_job(
                                read_ssh_fingerprint, host
                            )
                        )
                    except RequirementsNotFound:
                        errors["base"] = "wifi_fingerprint_dependency_failed"
                    except ConnectionRefusedError:
                        errors["base"] = "wifi_tmp_connection_refused"
                    except OSError:
                        errors["base"] = "wifi_fingerprint_unavailable"
                    else:
                        return await self.async_step_wifi_fingerprint()
        return self._show_section("wifi_details", WIFI_DETAILS, errors)

    async def async_step_logs(self, user_input=None):
        if user_input is not None:
            self.data.update(_submitted_fields(user_input, (CONF_SYSLOG_ENABLED,)))
            if self.data.get(CONF_SYSLOG_ENABLED):
                return await self.async_step_log_details()
            return await self._async_review_options((CONF_SYSLOG_ENABLED,))
        return self._show_section("logs", (CONF_SYSLOG_ENABLED,))

    async def async_step_log_details(self, user_input=None):
        errors = {}
        if user_input is not None:
            self.data[CONF_SYSLOG_HOST] = user_input.get(CONF_SYSLOG_HOST, "")
            self.data.update(_submitted_fields(user_input, SYSLOG_DETAILS))
            errors = _validate_syslog(self.data)
            if not errors:
                return await self._async_review_options(
                    (CONF_SYSLOG_ENABLED, *SYSLOG_DETAILS)
                )
        return self._show_section("log_details", SYSLOG_DETAILS, errors)
