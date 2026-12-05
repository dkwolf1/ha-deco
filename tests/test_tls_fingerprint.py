"""Verify that Deco HTTPS pinning fails before sending an HTTP request."""

import asyncio
from datetime import UTC
from datetime import datetime
from datetime import timedelta
import ssl

import aiohttp
from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import pytest

from custom_components.tplink_deco.api import TplinkDecoApi
from custom_components.tplink_deco.tls import DecoTlsPinError
from custom_components.tplink_deco.tls import normalize_tls_fingerprint
from custom_components.tplink_deco.tls import read_https_fingerprint


@pytest.mark.parametrize("value", ["ab" * 31, "gg" * 32, "a:" * 32, "ab:" * 32])
def test_reject_invalid_fingerprints(value):
    with pytest.raises(ValueError):
        normalize_tls_fingerprint(value)


@pytest.mark.parametrize("host", ["http://deco.local", "https://deco.local:99999"])
def test_pin_requires_valid_https_origin(host):
    with pytest.raises(ValueError):
        TplinkDecoApi(None, host, "admin", "test", False, tls_fingerprint="01" * 32)


@pytest.mark.asyncio
async def test_https_pin_is_checked_before_http_and_never_follows_redirect(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Deco test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(minutes=10))
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ssl_context.load_cert_chain(cert_file, key_file)
    requests = []

    async def record_request(request):
        requests.append(request.path)
        if request.path == "/redirect":
            raise web.HTTPTemporaryRedirect(location="/unexpected")
        return web.Response(text=await request.text())

    app = web.Application()
    app.router.add_post("/{path:.*}", record_request)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0, ssl_context=ssl_context).start()
        host = f"https://127.0.0.1:{runner.addresses[0][1]}"
        assert (
            await asyncio.to_thread(read_https_fingerprint, host)
            == cert.fingerprint(hashes.SHA256()).hex()
        )
        assert not requests
        async with aiohttp.ClientSession() as session:
            wrong = "01" * 32
            api = TplinkDecoApi(
                session, host, "admin", "test", False, tls_fingerprint=wrong
            )
            with pytest.raises(DecoTlsPinError) as err:
                await api.async_login()
            assert err.value.translation_key == "tls_pin_mismatch"
            assert wrong not in str(err.value)
            assert not requests

            fingerprint = cert.fingerprint(hashes.SHA256()).hex(":").upper()
            api = TplinkDecoApi(
                session, host, "admin", "test", False, tls_fingerprint=fingerprint
            )
            async with await api._async_http_post(
                f"{host}/login", data="test"
            ) as response:
                assert await response.text() == "test"
            with pytest.raises(DecoTlsPinError) as err:
                await api._async_http_post(f"{host}/redirect", data="test")
            assert err.value.translation_key == "tls_pin_redirect"
            assert requests == ["/login", "/redirect"]
    finally:
        await runner.cleanup()
