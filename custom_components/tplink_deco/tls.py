"""Validation and safe errors for the optional HTTPS certificate pin."""

import hashlib
import re
import socket
import ssl

from yarl import URL


def normalize_tls_fingerprint(value: str) -> str:
    """Accept an SHA-256 digest in plain or colon-separated hexadecimal."""
    candidate = value.strip()
    if not re.fullmatch(
        r"[a-fA-F0-9]{64}|(?:[a-fA-F0-9]{2}:){31}[a-fA-F0-9]{2}", candidate
    ):
        raise ValueError("Invalid Deco TLS fingerprint")
    return candidate.replace(":", "").lower()


def is_https_origin(value: str) -> bool:
    """Require an explicit HTTPS origin before sending pinned requests."""
    try:
        url = URL(value)
        return (
            url.scheme == "https"
            and bool(url.host)
            and url.port is not None
            and url.user is None
            and url.path == "/"
            and not url.query_string
            and not url.fragment
        )
    except (TypeError, ValueError):
        return False


def read_https_fingerprint(origin: str) -> str:
    """Read the leaf certificate over TLS without sending an HTTP request."""
    if not is_https_origin(origin):
        raise ValueError("Deco TLS fingerprint discovery requires an HTTPS origin")
    url = URL(origin)
    host = url.raw_host
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # This first connection only observes a certificate; it never authenticates.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket.create_connection((host, url.port), timeout=5) as connection:
        with context.wrap_socket(connection, server_hostname=host) as stream:
            certificate = stream.getpeercert(binary_form=True)
    if not certificate:
        raise OSError("Deco did not present a TLS certificate")
    return hashlib.sha256(certificate).hexdigest()


class DecoTlsPinError(Exception):
    """Reject the connection without exposing certificates or request data."""

    def __init__(self, key: str) -> None:
        self.translation_key = key
        super().__init__(
            {
                "tls_pin_mismatch": "Deco TLS certificate does not match the saved pin.",
                "tls_pin_redirect": "Pinned Deco HTTPS endpoint redirected; check the configured address.",
                "tls_pin_handshake": "TLS handshake with the pinned Deco endpoint failed.",
            }[key]
        )
