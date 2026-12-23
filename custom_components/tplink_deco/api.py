import asyncio
import base64
from collections.abc import Callable
import gzip
import hashlib
import io
from ipaddress import IPv4Address
import json
import logging
import math
from pathlib import PurePosixPath
import re
import secrets
import tarfile
from typing import Any
from urllib.parse import quote_plus
import zlib

from Crypto.Cipher import PKCS1_v1_5
from Crypto.PublicKey import RSA
import aiohttp
from aiohttp.hdrs import CONTENT_TYPE
from aiohttp.hdrs import SET_COOKIE
from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher
from cryptography.hazmat.primitives.ciphers import algorithms
from cryptography.hazmat.primitives.ciphers import modes
import homeassistant.util.ssl as ssl

from .const import DEFAULT_TIMEOUT_ERROR_RETRIES
from .const import DEFAULT_TIMEOUT_SECONDS
from .const import OPERATING_MODE_ACCESS_POINT
from .const import OPERATING_MODE_ROUTER
from .const import OPERATING_MODE_UNKNOWN
from .exceptions import EmptyDataException
from .exceptions import ForbiddenException
from .exceptions import LoginForbiddenException
from .exceptions import LoginInvalidException
from .exceptions import TimeoutException
from .exceptions import TransientConnectionException
from .exceptions import UnexpectedApiException
from .exceptions import UnsupportedFirmwareException
from .system_log import SystemLogLevel
from .tls import DecoTlsPinError
from .tls import is_https_origin
from .tls import normalize_tls_fingerprint

AES_KEY_BYTES = 16
MIN_AES_KEY = 10 ** (AES_KEY_BYTES - 1)
MAX_AES_KEY = (10**AES_KEY_BYTES) - 1

PKCS1_v1_5_HEADER_BYTES = 11

SYSTEM_LOG_CONTEXT = "Get System Log"

_LOGGER: logging.Logger = logging.getLogger(__name__)
LEGACY_ERROR_DECODING_PATTERN = re.compile(r"^<Error Decoding (.*)>$")


class _DecoHttpStatusError(aiohttp.ClientResponseError):
    """Keep the HTTP status without a session URL, headers, or reason text."""

    def __init__(self, status: int) -> None:
        super().__init__(request_info=None, history=(), status=status)

    def __str__(self) -> str:
        return f"HTTP {self.status}"


def _raise_for_http_status(response: aiohttp.ClientResponse) -> None:
    try:
        response.raise_for_status()
    except aiohttp.ClientResponseError as err:
        raise _DecoHttpStatusError(err.status) from None


def _decode_system_log(body: bytes) -> str:
    """Decode firmware-dependent snapshots without extracting files to disk."""
    if body.startswith(b"\x1f\x8b"):
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError, zlib.error) as err:
            raise UnexpectedApiException(
                f"{SYSTEM_LOG_CONTEXT} returned invalid gzip data"
            ) from err

    stream = io.BytesIO(body)
    if not tarfile.is_tarfile(stream):
        if body[257:262] == b"ustar":
            raise UnexpectedApiException(
                f"{SYSTEM_LOG_CONTEXT} returned an invalid tar archive"
            )
        return body.decode("utf-8", errors="replace")

    stream.seek(0)
    try:
        with tarfile.open(fileobj=stream, mode="r:") as archive:
            members = [member for member in archive.getmembers() if member.isfile()]
            if not members:
                return ""
            member = next(
                (m for m in members if PurePosixPath(m.name).name == "syslog.log"),
                members[0],
            )
            extracted = archive.extractfile(member)
            if extracted is None:
                raise UnexpectedApiException(
                    f"{SYSTEM_LOG_CONTEXT} could not read the archived log"
                )
            with extracted:
                return extracted.read().decode("utf-8", errors="replace")
    except (tarfile.TarError, OSError, EOFError) as err:
        raise UnexpectedApiException(
            f"{SYSTEM_LOG_CONTEXT} returned an invalid tar archive"
        ) from err


def normalize_name(name: str):
    """Normalize Deco/client names from current and legacy decoding behavior."""
    if not isinstance(name, str) or not name:
        return name

    match = LEGACY_ERROR_DECODING_PATTERN.match(name)
    if match:
        return match.group(1)

    return name


def byte_len(n: int) -> int:
    return (int(math.log2(n)) + 8) >> 3


def decode_name_with_fallback(name: str):
    """Decode base64 encoded names and fall back to the raw name."""
    if not name:
        return name

    try:
        decoded = base64.b64decode(name, validate=True)
        return normalize_name(decoded.decode("utf-8"))
    except Exception:
        return normalize_name(name)


def rsa_encrypt(n: int, e: int, plaintext: bytes) -> bytes:
    """
    RSA encrypts plaintext. TP-Link breaks the plaintext down into blocks and concatenates the output.
    :param n: The RSA public key's n value
    :param e: The RSA public key's e value
    :param plaintext: The data to encrypt
    :return: RSA encrypted ciphertext
    """
    public_key = RSA.construct((n, e)).publickey()
    encryptor = PKCS1_v1_5.new(public_key)
    block_size = byte_len(n)
    bytes_per_block = block_size - PKCS1_v1_5_HEADER_BYTES

    encrypted_text = ""
    text_bytes = len(plaintext)
    index = 0
    while index < text_bytes:
        content_num_bytes = min(bytes_per_block, text_bytes - index)
        content = plaintext[index : index + content_num_bytes]
        encrypted_text += encryptor.encrypt(content).hex()
        index += content_num_bytes

    return encrypted_text


def aes_encrypt(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    """
    AES-CBC encrypt with PKCS #7 padding. This matches the AES options on TP-Link routers.
    :param key: The AES key
    :param iv: The AES IV
    :param plaintext: Data to encrypt
    :return: Ciphertext
    """
    padder = padding.PKCS7(algorithms.AES.block_size).padder()
    plaintext_bytes: bytes = padder.update(plaintext) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    encryptor = cipher.encryptor()
    ciphertext = encryptor.update(plaintext_bytes) + encryptor.finalize()
    return ciphertext


def aes_decrypt(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    """
    AES-CBC decrypt with PKCS #7 padding.
    :param key: The AES key
    :param iv: The AES IV
    :param plaintext: Data to encrypt
    :return: Ciphertext
    """
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    decryptor = cipher.decryptor()
    ciphertext = decryptor.update(plaintext) + decryptor.finalize()
    return ciphertext


class ReservationPreconditionError(ValueError):
    """The reservation was not sent because a precondition failed."""

    def __init__(self, translation_key: str) -> None:
        super().__init__(translation_key)
        self.translation_key = translation_key


def normalize_mac(mac: object) -> str | None:
    """Return a MAC address as upper-case colon notation, or None if invalid."""
    if not isinstance(mac, str):
        return None
    key = mac.replace("-", "").replace(":", "").upper()
    if not re.fullmatch(r"[0-9A-F]{12}", key):
        return None
    return ":".join(key[i : i + 2] for i in range(0, 12, 2))


def check_data_error_code(context, data):
    error_code = data.get("error_code") or data.get("errorcode")
    if error_code:
        if error_code == "timeout":
            raise TimeoutException(f'{context} response error_code="timeout"')

        _LOGGER.debug("%s error_code=%s", context, error_code)
        raise UnexpectedApiException(f"{context} error_code={error_code}")


class TplinkDecoApi:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        username: str,
        password: str,
        verify_ssl: bool,
        timeout_error_retries: int = DEFAULT_TIMEOUT_ERROR_RETRIES,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        *,
        tls_fingerprint: str | None = None,
        on_tls_pin_status: Callable[[bool], None] | None = None,
    ) -> None:
        self._host = host
        self._username = username
        self._password = password
        self._session = session
        self._operation_lock = asyncio.Lock()
        self._timeout_error_retries = timeout_error_retries
        self._timeout_seconds = timeout_seconds
        self._auth_errors = 0

        self._aes_key = None
        self._aes_key_bytes = None
        self._aes_iv = None
        self._aes_iv_bytes = None

        self._password_rsa_n = None
        self._password_rsa_e = None
        self._sign_rsa_n = None
        self._sign_rsa_e = None

        self._login_future = None
        self._seq = None
        self._stok = None
        self._cookie = None
        self._use_outer_session = False

        # Some Deco firmwares put the LuCI JSON API behind the same encrypted
        # session used by the local web UI.  These values belong to that outer
        # session; the existing fields above are for the LuCI API session.
        self._outer_id = None
        self._outer_aes_key = None
        self._outer_aes_key_bytes = None
        self._outer_aes_iv = None
        self._outer_aes_iv_bytes = None
        self._outer_rsa_n = None
        self._outer_rsa_e = None
        self._outer_seq = None

        self._tls_pin = None
        self._on_tls_pin_status = on_tls_pin_status
        if tls_fingerprint is not None:
            if not is_https_origin(host) or verify_ssl is not False:
                raise ValueError(
                    "Deco TLS pin requires an HTTPS origin and pin-only verification."
                )
            self._host = host.rstrip("/")
            self._tls_pin = aiohttp.Fingerprint(
                bytes.fromhex(normalize_tls_fingerprint(tls_fingerprint))
            )
        if self._tls_pin is not None:
            self._ssl_context = self._tls_pin
        elif verify_ssl:
            self._ssl_context = None
        else:
            context = ssl.get_default_no_verify_context()
            self._ssl_context = context

    # Return list of deco devices
    async def async_list_devices(self) -> dict:
        async with self._operation_lock:
            return await self._async_call_with_retry(self._async_list_devices)

    async def _async_list_devices(self) -> dict:
        await self.async_login_if_needed()

        context = "List Devices"
        device_list_payload = {"operation": "read"}
        response_json = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/device",
            params={"form": "device_list"},
            data=self._encode_payload(device_list_payload),
        )
        data = self._decrypt_data(context, response_json["data"])
        self._check_authenticated_data_error_code(context, data)

        try:
            device_list = data["result"]["device_list"]
            _LOGGER.debug("List devices device_count=%d", len(device_list))

            for device in device_list:
                custom_nickname = device.get("custom_nickname")
                if custom_nickname is not None:
                    device["custom_nickname"] = decode_name_with_fallback(
                        custom_nickname
                    )

            return device_list
        except Exception as err:
            _LOGGER.error("%s parse response error=%s", context, err)
            raise err

    # Reboot decos.
    async def async_reboot_decos(self, deco_macs, *, retry: bool = True) -> None:
        async with self._operation_lock:
            if retry:
                await self._async_call_with_retry(self._async_reboot_decos, deco_macs)
            else:
                await self._async_reboot_decos(deco_macs)

    async def _async_reboot_decos(self, deco_macs) -> None:
        await self.async_login_if_needed()

        context = f"Reboot Decos {deco_macs}"
        client_payload = {
            "operation": "reboot",
            "params": {"mac_list": [{"mac": mac} for mac in deco_macs]},
        }
        response_json = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/device",
            params={"form": "system"},
            data=self._encode_payload(client_payload),
        )

        data = self._decrypt_data(context, response_json["data"])
        self._check_authenticated_data_error_code(context, data)
        _LOGGER.debug("Rebooted decos %s", deco_macs)

    async def async_get_wireless(self, form: str) -> dict:
        """Return wireless configuration for a form."""
        async with self._operation_lock:
            return await self._async_call_with_retry(self._async_get_wireless, form)

    async def _async_get_wireless(self, form: str) -> dict:
        """Return wireless configuration without exposing it in logs."""
        await self.async_login_if_needed()

        context = f"Get Wireless {form}"
        response_json = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/wireless",
            params={"form": form},
            data=self._encode_payload({"operation": "read"}),
        )

        data = self._decrypt_data(context, response_json["data"])
        self._check_authenticated_data_error_code(context, data)
        return data.get("result", {})

    # Return performance data (CPU / memory)
    async def async_get_performance(self) -> dict:
        async with self._operation_lock:
            return await self._async_call_with_retry(self._async_get_performance)

    async def _async_get_performance(self) -> dict:
        await self.async_login_if_needed()

        context = "Get Performance"
        performance_payload = {"operation": "read"}

        response_json = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/network",
            params={"form": "performance"},
            data=self._encode_payload(performance_payload),
        )

        data = self._decrypt_data(context, response_json["data"])
        self._check_authenticated_data_error_code(context, data)
        return data

    async def async_get_mobile_data_usage(self) -> int | None:
        """Return mobile data usage in KiB when supported by the firmware."""
        async with self._operation_lock:
            return await self._async_call_with_retry(self._async_get_mobile_data_usage)

    async def _async_get_mobile_data_usage(self) -> int | None:
        """Read only the non-sensitive mobile data usage value."""
        await self.async_login_if_needed()

        context = "Get Mobile Data Usage"
        response_json = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/network",
            params={"form": "internet"},
            data=self._encode_payload({"operation": "read"}),
        )

        data = self._decrypt_data(context, response_json["data"])
        self._check_authenticated_data_error_code(context, data)

        result = data.get("result")
        mobile_cpe = result.get("mobile_cpe") if isinstance(result, dict) else None
        if not isinstance(mobile_cpe, dict):
            _LOGGER.debug("Mobile data usage is not exposed by this firmware")
            return None

        value = mobile_cpe.get("data_usage")
        if isinstance(value, bool):
            return None

        try:
            usage_kib = int(value)
        except (TypeError, ValueError):
            return None

        if usage_kib < 0:
            return None

        _LOGGER.debug("Mobile data usage is available")
        return usage_kib

    async def async_get_system_log(
        self, level: SystemLogLevel = SystemLogLevel.ALL
    ) -> str:
        """Return the system log text at level or more severe."""
        async with self._operation_lock:
            return await self._async_call_with_retry(self._async_get_system_log, level)

    async def _async_get_system_log(self, level: SystemLogLevel) -> str:
        await self.async_login_if_needed()
        if self._outer_id is not None:
            raise UnsupportedFirmwareException(
                f"{SYSTEM_LOG_CONTEXT} is not supported on firmware with the legacy"
                " encrypted web session"
            )

        # These two calls are the web UI's Save Log: "build" snapshots the log at
        # level, and "save_log" returns that snapshot as one plain-text file.
        response_json = await self._async_post(
            SYSTEM_LOG_CONTEXT,
            self._log_export_url(),
            params={"form": "feedback_log"},
            data=self._encode_payload(
                {"operation": "build", "params": {"level": level}}
            ),
        )
        data = self._decrypt_data(SYSTEM_LOG_CONTEXT, response_json["data"])
        self._check_authenticated_data_error_code(SYSTEM_LOG_CONTEXT, data)
        return await self._async_save_system_log()

    def _log_export_url(self) -> str:
        return f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/log_export"

    async def _async_save_system_log(self) -> str:
        """Return the built snapshot. Unlike other calls, save_log is unencrypted."""
        form = aiohttp.FormData()
        form.add_field("operation", "save")
        cookies = dict([self._cookie.split("=", 1)]) if self._cookie else {}
        try:
            async with asyncio.timeout(self._timeout_seconds):
                response = await self._async_http_post(
                    self._log_export_url(),
                    params={"form": "save_log"},
                    data=form,
                    cookies=cookies,
                )
                _raise_for_http_status(response)
                if response.content_type == "text/plain":
                    body = await response.read()
                    return await asyncio.to_thread(_decode_system_log, body)
                raise self._save_log_error(await response.json(content_type=None))
        except asyncio.TimeoutError as err:
            raise TimeoutException(f"{SYSTEM_LOG_CONTEXT} timed out") from err
        except aiohttp.ClientResponseError as err:
            if err.status in (401, 403):
                self.clear_auth()
                raise ForbiddenException(
                    f"{SYSTEM_LOG_CONTEXT} forbidden: {err}"
                ) from err
            raise err
        except (aiohttp.ClientPayloadError, aiohttp.ServerDisconnectedError) as err:
            raise TransientConnectionException(
                f"{SYSTEM_LOG_CONTEXT} transient connection error: {err}"
            ) from err

    def _save_log_error(self, error: dict) -> Exception:
        """Return the exception for a save_log error body."""
        # LuCI answers an expired session with errorcode "timeout".
        error_code = error.get("errorcode") or error.get("error_code")
        if error_code == "timeout":
            self.clear_auth()
            return EmptyDataException(f"{SYSTEM_LOG_CONTEXT} session expired")
        return UnexpectedApiException(f"{SYSTEM_LOG_CONTEXT} error_code={error_code}")

    # Return list of clients. Default lists clients for all decos.
    async def async_list_clients(
        self, deco_mac="default", timeout_error_retries: int | None = None
    ) -> dict:
        async with self._operation_lock:
            return await self._async_call_with_retry(
                self._async_list_clients,
                deco_mac,
                timeout_error_retries=timeout_error_retries,
            )

    async def _async_list_clients(self, deco_mac) -> dict:
        await self.async_login_if_needed()

        context = f"List Clients {deco_mac}"
        client_payload = {"operation": "read", "params": {"device_mac": deco_mac}}
        response_json = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/client",
            params={"form": "client_list"},
            data=self._encode_payload(client_payload),
        )

        data = self._decrypt_data(context, response_json["data"])
        self._check_authenticated_data_error_code(context, data)

        try:
            client_list = data["result"]["client_list"]
            # client_list is only the connected clients
            _LOGGER.debug("%s client_count=%d", context, len(client_list))

            for client in client_list:
                client["name"] = decode_name_with_fallback(client["name"])

            return client_list
        except Exception as err:
            _LOGGER.error("%s parse response error=%s", context, err)
            raise err

    async def async_list_address_reservations(self) -> dict[str, Any]:
        """Read the DHCP address reservations without modifying them."""
        async with self._operation_lock:
            return await self._async_call_with_retry(
                self._async_list_address_reservations
            )

    async def _async_list_address_reservations(
        self, *, strict: bool = False
    ) -> dict[str, Any]:
        await self.async_login_if_needed()
        if self._outer_id is not None:
            raise UnsupportedFirmwareException(
                "Address reservations are not supported on legacy firmware"
            )
        response = await self._async_client_request(
            "List address reservations", "addr_reservation", {"operation": "getlist"}
        )
        result = response.get("result")
        if not isinstance(result, dict):
            raise UnexpectedApiException(
                "Deco returned an invalid address reservation list"
            )
        # Some firmware omits the list or returns an empty object when it is empty.
        entries = result.get("reservation_list")
        max_count = result.get("reservation_list_max_count")
        if strict and "reservation_list" not in result and type(max_count) is not int:
            raise UnexpectedApiException("Deco did not report a reservation table")
        if strict and "reservation_list" in result and entries is None:
            raise UnexpectedApiException(
                "Deco returned an incomplete reservation table"
            )
        if entries is None or entries == {}:
            entries = []
        if not isinstance(entries, list):
            raise UnexpectedApiException(
                "Deco returned an invalid address reservation list"
            )

        reservations = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            mac = normalize_mac(entry.get("mac"))
            ip = entry.get("ip")
            if mac is None or not isinstance(ip, str):
                continue
            try:
                address = IPv4Address(ip)
            except ValueError:
                continue
            reservations.append({"mac": mac, "ip": str(address)})

        if strict and len(reservations) != len(entries):
            raise UnexpectedApiException(
                "Deco returned an incomplete reservation table"
            )
        _LOGGER.debug("List address reservations count=%d", len(reservations))
        return {
            "reservations": reservations,
            "max_count": (
                max_count
                if isinstance(max_count, int) and not isinstance(max_count, bool)
                else None
            ),
        }

    async def async_reserve_current_ip(
        self, mac: str
    ) -> tuple[str, bool, dict[str, Any]]:
        """Add one reservation using the client's live address, then verify it."""
        key = normalize_mac(mac)
        if key is None or key == "00:00:00:00:00:00" or int(key[:2], 16) & 1:
            raise ReservationPreconditionError("reservation_client_required")
        async with self._operation_lock:
            await self._async_check_reservation_mode()
            table = await self._async_list_address_reservations(strict=True)
            response = await self._async_client_request(
                "Read client address",
                "client_list",
                {"operation": "read", "params": {"device_mac": "default"}},
            )
            result = response.get("result")
            clients = result.get("client_list") if isinstance(result, dict) else None
            if not isinstance(clients, list):
                raise UnexpectedApiException("Deco returned an invalid client list")
            matches = [
                client
                for client in clients
                if isinstance(client, dict) and normalize_mac(client.get("mac")) == key
            ]
            if len(matches) != 1 or matches[0].get("online") is not True:
                raise ReservationPreconditionError("reservation_client_offline")
            ip = matches[0].get("ip")
            try:
                if not isinstance(ip, str):
                    raise ValueError
                address = IPv4Address(ip)
            except ValueError:
                raise ReservationPreconditionError(
                    "reservation_ipv4_required"
                ) from None
            if (
                address.is_unspecified
                or address.is_loopback
                or address.is_link_local
                or address.is_multicast
                or address.is_reserved
            ):
                raise ReservationPreconditionError("reservation_ipv4_required")

            existing = [row for row in table["reservations"] if row["mac"] == key]
            if any(row["ip"] != ip for row in existing):
                raise ReservationPreconditionError("reservation_existing_client")
            if any(
                row["ip"] == ip and row["mac"] != key for row in table["reservations"]
            ):
                raise ReservationPreconditionError("reservation_address_taken")
            if existing:
                return ip, False, table
            limit = table["max_count"]
            if limit is not None and len(table["reservations"]) >= limit:
                raise ReservationPreconditionError("reservation_table_full")

            # Do not retry the write: a lost response may follow a successful add.
            await self._async_client_request(
                "Add address reservation",
                "addr_reservation",
                {
                    "operation": "add",
                    "params": {
                        "reservation_list": [{"mac": key.replace(":", "-"), "ip": ip}]
                    },
                },
            )
            table = await self._async_list_address_reservations(strict=True)
            if {"mac": key, "ip": ip} not in table["reservations"]:
                raise UnexpectedApiException("Deco did not verify the new reservation")
            return ip, True, table

    async def async_remove_address_reservation(
        self, mac: str
    ) -> tuple[str | None, bool, dict[str, Any]]:
        """Remove one existing reservation and verify the resulting table."""
        key = normalize_mac(mac)
        if key is None or key == "00:00:00:00:00:00" or int(key[:2], 16) & 1:
            raise ReservationPreconditionError("reservation_client_required")
        async with self._operation_lock:
            await self._async_check_reservation_mode()
            table = await self._async_list_address_reservations(strict=True)
            matches = [row for row in table["reservations"] if row["mac"] == key]
            if not matches:
                return None, False, table
            if len(matches) != 1:
                raise UnexpectedApiException("Deco returned ambiguous reservations")
            # A lost response may follow a successful removal; never replay the write.
            await self._async_client_request(
                "Remove address reservation",
                "addr_reservation",
                {
                    "operation": "remove",
                    "params": {"reservation_list": [key.replace(":", "-")]},
                },
            )
            table = await self._async_list_address_reservations(strict=True)
            if any(row["mac"] == key for row in table["reservations"]):
                raise UnexpectedApiException("Deco did not verify reservation removal")
            return matches[0]["ip"], True, table

    async def _async_check_reservation_mode(self) -> None:
        """Only allow writes when the Deco confirms router mode."""
        mode = await self._async_get_operating_mode()
        if mode == OPERATING_MODE_ACCESS_POINT:
            raise ReservationPreconditionError("reservation_access_point")
        if mode != OPERATING_MODE_ROUTER:
            raise ReservationPreconditionError("reservation_mode_unknown")

    async def async_get_operating_mode(self) -> str:
        """Read the mesh operating mode without changing any settings."""
        async with self._operation_lock:
            return await self._async_get_operating_mode()

    async def _async_get_operating_mode(self) -> str:
        try:
            await self.async_login_if_needed()
            if self._outer_id is not None:
                return OPERATING_MODE_UNKNOWN
            response = await self._async_admin_request(
                "Read Deco operating mode", "device", "mode", {"operation": "read"}
            )
        except (
            aiohttp.ClientError,
            EmptyDataException,
            ForbiddenException,
            LoginForbiddenException,
            LoginInvalidException,
            TimeoutException,
            TransientConnectionException,
            UnexpectedApiException,
            KeyError,
            TypeError,
            ValueError,
        ):
            return OPERATING_MODE_UNKNOWN
        result = response.get("result")
        mode = result.get("sysmode") if isinstance(result, dict) else None
        mode = mode.strip().casefold() if isinstance(mode, str) else None
        if mode in {"ap", "mobile_ap"}:
            return OPERATING_MODE_ACCESS_POINT
        if mode == "router":
            return OPERATING_MODE_ROUTER
        return OPERATING_MODE_UNKNOWN

    async def async_set_client_blocked(
        self, mac: str, blocked: bool, name: str = "ha-deco test client"
    ) -> bool:
        """Set and verify one block list entry; return whether it changed."""
        async with self._operation_lock:
            await self.async_login_if_needed()
            if self._outer_id is not None:
                raise UnsupportedFirmwareException(
                    "Client blocking is not supported by this test on legacy firmware"
                )

            key = mac.replace("-", ":").upper()
            if (key in await self._async_get_blocked_clients()) == blocked:
                return False

            wire_mac = key.replace(":", "-")
            clients = (
                [
                    {
                        "mac": wire_mac,
                        "name": base64.b64encode(name.encode()).decode(),
                        "client_type": "other",
                    }
                ]
                if blocked
                else [wire_mac]
            )
            # A timed-out write may already have reached the Deco. Do not retry it.
            await self._async_client_blocklist_request(
                {
                    "operation": "block" if blocked else "unblock",
                    "params": {"client_list": clients},
                }
            )
            if (key in await self._async_get_blocked_clients()) != blocked:
                raise UnexpectedApiException(
                    "Deco did not confirm the block list change"
                )
            return True

    async def async_get_blocked_clients(self) -> dict[str, str | None]:
        """Read the local block list without modifying it."""
        async with self._operation_lock:
            await self.async_login_if_needed()
            if self._outer_id is not None:
                raise UnsupportedFirmwareException(
                    "Client blocking is not supported by this test on legacy firmware"
                )
            return await self._async_get_blocked_clients()

    async def _async_get_blocked_clients(self) -> dict[str, str | None]:
        response = await self._async_client_blocklist_request({"operation": "list"})
        result = response.get("result")
        clients = result.get("client_list") if isinstance(result, dict) else None
        if clients == {}:
            return {}  # Some firmware returns an empty object instead of a list.
        if not isinstance(clients, list) or any(
            not isinstance(client, dict)
            or not isinstance(client.get("mac"), str)
            or not re.fullmatch(
                r"[0-9A-Fa-f]{12}", client["mac"].replace("-", "").replace(":", "")
            )
            for client in clients
        ):
            raise UnexpectedApiException("Deco returned an invalid blocked client list")
        blocked_clients = {}
        for client in clients:
            mac = client["mac"].replace("-", "").replace(":", "").upper()
            mac = ":".join(mac[i : i + 2] for i in range(0, len(mac), 2))
            name = client.get("name")
            blocked_clients[mac] = (
                decode_name_with_fallback(name) if isinstance(name, str) else None
            )
        return blocked_clients

    async def _async_client_blocklist_request(self, payload: dict) -> dict:
        return await self._async_client_request(
            "Client block list", "black_list", payload
        )

    async def async_rename_client(self, mac: str, name: str) -> bool:
        """Rename one connected client and verify both its name and type."""
        async with self._operation_lock:
            await self.async_login_if_needed()
            if self._outer_id is not None:
                raise UnsupportedFirmwareException(
                    "Client renaming is not supported on legacy Deco firmware"
                )

            key = mac.replace("-", "").replace(":", "").upper()
            client = await self._async_get_client_for_rename(key)
            if decode_name_with_fallback(client["name"]) == name:
                return False
            client_type = client.get("client_type")
            if not isinstance(client_type, str) or not client_type.strip():
                raise UnsupportedFirmwareException(
                    "Deco did not report the current client type; no rename was sent"
                )

            # Send the current type with the name because firmware applies them together.
            await self._async_client_request(
                "Rename client",
                "client_list",
                {
                    "operation": "write",
                    "params": {
                        "client_list": [
                            {
                                "mac": "-".join(
                                    key[i : i + 2] for i in range(0, 12, 2)
                                ),
                                "name": base64.b64encode(name.encode("utf-8")).decode(),
                                "user_set_name_type": True,
                                "client_type": client_type,
                            }
                        ]
                    },
                },
            )
            updated = await self._async_get_client_for_rename(key)
            if (
                decode_name_with_fallback(updated["name"]) != name
                or updated.get("client_type") != client_type
            ):
                raise UnexpectedApiException("Deco did not verify the client rename")
            return True

    async def _async_get_client_for_rename(self, mac_key: str) -> dict:
        response = await self._async_client_request(
            "Read client for rename",
            "client_list",
            {"operation": "read", "params": {"device_mac": "default"}},
        )
        result = response.get("result")
        clients = result.get("client_list") if isinstance(result, dict) else None
        if not isinstance(clients, list):
            raise UnexpectedApiException("Deco returned an invalid client list")
        matches = [
            client
            for client in clients
            if isinstance(client, dict)
            and isinstance(client.get("mac"), str)
            and client["mac"].replace("-", "").replace(":", "").upper() == mac_key
        ]
        if len(matches) != 1 or not isinstance(matches[0].get("name"), str):
            raise UnexpectedApiException("Deco did not report one matching client")
        return matches[0]

    async def _async_client_request(
        self, context: str, form: str, payload: dict
    ) -> dict:
        return await self._async_admin_request(context, "client", form, payload)

    async def _async_admin_request(
        self, context: str, endpoint: str, form: str, payload: dict
    ) -> dict:
        response = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/{endpoint}",
            params={"form": form},
            data=self._encode_payload(payload),
        )
        if not isinstance(response, dict):
            raise UnexpectedApiException(f"{context}: invalid response from Deco")
        data = (
            self._decrypt_data(context, response["data"])
            if "data" in response
            else response
        )
        if not isinstance(data, dict):
            raise UnexpectedApiException(f"{context}: invalid response from Deco")
        self._check_authenticated_data_error_code(context, data)
        return data

    def _generate_aes_key_and_iv(self):
        # TPLink requires key and IV to be a 16 digit number (no leading 0s)
        self._aes_key = secrets.randbelow(MAX_AES_KEY - MIN_AES_KEY) + MIN_AES_KEY
        self._aes_iv = secrets.randbelow(MAX_AES_KEY - MIN_AES_KEY) + MIN_AES_KEY
        self._aes_key_bytes = str(self._aes_key).encode("utf-8")
        self._aes_iv_bytes = str(self._aes_iv).encode("utf-8")
        _LOGGER.debug("Generated login encryption values")

    # Fetch password RSA keys
    async def _async_fetch_keys(self):
        context = "Fetch keys"
        response_json = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok=/login",
            params={"form": "keys"},
            data=json.dumps({"operation": "read"}),
        )

        try:
            keys = response_json["result"]["password"]
            self._password_rsa_n = int(keys[0], 16)
            self._password_rsa_e = int(keys[1], 16)
            _LOGGER.debug("Fetched password encryption key")
        except Exception as err:
            _LOGGER.error("%s parse response error=%s", context, err)
            raise err

    # Fetch sign RSA keys and seq no
    async def _async_fetch_auth(self):
        context = "Fetch auth"
        response_json = await self._async_post(
            context,
            f"{self._host}/cgi-bin/luci/;stok=/login",
            params={"form": "auth"},
            data=json.dumps({"operation": "read"}),
        )

        try:
            auth_result = response_json["result"]
            auth_key = auth_result["key"]
            self._sign_rsa_n = int(auth_key[0], 16)
            self._sign_rsa_e = int(auth_key[1], 16)

            self._seq = auth_result["seq"]
            _LOGGER.debug("Fetched request signing key")
        except Exception as err:
            _LOGGER.error("%s parse response error=%s", context, err)
            raise err

    async def async_login_if_needed(self):
        if self._seq is None or self._stok is None or self._cookie is None:
            await self.async_login()

    async def async_login(self):
        if self._login_future is not None:
            await asyncio.shield(self._login_future)
            return

        self._login_future = asyncio.get_running_loop().create_future()
        try:
            await self._async_login()
            self._login_future.set_result(True)
        except asyncio.CancelledError:
            self._login_future.cancel()
            raise
        except Exception as err:
            self._login_future.set_exception(err)
            raise
        finally:
            # Retrieve the error even when no other request is waiting for login.
            if self._login_future.done() and not self._login_future.cancelled():
                self._login_future.exception()
            self._login_future = None

    async def _async_login(self):
        if self._use_outer_session:
            await self._async_login_outer_session()
            return

        if self._aes_key is None:
            self._generate_aes_key_and_iv()
        if self._password_rsa_n is None:
            try:
                await self._async_fetch_keys()
            except aiohttp.ClientResponseError as err:
                if err.status != 401:
                    raise

                # The tested S7 firmware protects the LuCI keys endpoint with
                # HTTP 401 and instead exposes the API through its encrypted
                # local-web session. Only use that protocol after observing
                # this specific incompatibility signal.
                _LOGGER.debug(
                    "LuCI keys endpoint returned HTTP 401; trying legacy "
                    "outer-session authentication"
                )
                await self._async_login_outer_session()
                self._use_outer_session = True
                return
        if self._seq is None:
            await self._async_fetch_auth()

        password_encrypted = rsa_encrypt(
            self._password_rsa_n, self._password_rsa_e, self._password.encode()
        )

        login_payload = {
            "params": {"password": password_encrypted},
            "operation": "login",
        }
        context = "Login"
        try:
            response_json = await self._async_post(
                context,
                f"{self._host}/cgi-bin/luci/;stok=/login",
                params={"form": "login"},
                data=self._encode_payload(login_payload),
            )
        except ForbiddenException as err:
            raise LoginForbiddenException(
                (
                    "Login auth error. Likely caused by logging in with admin account on another device."
                    " See https://github.com/dkwolf1/ha-deco#manager-account."
                )
            ) from err

        data = self._decrypt_data(context, response_json["data"])
        error_code = data.get("error_code")
        result = data.get("result")
        if error_code != 0:
            if error_code == -5002:
                self.clear_auth()
                attempts = result.get("attemptsAllowed", "unknown")
                raise LoginInvalidException(attempts)
            raise UnexpectedApiException(f"Login error data={data}")
        check_data_error_code(context, data)

        try:
            self._stok = result["stok"]
        except Exception as err:
            _LOGGER.error("%s parse response error=%s", context, err)
            raise UnexpectedApiException from err

        if self._cookie is None:
            raise UnexpectedApiException(
                "Login response did not have a Set-Cookie header"
            )

        # Login success
        self._auth_errors = 0
        _LOGGER.debug("Login successful")

    async def _async_login_outer_session(self):
        """Log in through the legacy encrypted local-web session."""
        if self._outer_id is None:
            try:
                await self._async_outer_login()
            except Exception:
                # The handshake stores its challenge, key, and session values
                # incrementally. Never reuse a partially established session.
                self._clear_outer_auth()
                raise

        # The code=7 login is the complete authentication flow for this
        # firmware. It exposes the admin endpoints directly under /admin.
        self._seq = 0
        self._stok = ""
        self._cookie = "outer=1"
        self._auth_errors = 0
        _LOGGER.debug("Legacy outer-session login successful")

    @staticmethod
    def _security_encode(left: str, right: str, alphabet: str) -> str:
        """Match the legacy web UI's $.su.encrypt challenge function."""
        encoded = []
        for index in range(max(len(left), len(right))):
            left_code = ord(left[index]) if index < len(left) else 187
            right_code = ord(right[index]) if index < len(right) else 187
            encoded.append(alphabet[(left_code ^ right_code) % len(alphabet)])
        return "".join(encoded)

    async def _async_http_post(self, url: str, **kwargs):
        """Use one TLS policy for every request, including the login and log export."""
        if self._tls_pin is not None:
            kwargs["allow_redirects"] = False
        try:
            response = await self._session.post(url, ssl=self._ssl_context, **kwargs)
        except aiohttp.ServerFingerprintMismatch:
            if self._on_tls_pin_status is not None:
                self._on_tls_pin_status(False)
            raise DecoTlsPinError("tls_pin_mismatch") from None
        except aiohttp.ClientSSLError:
            if self._tls_pin is None:
                raise
            raise DecoTlsPinError("tls_pin_handshake") from None
        if self._tls_pin is not None and 300 <= response.status < 400:
            response.release()
            raise DecoTlsPinError("tls_pin_redirect")
        if self._tls_pin is not None and self._on_tls_pin_status is not None:
            self._on_tls_pin_status(True)
        return response

    async def _async_outer_post(self, params: dict[str, Any], data: str = ""):
        """POST a web-UI session request without applying outer encryption."""
        headers = {CONTENT_TYPE: "application/x-www-form-urlencoded; charset=UTF-8"}
        async with asyncio.timeout(self._timeout_seconds):
            return await self._async_http_post(
                f"{self._host}/",
                params=params,
                data=data,
                headers=headers,
            )

    async def _async_outer_login(self):
        """Establish the encrypted local-web session required by some Decos."""
        response = await self._async_outer_post({"code": 7, "asyn": 1})
        challenge_text = await response.text()
        if response.status != 401:
            _raise_for_http_status(response)
        challenge = challenge_text.rstrip("\r\n").split("\r\n")
        if len(challenge) < 5:
            challenge = challenge_text.rstrip("\r\n").splitlines()
        if len(challenge) < 5:
            raise UnexpectedApiException("Outer login challenge was malformed")

        response = await self._async_outer_post({"code": 16, "asyn": 0}, data="enable")
        enable_text = await response.text()
        _raise_for_http_status(response)
        if not enable_text.startswith("00000"):
            raise UnexpectedApiException("Could not enable outer session encryption")

        response = await self._async_outer_post({"code": 16, "asyn": 0}, data="get")
        key_text = await response.text()
        _raise_for_http_status(response)
        key_data = key_text.rstrip("\r\n").split("\r\n")
        if len(key_data) < 4:
            key_data = key_text.rstrip("\r\n").splitlines()
        if len(key_data) < 4 or key_data[0] != "00000":
            raise UnexpectedApiException("Outer session key response was malformed")

        self._outer_rsa_e = int(key_data[1], 16)
        self._outer_rsa_n = int(key_data[2], 16)
        self._outer_seq = int(key_data[3])
        self._outer_aes_key = str(
            secrets.randbelow(MAX_AES_KEY - MIN_AES_KEY) + MIN_AES_KEY
        )
        self._outer_aes_iv = str(
            secrets.randbelow(MAX_AES_KEY - MIN_AES_KEY) + MIN_AES_KEY
        )
        self._outer_aes_key_bytes = self._outer_aes_key.encode()
        self._outer_aes_iv_bytes = self._outer_aes_iv.encode()

        password_md5 = hashlib.md5(self._password.encode()).hexdigest()
        self._outer_id = self._security_encode(challenge[3], password_md5, challenge[4])
        password_encrypted = rsa_encrypt(
            self._outer_rsa_n, self._outer_rsa_e, self._password.encode()
        )
        response = await self._async_outer_post(
            {"code": 7, "asyn": 0, "id": self._outer_id},
            data=password_encrypted,
        )
        login_text = await response.text()
        if response.status != 200 or not login_text.startswith("00000"):
            self._clear_outer_auth()
            details = login_text.rstrip("\r\n").splitlines()
            attempts = details[2] if len(details) > 2 else "unknown"
            raise LoginInvalidException(attempts)

        aes_key_string = f"k={self._outer_aes_key}&i={self._outer_aes_iv}"
        encoded_aes_key = rsa_encrypt(
            self._outer_rsa_n, self._outer_rsa_e, aes_key_string.encode()
        )
        response = await self._async_outer_post(
            {"code": 16, "asyn": 0, "id": self._outer_id},
            data=f"set {encoded_aes_key}",
        )
        set_text = await response.text()
        _raise_for_http_status(response)
        if not set_text.startswith("00000"):
            self._clear_outer_auth()
            raise UnexpectedApiException("Could not install outer session AES key")
        _LOGGER.debug("Outer local-web session established")

    def _encode_outer_payload(self, data: str) -> str:
        encrypted = aes_encrypt(
            self._outer_aes_key_bytes,
            self._outer_aes_iv_bytes,
            data.encode(),
        )
        encrypted_b64 = base64.b64encode(encrypted).decode()
        sign_text = (
            f"k={self._outer_aes_key}&i={self._outer_aes_iv}"
            f"&s={self._outer_seq + len(encrypted_b64)}"
        )
        signature = rsa_encrypt(
            self._outer_rsa_n, self._outer_rsa_e, sign_text.encode()
        )
        return f"sign={signature}&data={encrypted_b64}"

    def _decode_outer_payload(self, data: str) -> str:
        decoded = base64.b64decode(data)
        decrypted = aes_decrypt(
            self._outer_aes_key_bytes, self._outer_aes_iv_bytes, decoded
        )
        padding_bytes = decrypted[-1]
        return decrypted[:-padding_bytes].decode()

    def _clear_outer_auth(self):
        self._outer_id = None
        self._outer_aes_key = None
        self._outer_aes_key_bytes = None
        self._outer_aes_iv = None
        self._outer_aes_iv_bytes = None
        self._outer_rsa_n = None
        self._outer_rsa_e = None
        self._outer_seq = None

    async def _async_post(
        self,
        context: str,
        url: str,
        params: dict[str, Any],
        data: Any,
    ) -> dict:
        authenticated_request = self._outer_id is not None or (
            self._stok not in (None, "") and f";stok={self._stok}/" in url
        )
        if self._outer_id is not None:
            luci_prefix = f"{self._host}/cgi-bin/luci/;stok={self._stok}"
            if url.startswith(luci_prefix):
                url = self._host + url[len(luci_prefix) :]
            params = dict(params)
            params["id"] = self._outer_id
            data = self._encode_outer_payload(data)
            headers = {CONTENT_TYPE: "application/x-www-form-urlencoded; charset=UTF-8"}
        else:
            headers = {CONTENT_TYPE: "application/json"}
        # Gebruik een dictionary voor cookies in plaats van een string in headers
        request_cookies = {}
        if self._cookie is not None:
            try:
                # Split 'sysauth=abc' naar {'sysauth': 'abc'}
                cookie_parts = self._cookie.split("=", 1)
                if len(cookie_parts) == 2:
                    request_cookies[cookie_parts[0]] = cookie_parts[1]
            except Exception:
                _LOGGER.warning("Could not parse session cookie")
        try:
            async with asyncio.timeout(self._timeout_seconds):
                response = await self._async_http_post(
                    url,
                    params=params,
                    data=data,
                    headers=headers,
                    cookies=request_cookies,  # Gebruik de cookies parameter
                )
                _raise_for_http_status(response)

                # Some Deco firmwares 307-redirect every http:// request to
                # https:// on the same host. aiohttp >= 3.14 (HA 2026.7+)
                # correctly drops per-request cookies on such cross-origin
                # (scheme-change) redirects per RFC 6265, so the sysauth
                # cookie never reaches the router and authenticated calls
                # return empty data. Permanently switch the base URL to
                # https so subsequent requests skip the redirect entirely.
                if (
                    response.history
                    and response.url.scheme == "https"
                    and self._host.startswith("http://")
                    and response.url.host == response.history[0].url.host
                ):
                    self._host = "https://" + self._host[len("http://") :]
                    _LOGGER.warning(
                        "%s: Router redirected to HTTPS, switching host to %s",
                        context,
                        self._host,
                    )

                # Verbeterde extractie: loop door alle Set-Cookie headers
                for cookie_header in response.headers.getall(SET_COOKIE, []):
                    match = re.search(r"(sysauth=[a-f0-9]+)", cookie_header)
                    if match:
                        self._cookie = match.group(1)
                        _LOGGER.debug("Received new session cookie")
                        break

                # Soms antwoordt de server met de verkeerde content-type
                if self._outer_id is not None:
                    response_text = await response.text()
                    if not response_text:
                        message = (
                            f"{context} outer response was empty "
                            f"status={response.status} "
                            f"url={response.url.with_query(None)} "
                            f"content_type={response.headers.get(CONTENT_TYPE)} "
                            f"history={len(response.history)}"
                        )
                        self.clear_auth()
                        raise EmptyDataException(message)
                    # A reboot can leave a stale outer session returning 200 with
                    # an empty or undecodable body; clear auth so retry logs in once.
                    try:
                        response_json = json.loads(
                            self._decode_outer_payload(response_text)
                        )
                    except (ValueError, IndexError) as err:
                        _LOGGER.debug(
                            "%s could not decode outer response, clearing stale session: %s",
                            context,
                            err,
                        )
                        self.clear_auth()
                        raise EmptyDataException(
                            f"{context} could not decode outer response"
                        ) from err
                else:
                    response_json = await response.json(content_type=None)
                if "error_code" in response_json:
                    error_code = response_json.get("error_code")
                    if error_code == -5002 and authenticated_request:
                        self.clear_auth()
                        raise EmptyDataException(
                            f"{context} session expired, error_code={error_code}"
                        )
                    if error_code != 0 and error_code != "":
                        _LOGGER.debug(
                            "%s error_code=%s",
                            context,
                            error_code,
                        )
                        raise UnexpectedApiException(f"{context} error: {error_code}")

                if self._outer_id is not None:
                    return {"data": response_json}
                return response_json
        except asyncio.TimeoutError as err:
            _LOGGER.debug(
                "%s timed out",
                context,
            )
            raise TimeoutException from err
        except aiohttp.ClientResponseError as err:
            is_client_list = params is not None and params.get("form") == "client_list"
            if err.status >= 500 and is_client_list:
                _LOGGER.debug(
                    "%s server response error: HTTP %s",
                    context,
                    err.status,
                )
            else:
                _LOGGER.error(
                    "%s client response error: %s",
                    context,
                    err,
                )
            if err.status == 401:
                self.clear_auth()
                raise err
            if err.status == 403:
                self.clear_auth()
                message = f"{context} Forbidden error: {err}"
                raise ForbiddenException(message) from err
            raise err
        except (aiohttp.ClientPayloadError, aiohttp.ServerDisconnectedError) as err:
            _LOGGER.debug(
                "%s transient connection error: %s",
                context,
                err,
            )
            raise TransientConnectionException(
                f"{context} transient connection error: {err}"
            ) from err
        except aiohttp.ClientConnectorError as err:
            # A 401/403 on the next call still clears invalid auth.
            _LOGGER.error(
                "%s connection error: %s",
                context,
                err,
            )
            raise err
        except aiohttp.ClientError as err:
            _LOGGER.error(
                "%s client error: %s",
                context,
                err,
            )
            raise err

    def _encode_payload(self, payload: Any):
        if self._outer_id is not None:
            return json.dumps(payload, separators=(",", ":"))
        data = self._encode_data(payload)
        sign = self._encode_sign(len(data))
        # Must URI encode data after calculating data length
        payload = f"sign={sign}&data={quote_plus(data)}"
        return payload

    def _encode_sign(self, data_len: int):
        if self._seq is None:
            self.clear_auth()
            message = "_seq is None"
            raise EmptyDataException(message)
        seq_with_data_len = self._seq + data_len
        auth_hash = (
            hashlib.md5(f"{self._username}{self._password}".encode()).digest().hex()
        )
        sign_text = (
            f"k={self._aes_key}&i={self._aes_iv}&h={auth_hash}&s={seq_with_data_len}"
        )
        sign = rsa_encrypt(self._sign_rsa_n, self._sign_rsa_e, sign_text.encode())
        return sign

    def _encode_data(self, payload: Any):
        payload_json = json.dumps(payload, separators=(",", ":"))

        data_encrypted = aes_encrypt(
            self._aes_key_bytes, self._aes_iv_bytes, payload_json.encode()
        )
        data = base64.b64encode(data_encrypted).decode()
        return data

    def clear_auth(self):
        _LOGGER.debug("clear_auth")
        self._seq = None
        self._stok = None
        self._cookie = None
        self._clear_outer_auth()

    async def async_logout(self) -> None:
        """Best-effort logout that always clears local authentication state."""
        async with self._operation_lock:
            if self._stok is None or self._cookie is None:
                self.clear_auth()
                return

            try:
                await self._async_post(
                    "Logout",
                    f"{self._host}/cgi-bin/luci/;stok={self._stok}/admin/system",
                    params={"form": "logout"},
                    data=self._encode_payload({"operation": "logout"}),
                )
            except Exception as err:
                _LOGGER.debug("Logout failed: %s", err)
            finally:
                self.clear_auth()

    def _check_authenticated_data_error_code(self, context: str, data: dict) -> None:
        """Check an authenticated response and recover from an expired session."""
        error_code = data.get("error_code") or data.get("errorcode")
        if error_code == -5002:
            self.clear_auth()
            raise EmptyDataException(
                f"{context} session expired, error_code={error_code}"
            )
        check_data_error_code(context, data)

    def _decrypt_data(self, context: str, data: str):
        if isinstance(data, dict):
            return data
        if data == "":
            self.clear_auth()
            message = f"{context} data is empty"
            raise EmptyDataException(message)

        try:
            data_decoded = base64.b64decode(data)
            data_decrypted = aes_decrypt(
                self._aes_key_bytes, self._aes_iv_bytes, data_decoded
            )
            # Remove the PKCS #7 padding
            num_padding_bytes = int(data_decrypted[-1])
            data_decrypted = data_decrypted[:-num_padding_bytes].decode()
            data_json = json.loads(data_decrypted)
            return data_json
        except Exception as err:
            _LOGGER.error("%s decode data error=%s", context, err)
            raise err

    async def _async_call_with_retry(
        self, func, *args, timeout_error_retries: int | None = None
    ):
        relogin_retried = False
        timeout_retries = 0
        transport_retries = 0
        max_timeout_retries = (
            self._timeout_error_retries
            if timeout_error_retries is None
            else timeout_error_retries
        )
        max_transport_retries = self._timeout_error_retries
        while True:
            try:
                return await func(*args)
            except (EmptyDataException, ForbiddenException) as err:
                if relogin_retried:
                    # Reached max relogin retries
                    raise err
                relogin_retried = True
                _LOGGER.debug(
                    "Re-login and retry potential expired auth error: %s",
                    err,
                )
            except TimeoutException as err:
                if timeout_retries >= max_timeout_retries:
                    # Reached max retries
                    raise err
                timeout_retries += 1
                _LOGGER.debug(
                    "Retry (%d of %d) timeout error: %s",
                    timeout_retries,
                    max_timeout_retries,
                    err,
                )
            except TransientConnectionException as err:
                if transport_retries >= max_transport_retries:
                    raise err
                transport_retries += 1
                _LOGGER.debug(
                    "Retry (%d of %d) transient connection error: %s",
                    transport_retries,
                    max_transport_retries,
                    err,
                )
