"""Regression tests for serializable forms and Deco status intervals."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

from homeassistant.components.device_tracker.const import CONF_SCAN_INTERVAL
from homeassistant.const import CONF_HOST
from homeassistant.const import CONF_PASSWORD
from homeassistant.const import CONF_USERNAME
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.data_entry_flow import _BaseFlowManagerView
import pytest
import voluptuous as vol

from custom_components.tplink_deco import config_flow
from custom_components.tplink_deco.const import CONF_CLIENT_POSTFIX
from custom_components.tplink_deco.const import CONF_CLIENT_PREFIX
from custom_components.tplink_deco.const import CONF_DECO_POSTFIX
from custom_components.tplink_deco.const import CONF_DECO_PREFIX
from custom_components.tplink_deco.const import CONF_DEVICE_LIST_INTERVAL
from custom_components.tplink_deco.const import CONF_ENABLE_NEW_CLIENT_TRACKERS
from custom_components.tplink_deco.const import CONF_EXPERIMENTAL_DHCP_RESERVATIONS
from custom_components.tplink_deco.const import CONF_MANUAL_UPLINKS
from custom_components.tplink_deco.const import CONF_SYSLOG_ENABLED
from custom_components.tplink_deco.const import CONF_SYSLOG_HOST
from custom_components.tplink_deco.const import CONF_TLS_FINGERPRINT
from custom_components.tplink_deco.const import CONF_VERIFY_SSL
from custom_components.tplink_deco.const import COORDINATOR_DECOS_KEY
from custom_components.tplink_deco.const import DOMAIN
from custom_components.tplink_deco.coordinator import TpLinkDeco
from custom_components.tplink_deco.coordinator import TpLinkDecoData


def _data(interval=30):
    return {
        CONF_HOST: "http://192.0.2.1",
        CONF_USERNAME: "admin",
        CONF_PASSWORD: "test-password",
        CONF_SCAN_INTERVAL: "30",
        CONF_DEVICE_LIST_INTERVAL: interval,
    }


def _flow(kind):
    entry = SimpleNamespace(entry_id="test-entry", data=_data())
    if kind == "user":
        flow = config_flow.TplinkDecoFlowHandler()
        flow.handler = DOMAIN
    else:
        flow = config_flow.TplinkDecoOptionsFlowHandler(entry)
        flow.handler = entry.entry_id
    flow.flow_id = "test-flow"
    flow.hass = MagicMock()
    flow.hass.config_entries.async_get_known_entry.return_value = entry
    flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})
    return flow, entry


async def _step(flow, kind, data=None):
    if data is None:
        return await flow.async_step_connection_https()
    return await flow._async_submit_connection(data)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
async def test_auto_tls_pin_is_displayed_before_any_login(kind):
    flow, entry = _flow(kind)
    if kind == "options":
        entry.data[CONF_TLS_FINGERPRINT] = "01" * 32
        flow._original_data = dict(entry.data)
    flow.hass.async_add_executor_job = AsyncMock(return_value="ab" * 32)
    candidate = {
        **_data(),
        CONF_HOST: "https://192.0.2.1",
        CONF_VERIFY_SSL: True,
        config_flow.FETCH_TLS_FINGERPRINT: True,
        config_flow.CONFIRM_TLS_FINGERPRINT: True,
    }
    with patch.object(
        config_flow, "_async_test_credentials", new_callable=AsyncMock, return_value={}
    ) as test:
        result = await _step(flow, kind, candidate)
        assert result["step_id"] == "tls_fingerprint"
        assert result["description_placeholders"] == {
            "host": "https://192.0.2.1",
            "fingerprint": ":".join(["AB"] * 32),
        }
        fields = {field["name"]: field for field in _serialize(result["data_schema"])}
        visible = {
            name: field["selector"]["constant"]["value"]
            for name, field in fields.items()
            if name.startswith("tls_review_")
        }
        assert visible["tls_review_host"] == "Deco HTTPS address: https://192.0.2.1"
        assert visible["tls_review_retrieved"] == "Retrieved SHA-256: " + "ab" * 32
        if kind == "options":
            assert visible["tls_review_saved"] == "Saved SHA-256: " + "01" * 32
            assert "will replace" in visible["tls_review_change"]
        else:
            assert visible["tls_review_saved"] == "Saved SHA-256: None"
            assert "will save" in visible["tls_review_change"]
        flow.hass.async_add_executor_job.assert_awaited_once_with(
            config_flow.read_https_fingerprint, "https://192.0.2.1"
        )
        test.assert_not_awaited()

        rejected = await flow.async_step_tls_fingerprint(
            {config_flow.TRUST_TLS_FINGERPRINT: False}
        )
        assert rejected["errors"] == {
            config_flow.TRUST_TLS_FINGERPRINT: "tls_fingerprint_not_confirmed"
        }
        test.assert_not_awaited()
        assert not flow.hass.config_entries.async_update_entry.called

        await flow.async_step_tls_fingerprint({config_flow.TRUST_TLS_FINGERPRINT: True})
        saved = test.await_args.args[1]
        assert saved[CONF_TLS_FINGERPRINT] == "ab" * 32
        assert saved[CONF_VERIFY_SSL] is False
        assert config_flow.FETCH_TLS_FINGERPRINT not in saved
        assert config_flow.CONFIRM_TLS_FINGERPRINT not in saved
        if kind == "options":
            await flow.async_step_save_settings()
            assert (
                flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
                == saved
            )
        else:
            assert flow._setup_data[CONF_TLS_FINGERPRINT] == saved[CONF_TLS_FINGERPRINT]
            flow.async_create_entry.assert_not_called()


@pytest.mark.asyncio
async def test_auto_tls_review_matches_the_stored_pin_not_the_input_field():
    flow, entry = _flow("options")
    entry.data[CONF_TLS_FINGERPRINT] = "ab" * 32
    flow._original_data = dict(entry.data)
    flow.hass.async_add_executor_job = AsyncMock(return_value="ab" * 32)
    result = await flow._async_submit_connection(
        {
            CONF_HOST: "https://192.0.2.1",
            CONF_TLS_FINGERPRINT: "01" * 32,
            config_flow.FETCH_TLS_FINGERPRINT: True,
        }
    )
    fields = {field["name"]: field for field in _serialize(result["data_schema"])}
    change = fields["tls_review_change"]["selector"]["constant"]["value"]
    assert "will keep the same pin" in change
    flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("host", "error"),
    [
        (
            "http://192.0.2.1",
            {"base": "tls_fingerprint_requires_https"},
        ),
        ("https://192.0.2.1", {"base": "tls_pin_handshake"}),
    ],
)
async def test_tls_enrollment_never_logs_in_when_discovery_fails(host, error):
    flow, _ = _flow("user")
    flow.hass.async_add_executor_job = AsyncMock(side_effect=OSError)
    with patch.object(
        config_flow, "_async_test_credentials", new_callable=AsyncMock
    ) as test:
        result = await flow._async_submit_connection(
            {**_data(), CONF_HOST: host, config_flow.FETCH_TLS_FINGERPRINT: True}
        )
    assert result["errors"] == error
    test.assert_not_awaited()
    if host.startswith("http:"):
        flow.hass.async_add_executor_job.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
async def test_tls_pin_requires_explicit_confirmation_before_login(kind):
    flow, _ = _flow(kind)
    candidate = {
        **_data(),
        CONF_HOST: "https://192.0.2.1",
        CONF_VERIFY_SSL: False,
        CONF_TLS_FINGERPRINT: ":".join(["AB"] * 32),
    }
    with patch.object(
        config_flow, "_async_test_credentials", new_callable=AsyncMock
    ) as test:
        await _step(flow, kind, dict(candidate))
        assert flow._connection_errors == {
            config_flow.CONFIRM_TLS_FINGERPRINT: "tls_fingerprint_not_confirmed"
        }
        test.assert_not_awaited()

        test.return_value = {}
        candidate[config_flow.CONFIRM_TLS_FINGERPRINT] = True
        await _step(flow, kind, candidate)
        saved = test.await_args.args[1]
        assert saved[CONF_TLS_FINGERPRINT] == "ab" * 32
        assert config_flow.CONFIRM_TLS_FINGERPRINT not in saved
        if kind == "options":
            await flow.async_step_save_settings()
            assert (
                flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
                == saved
            )
        else:
            assert flow._setup_data[CONF_TLS_FINGERPRINT] == saved[CONF_TLS_FINGERPRINT]
            flow.async_create_entry.assert_not_called()


@pytest.mark.asyncio
async def test_tls_pin_can_be_cleared_with_confirmation():
    flow, _ = _flow("options")
    flow._original_data.update(
        {
            CONF_HOST: "https://192.0.2.1",
            CONF_TLS_FINGERPRINT: "01" * 32,
            CONF_VERIFY_SSL: False,
        }
    )
    with patch.object(
        config_flow, "_async_test_credentials", new_callable=AsyncMock, return_value={}
    ) as test:
        await flow._async_submit_connection(
            {
                CONF_VERIFY_SSL: True,
                config_flow.REMOVE_TLS_FINGERPRINT: True,
                config_flow.CONFIRM_TLS_FINGERPRINT: True,
            }
        )
    await flow.async_step_save_settings()
    saved = test.await_args.args[1]
    assert saved[CONF_VERIFY_SSL] is True
    assert CONF_TLS_FINGERPRINT not in saved
    assert config_flow.REMOVE_TLS_FINGERPRINT not in saved


@pytest.mark.asyncio
async def test_failed_tls_pin_rotation_does_not_save_unverified_pin():
    flow, entry = _flow("options")
    entry.data.update(
        {
            CONF_HOST: "https://192.0.2.1",
            CONF_TLS_FINGERPRINT: "01" * 32,
            CONF_VERIFY_SSL: False,
        }
    )
    flow._original_data = dict(entry.data)
    with patch.object(
        config_flow,
        "async_create_and_refresh_coordinators",
        new_callable=AsyncMock,
        side_effect=config_flow.DecoTlsPinError("tls_pin_mismatch"),
    ) as refresh:
        result = await flow._async_submit_connection(
            {
                CONF_TLS_FINGERPRINT: "02" * 32,
                config_flow.CONFIRM_TLS_FINGERPRINT: True,
            }
        )
    assert refresh.await_args.args[1][CONF_TLS_FINGERPRINT] == "02" * 32
    assert result["errors"] == {"base": "tls_pin_mismatch"}
    assert entry.data[CONF_TLS_FINGERPRINT] == "01" * 32
    flow.hass.config_entries.async_update_entry.assert_not_called()


def _serialize(schema):
    # Exercise HA's actual HTTP conversion, including its version-specific serializer.
    view = _BaseFlowManagerView(MagicMock())
    result = view._prepare_result_json(
        {"type": FlowResultType.FORM, "data_schema": schema}
    )
    json.dumps(result)
    return result["data_schema"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
async def test_wiki_links_are_supplied_as_description_placeholders(kind):
    flow, _ = _flow(kind)
    if kind == "user":
        flow._setup_data = _data()
        steps = (
            "user",
            "connection_http",
            "connection_https",
            "connection_manual",
            "setup_polling",
            "setup_polling_advanced",
        )
    else:
        steps = (
            "connection",
            "connection_http",
            "connection_https",
            "connection_manual",
            "polling",
            "client_settings",
            "clients",
            "naming",
            "wifi",
            "wifi_details",
            "led_setup_required",
            "mesh",
            "updates_and_logs",
            "logs",
            "log_details",
        )
    category = "config" if kind == "user" else "options"
    translation_root = Path(config_flow.__file__).parent
    translations = [
        translation_root / "strings.json",
        *sorted((translation_root / "translations").glob("*.json")),
    ]
    for step in steps:
        if step == "connection_manual":
            form = await flow.async_step_connection_https(
                {
                    **_data(),
                    CONF_HOST: "https://192.0.2.1",
                    config_flow.TLS_MODE: "manual",
                }
            )
        else:
            form = await getattr(flow, f"async_step_{step}")()
        assert form["step_id"] == step
        placeholders = form["description_placeholders"]
        assert placeholders["wiki_url"].startswith(config_flow.WIKI_ROOT)
        for translation_file in translations:
            data = json.loads(translation_file.read_text(encoding="utf-8"))
            description = data[category]["step"][step]["description"]
            assert "]({wiki_url})" in description
            assert config_flow.WIKI_ROOT not in description
            assert f"]({placeholders['wiki_url']})" in description.format_map(
                placeholders
            )


@pytest.mark.parametrize("interval", [0, 5, 10, 11, 30, 3600])
def test_full_schema_is_serializable(interval):
    schema = vol.Schema(config_flow._get_schema(_data(interval)))

    fields = _serialize(schema)

    field = next(item for item in fields if item["name"] == CONF_DEVICE_LIST_INTERVAL)
    assert field["default"] == interval


def test_old_disjoint_interval_schema_reproduces_serialization_error():
    legacy_serializer = pytest.importorskip(
        "voluptuous_serialize",
        reason="Only older HA versions use the legacy serializer",
    )
    schema = vol.Schema(
        {
            vol.Required(CONF_DEVICE_LIST_INTERVAL): vol.All(
                vol.Coerce(int), vol.Any(0, vol.Range(min=10))
            )
        }
    )

    with pytest.raises(ValueError, match="Unable to convert schema"):
        legacy_serializer.convert(schema)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
async def test_initial_flow_form_is_serializable(kind):
    flow, _entry = _flow(kind)

    result = await _step(flow, kind)

    assert result["type"] == "form"
    assert not result["errors"]
    _serialize(result["data_schema"])
    assert {field["name"] for field in _serialize(result["data_schema"])}.isdisjoint(
        {CONF_SCAN_INTERVAL, CONF_SYSLOG_HOST, CONF_ENABLE_NEW_CLIENT_TRACKERS}
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
async def test_http_and_https_show_separate_connection_forms(kind):
    flow, entry = _flow(kind)
    if kind == "options":
        entry.data[CONF_HOST] = "https://192.0.2.1"
        entry.data[CONF_TLS_FINGERPRINT] = "ab" * 32
        await flow.async_step_init()
        menu = await flow.async_step_connection()
    else:
        menu = await flow.async_step_user()
    assert list(menu["menu_options"]) == ["connection_https", "connection_http"]

    http = await flow.async_step_connection_http()
    fields = {item["name"] for item in _serialize(http["data_schema"])}
    assert fields == {CONF_HOST, CONF_USERNAME, CONF_PASSWORD}
    if kind == "options":
        assert http["data_schema"]({})[CONF_HOST] == ""
        assert (
            menu["description_placeholders"]["current_method"]
            == "HTTPS with a fingerprint"
        )
        assert (
            menu["description_placeholders"]["http_action"] == "Switch to legacy HTTP"
        )
        assert menu["menu_options"]["connection_http"] == "Switch to legacy HTTP"
        assert (
            "Het opgeslagen adres gebruikt {current_protocol}.".format_map(
                menu["description_placeholders"]
            )
            == "Het opgeslagen adres gebruikt HTTPS with a fingerprint."
        )
    https = await flow.async_step_connection_https()
    fields = {item["name"]: item for item in _serialize(https["data_schema"])}
    assert fields[config_flow.TLS_MODE]["default"] == (
        "keep" if kind == "options" else "standard"
    )
    assert config_flow.FETCH_TLS_FINGERPRINT not in fields
    with patch.object(config_flow, "_async_test_credentials", AsyncMock()) as check:
        denied = await flow.async_step_connection_https(_data())
        assert denied["errors"] == {CONF_HOST: "connection_requires_https"}
        check.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_unverified_https_requires_confirmation_before_login():
    flow, _ = _flow("user")
    form = await flow.async_step_connection_https()
    values = form["data_schema"](
        {key: _data()[key] for key in config_flow.ADDRESS_FIELDS}
        | {CONF_HOST: "https://192.0.2.1"}
    )
    assert values[config_flow.TLS_MODE] == "standard"

    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ) as check:
        form = await flow.async_step_connection_https(
            values | {config_flow.TLS_MODE: "unverified"}
        )
        assert form["step_id"] == "connection_unverified"
        assert form["data_schema"]({})[config_flow.CONFIRM_UNVERIFIED_HTTPS] is False
        denied = await flow.async_step_connection_unverified(
            {config_flow.CONFIRM_UNVERIFIED_HTTPS: False}
        )
        assert denied["errors"] == {
            config_flow.CONFIRM_UNVERIFIED_HTTPS: "unverified_https_not_confirmed"
        }
        check.assert_not_awaited()
        result = await flow.async_step_connection_unverified(
            {config_flow.CONFIRM_UNVERIFIED_HTTPS: True}
        )

    assert result["step_id"] == "setup_polling"
    assert check.await_args.args[1][CONF_VERIFY_SSL] is False
    assert CONF_TLS_FINGERPRINT not in flow._setup_data
    assert config_flow.CONFIRM_UNVERIFIED_HTTPS not in flow._setup_data


@pytest.mark.asyncio
@pytest.mark.parametrize("save", [False, True])
async def test_unverified_https_only_removes_saved_pin_on_save(save):
    flow, entry = _flow("options")
    entry.data.update(
        {
            CONF_HOST: "https://192.0.2.1",
            CONF_TLS_FINGERPRINT: "ab" * 32,
            CONF_VERIFY_SSL: False,
        }
    )
    await flow.async_step_init()
    form = await flow.async_step_connection_https()
    values = form["data_schema"](
        {key: entry.data[key] for key in config_flow.ADDRESS_FIELDS}
        | {config_flow.TLS_MODE: "unverified"}
    )
    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ) as check:
        confirmation = await flow.async_step_connection_https(values)
        assert confirmation["step_id"] == "connection_unverified"
        check.assert_not_awaited()
        assert entry.data[CONF_TLS_FINGERPRINT] == "ab" * 32
        review = await flow.async_step_connection_unverified(
            {config_flow.CONFIRM_UNVERIFIED_HTTPS: True}
        )

    assert review["step_id"] == "review_connection"
    assert review["description_placeholders"]["pin_change"] == (
        "The stored fingerprint will be removed."
    )
    assert check.await_args.args[1][CONF_VERIFY_SSL] is False
    assert CONF_TLS_FINGERPRINT not in check.await_args.args[1]
    flow.hass.config_entries.async_update_entry.assert_not_called()
    if save:
        await flow.async_step_save_settings()
        saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
        assert CONF_TLS_FINGERPRINT not in saved
        assert saved[CONF_VERIFY_SSL] is False
        assert config_flow.CONFIRM_UNVERIFIED_HTTPS not in saved
    else:
        await flow.async_step_back_to_settings()
        assert entry.data[CONF_TLS_FINGERPRINT] == "ab" * 32
        flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_switch_from_pinned_https_to_http_requires_confirmation_and_save():
    flow, entry = _flow("options")
    entry.data.update(
        {
            CONF_HOST: "https://192.0.2.1",
            CONF_TLS_FINGERPRINT: "ab" * 32,
            CONF_VERIFY_SSL: False,
        }
    )
    await flow.async_step_init()
    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ) as check:
        result = await flow.async_step_connection_http(_data())
        assert result["step_id"] == "connection_remove_pin"
        result = await flow.async_step_connection_remove_pin(
            {config_flow.CONFIRM_TLS_FINGERPRINT: False}
        )
        assert result["step_id"] == "connection_remove_pin"
        check.assert_not_awaited()
        result = await flow.async_step_connection_remove_pin(
            {config_flow.CONFIRM_TLS_FINGERPRINT: True}
        )
    assert result["step_id"] == "review_connection"
    assert result["description_placeholders"] == {
        "old_method": "HTTPS with a fingerprint",
        "new_method": "HTTP (legacy)",
        "pin_change": "The stored fingerprint will be removed.",
    }
    assert check.await_args.args[1][CONF_HOST].startswith("http://")
    assert CONF_TLS_FINGERPRINT not in check.await_args.args[1]
    flow.hass.config_entries.async_update_entry.assert_not_called()
    await flow.async_step_save_settings()
    assert (
        CONF_TLS_FINGERPRINT
        not in flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    )


@pytest.mark.asyncio
async def test_unchanged_pinned_connection_displays_no_save_button():
    flow, entry = _flow("options")
    entry.data.update(
        {
            CONF_HOST: "https://192.0.2.1",
            CONF_TLS_FINGERPRINT: "ab" * 32,
            CONF_VERIFY_SSL: False,
        }
    )
    await flow.async_step_init()
    with patch.object(config_flow, "_async_test_credentials", AsyncMock()) as check:
        result = await flow.async_step_connection_https(
            _data() | {CONF_HOST: entry.data[CONF_HOST], config_flow.TLS_MODE: "keep"}
        )
    assert result["step_id"] == "connection_unchanged"
    assert result["menu_options"] == ["back_to_settings"]
    assert (
        result["description_placeholders"]["pin_change"]
        == "The stored fingerprint stays the same."
    )
    check.assert_not_awaited()
    flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_stale_connection_review_does_not_replace_a_newly_saved_pin():
    flow, entry = _flow("options")
    entry.data.update(
        {
            CONF_HOST: "https://192.0.2.1",
            CONF_TLS_FINGERPRINT: "ab" * 32,
            CONF_VERIFY_SSL: False,
        }
    )
    await flow.async_step_init()
    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ):
        review = await flow._async_submit_connection({CONF_PASSWORD: "new-password"})
    assert review["step_id"] == "review_connection"
    entry.data[CONF_TLS_FINGERPRINT] = "cd" * 32

    result = await flow.async_step_save_settings()
    assert result["step_id"] == "init"
    assert entry.data[CONF_TLS_FINGERPRINT] == "cd" * 32
    flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
async def test_enable_new_client_trackers_defaults_off_and_can_be_saved(kind):
    flow, _entry = _flow(kind)
    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ):
        if kind == "user":
            await flow.async_step_connection_http(_data())
        form = (
            flow.async_step_setup_polling if kind == "user" else flow.async_step_clients
        )
        schema = (await form())["data_schema"]
        assert schema({})[CONF_ENABLE_NEW_CLIENT_TRACKERS] is False
        result = await form(schema({CONF_ENABLE_NEW_CLIENT_TRACKERS: True}))
        if kind == "user":
            assert result["step_id"] == "setup_finish"
            result = await flow.async_step_setup_finish({})
        else:
            result = await flow.async_step_save_settings()

    assert result["type"] == "create_entry"
    save = (
        flow.async_create_entry
        if kind == "user"
        else flow.hass.config_entries.async_update_entry
    )
    saved = save.call_args.kwargs["data"]
    assert saved[CONF_ENABLE_NEW_CLIENT_TRACKERS] is True
    assert (
        vol.Schema(config_flow._get_schema(saved))(_data())[
            CONF_ENABLE_NEW_CLIENT_TRACKERS
        ]
        is True
    )


async def _polling_step(flow, kind, data):
    if kind == "options":
        return await flow.async_step_polling(data)
    if flow._setup_data is None:
        await flow.async_step_connection_http(_data())
    return await flow.async_step_setup_polling_advanced(data)


@pytest.mark.asyncio
async def test_manual_pin_can_be_selected_in_the_setup_wizard():
    flow, _ = _flow("user")
    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ) as check:
        result = await flow.async_step_connection_https(
            _data() | {CONF_HOST: "https://192.0.2.1", config_flow.TLS_MODE: "manual"}
        )
        assert result["step_id"] == "connection_manual"
        check.assert_not_awaited()
        denied = await flow.async_step_connection_manual({})
        assert denied["errors"][CONF_TLS_FINGERPRINT] == "invalid_tls_fingerprint"
        result = await flow.async_step_connection_manual(
            {
                CONF_TLS_FINGERPRINT: "ab" * 32,
                config_flow.CONFIRM_TLS_FINGERPRINT: True,
            }
        )
        assert result["step_id"] == "setup_polling"
        assert check.await_args.args[1][CONF_VERIFY_SSL] is False
        assert check.await_args.args[1][CONF_TLS_FINGERPRINT] == "ab" * 32


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
@pytest.mark.parametrize("interval", range(1, 10))
async def test_short_interval_returns_field_error_without_router_access(kind, interval):
    flow, entry = _flow(kind)
    submitted = vol.Schema(config_flow._get_schema({}))(_data(interval))

    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ) as check:
        result = await _polling_step(flow, kind, submitted)

    assert result["type"] == "form"
    assert result["errors"] == {
        CONF_DEVICE_LIST_INTERVAL: "invalid_device_list_interval"
    }
    assert check.await_count == (1 if kind == "user" else 0)
    flow.async_create_entry.assert_not_called()
    flow.hass.config_entries.async_update_entry.assert_not_called()
    assert entry.data[CONF_DEVICE_LIST_INTERVAL] == 30
    fields = _serialize(result["data_schema"])
    field = next(item for item in fields if item["name"] == CONF_DEVICE_LIST_INTERVAL)
    assert field["default"] == interval


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
@pytest.mark.parametrize("interval", [0, 10, 11, 30, 60, 120, 3600, "0", "10", "33"])
async def test_valid_intervals_are_saved_without_clamping(kind, interval):
    flow, _entry = _flow(kind)
    submitted = vol.Schema(config_flow._get_schema({}))(_data(interval))

    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ):
        result = await _polling_step(flow, kind, submitted)
        if kind == "user":
            assert result["step_id"] == "setup_finish"
            result = await flow.async_step_setup_finish({})
        else:
            result = await flow.async_step_save_settings()

    assert result["type"] == "create_entry"
    if kind == "user":
        saved = flow.async_create_entry.call_args.kwargs["data"]
    else:
        saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved[CONF_DEVICE_LIST_INTERVAL] == int(interval)
    assert isinstance(saved[CONF_DEVICE_LIST_INTERVAL], int)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user", "options"])
async def test_correcting_invalid_interval_finishes_flow(kind):
    flow, _entry = _flow(kind)

    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ) as check:
        invalid = await _polling_step(flow, kind, _data(5))
        valid = await _polling_step(flow, kind, _data(10))
        assert check.await_count == (1 if kind == "user" else 0)
        if kind == "user":
            valid = await flow.async_step_setup_finish({})
        else:
            valid = await flow.async_step_save_settings()

    assert invalid["type"] == "form"
    assert valid["type"] == "create_entry"


@pytest.mark.asyncio
async def test_syslog_fields_and_validation_are_separate_from_polling():
    flow, _entry = _flow("options")

    with patch.object(config_flow, "_async_test_credentials", AsyncMock()) as check:
        initial = await flow.async_step_logs()
        fields = {item["name"] for item in _serialize(initial["data_schema"])}
        assert CONF_SYSLOG_HOST not in fields
        result = await flow.async_step_logs({CONF_SYSLOG_ENABLED: True})
        assert result["step_id"] == "log_details"
        result = await flow.async_step_log_details({CONF_SYSLOG_HOST: ""})

    assert result["errors"] == {
        CONF_SYSLOG_HOST: "syslog_host_required",
    }
    check.assert_not_awaited()
    flow.hass.config_entries.async_update_entry.assert_not_called()


@pytest.mark.asyncio
async def test_settings_menu_back_and_save_keep_unrelated_entry_values():
    flow, entry = _flow("options")
    entry.data[CONF_TLS_FINGERPRINT] = "ab" * 32
    result = await flow.async_step_init()
    assert list(result["menu_options"]) == [
        "connection",
        "wifi",
        "led",
        "client_settings",
        "mesh",
        "updates_and_logs",
    ]
    await flow.async_step_logs({CONF_SYSLOG_ENABLED: True})
    result = await flow.async_step_log_details({CONF_SYSLOG_HOST: "192.0.2.20"})
    assert result["step_id"] == "review"
    assert list(result["menu_options"]) == ["save_settings", "back_to_settings"]
    flow.hass.config_entries.async_update_entry.assert_not_called()
    result = await flow.async_step_back_to_settings()
    assert result["type"] == "menu"
    flow.hass.config_entries.async_update_entry.assert_not_called()
    entry.data[CONF_SYSLOG_HOST] = "192.0.2.10"
    await flow.async_step_clients({CONF_ENABLE_NEW_CLIENT_TRACKERS: True})
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved[CONF_SYSLOG_HOST] == "192.0.2.10"
    assert saved[CONF_TLS_FINGERPRINT] == "ab" * 32
    assert saved[CONF_ENABLE_NEW_CLIENT_TRACKERS] is True


@pytest.mark.asyncio
async def test_led_settings_use_existing_wifi_enrollment_without_changing_it():
    flow, entry = _flow("options")
    toggle = config_flow.CONF_EXPERIMENTAL_LED_STATUS
    wifi = config_flow.CONF_EXPERIMENTAL_WIFI_OPTIMIZATION
    email = config_flow.CONF_WIFI_OPTIMIZATION_EMAIL
    fingerprint = config_flow.CONF_WIFI_OPTIMIZATION_FINGERPRINT
    await flow.async_step_init()
    setup = await flow.async_step_led({toggle: True})
    assert setup["step_id"] == "led_setup_required"
    assert setup["menu_options"] == ["wifi", "back_to_settings"]
    flow.hass.config_entries.async_update_entry.assert_not_called()

    entry.data.update({wifi: True, email: "owner@example.test", fingerprint: "ab" * 32})
    await flow.async_step_init()
    led = await flow.async_step_led()
    assert led["step_id"] == "led"
    assert led["description_placeholders"]["wiki_url"].endswith("#deco-leds")
    assert led["data_schema"]({}) == {toggle: False}
    assert toggle not in (await flow.async_step_wifi())["data_schema"]({})
    await flow.async_step_led({toggle: True})
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved == entry.data | {toggle: True}


@pytest.mark.asyncio
async def test_led_can_be_disabled_after_wifi_setup_is_turned_off():
    flow, entry = _flow("options")
    toggle = config_flow.CONF_EXPERIMENTAL_LED_STATUS
    entry.data[toggle] = True
    await flow.async_step_init()
    result = await flow.async_step_led({toggle: False})
    assert result["step_id"] == "review"
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved == entry.data | {toggle: False}


@pytest.mark.asyncio
async def test_client_settings_and_naming_save_independently():
    flow, entry = _flow("options")
    prefix = config_flow.CONF_CLIENT_PREFIX
    entry.data[prefix] = "Existing"
    await flow.async_step_init()
    menu = await flow.async_step_client_settings()
    assert menu["menu_options"] == ["clients", "naming", "back_to_settings"]
    await flow.async_step_clients({CONF_ENABLE_NEW_CLIENT_TRACKERS: True})
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved[prefix] == "Existing"
    entry.data = saved
    await flow.async_step_init()
    assert prefix not in (await flow.async_step_clients())["data_schema"]({})
    assert set((await flow.async_step_naming())["data_schema"]({})) <= set(
        config_flow.CLIENT_NAMES
    )
    await flow.async_step_naming({})
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved[prefix] == ""
    assert saved[CONF_ENABLE_NEW_CLIENT_TRACKERS] is True


def _topology_snapshot():
    main = TpLinkDeco("main")
    main.update(
        {"role": "master", "group_status": "connected", "nickname": "living_room"}
    )
    hall = TpLinkDeco("hall")
    hall.update(
        {
            "group_status": "connected",
            "nickname": "hallway",
            "connection_type": ["wired"],
        }
    )
    return TpLinkDecoData(main, {"main": main, "hall": hall})


@pytest.mark.asyncio
async def test_experimental_dhcp_writes_are_off_until_saved():
    flow, entry = _flow("options")
    form = await flow.async_step_clients()
    schema = form["data_schema"]
    assert schema({})[CONF_EXPERIMENTAL_DHCP_RESERVATIONS] is False
    await flow.async_step_clients(schema({CONF_EXPERIMENTAL_DHCP_RESERVATIONS: True}))
    flow.hass.config_entries.async_update_entry.assert_not_called()
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved[CONF_EXPERIMENTAL_DHCP_RESERVATIONS] is True
    assert saved[CONF_HOST] == entry.data[CONF_HOST]


@pytest.mark.asyncio
async def test_setup_topology_offers_optional_wired_fallback():
    flow, _ = _flow("user")

    async def test_credentials(hass, data, *, topology_snapshot):
        topology_snapshot.append(_topology_snapshot())
        return {}

    with patch.object(config_flow, "_async_test_credentials", test_credentials):
        await flow.async_step_connection_http(_data())
    menu = await flow.async_step_setup_polling({CONF_SCAN_INTERVAL: "30"})
    assert menu["menu_options"] == ["setup_finish", "topology"]
    await flow.async_step_setup_finish({})
    assert CONF_MANUAL_UPLINKS not in flow.async_create_entry.call_args.kwargs["data"]
    form = await flow.async_step_topology()
    with pytest.raises(vol.Invalid):
        form["data_schema"]({"uplink_satellite": "main"})
    field = await flow.async_step_topology({"uplink_satellite": "hall"})
    assert field["step_id"] == "topology_parent"
    assert field["description_placeholders"] == {"satellite": "Hallway"}
    assert field["data_schema"]({"uplink_parent": "main"}) == {"uplink_parent": "main"}
    menu = await flow.async_step_topology_parent({"uplink_parent": "main"})
    assert menu["step_id"] == "setup_topology"
    await flow.async_step_setup_finish({})
    saved = flow.async_create_entry.call_args.kwargs["data"]
    assert saved[CONF_MANUAL_UPLINKS] == {"hall": "main"}


@pytest.mark.asyncio
async def test_options_topology_can_remove_fallback_without_touching_other_settings():
    flow, entry = _flow("options")
    entry.data[CONF_MANUAL_UPLINKS] = {"hall": "main"}
    flow.hass.data = {
        DOMAIN: {
            entry.entry_id: {
                COORDINATOR_DECOS_KEY: SimpleNamespace(data=_topology_snapshot())
            }
        }
    }
    await flow.async_step_init()
    await flow.async_step_topology({"uplink_satellite": "hall"})
    invalid = await flow.async_step_topology_parent({"uplink_parent": "other-mesh"})
    assert invalid["errors"] == {"base": "invalid_topology_uplink"}
    review = await flow.async_step_topology_parent(
        {"uplink_parent": "main", "forget_uplink": True}
    )
    assert review["step_id"] == "review"
    flow.hass.config_entries.async_update_entry.assert_not_called()
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved[CONF_MANUAL_UPLINKS] == {}
    assert saved[CONF_HOST] == entry.data[CONF_HOST]


@pytest.mark.asyncio
async def test_options_topology_has_no_candidates_without_a_loaded_mesh():
    flow, _ = _flow("options")
    flow.hass.data = {}
    result = await flow.async_step_topology()
    assert result["step_id"] == "topology_unavailable"
    assert (await flow.async_step_topology_unavailable({}))["step_id"] == "init"


@pytest.mark.asyncio
async def test_satellite_performance_options_require_a_pin_and_save_only_on_review():
    flow, entry = _flow("options")
    mesh = _topology_snapshot()
    mesh.master_deco.ip_address = "192.168.1.1"
    mesh.decos["hall"].ip_address = "192.168.1.2"
    flow.hass.data = {
        DOMAIN: {entry.entry_id: {COORDINATOR_DECOS_KEY: SimpleNamespace(data=mesh)}}
    }
    await flow.async_step_init()
    form = await flow.async_step_satellite_performance_manual(
        {"performance_satellite": "main"}
    )
    assert form["step_id"] == "satellite_performance_manual"
    form = await flow.async_step_satellite_performance_manual(
        {"performance_satellite": "hall"}
    )
    assert form["step_id"] == "satellite_performance_pin"
    invalid = await flow.async_step_satellite_performance_pin({})
    assert invalid["errors"] == {"satellite_tls_fingerprint": "invalid_tls_fingerprint"}
    review = await flow.async_step_satellite_performance_pin(
        {"satellite_tls_fingerprint": "AB" * 32}
    )
    assert review["step_id"] == "review"
    flow.hass.config_entries.async_update_entry.assert_not_called()
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved == entry.data | {"satellite_performance": {"hall": "ab" * 32}}


@pytest.mark.asyncio
@pytest.mark.parametrize("scenario", ["confirm", "moved", "failed"])
async def test_satellite_performance_discovery_never_saves_without_review(scenario):
    flow, entry = _flow("options")
    entry.data["satellite_performance"] = {"hall": "aa" * 32}
    mesh = _topology_snapshot()
    mesh.master_deco.ip_address = "192.168.1.1"
    mesh.decos["hall"].ip_address = "192.168.1.2"
    wifi = mesh.decos["wifi"] = TpLinkDeco("wifi")
    wifi.ip_address = "192.168.1.3"
    flow.hass.data = {
        DOMAIN: {entry.entry_id: {COORDINATOR_DECOS_KEY: SimpleNamespace(data=mesh)}}
    }

    async def read_only(_, host):
        if host == "https://192.168.1.3" and scenario == "failed":
            raise OSError
        return "bb" * 32 if host == "https://192.168.1.2" else "cc" * 32

    flow.hass.async_add_executor_job = AsyncMock(side_effect=read_only)
    await flow.async_step_init()
    result = await flow.async_step_satellite_performance_fetch(
        {"performance_satellites": ["hall", "wifi"]}
    )
    assert {
        call.args[1] for call in flow.hass.async_add_executor_job.await_args_list
    } == {"https://192.168.1.2", "https://192.168.1.3"}
    assert flow.data["satellite_performance"] == {"hall": "aa" * 32}
    if scenario == "failed":
        assert result["errors"] == {"base": "tls_pin_handshake"}
        flow.hass.config_entries.async_update_entry.assert_not_called()
        return
    assert result["step_id"] == "satellite_performance_trust"
    if scenario == "moved":
        mesh.decos["hall"].ip_address = "192.168.1.4"
    not_confirmed = await flow.async_step_satellite_performance_trust(
        {"trust_tls_fingerprint": False}
    )
    if scenario == "moved":
        assert not_confirmed["step_id"] == "satellite_performance_fetch"
        flow.hass.config_entries.async_update_entry.assert_not_called()
        return
    assert not_confirmed["errors"] == {
        "trust_tls_fingerprint": "tls_fingerprint_not_confirmed"
    }
    review = await flow.async_step_satellite_performance_trust(
        {"trust_tls_fingerprint": True}
    )
    assert review["step_id"] == "review"
    flow.hass.config_entries.async_update_entry.assert_not_called()
    await flow.async_step_save_settings()
    saved = flow.hass.config_entries.async_update_entry.call_args.kwargs["data"]
    assert saved["satellite_performance"] == {"hall": "bb" * 32, "wifi": "cc" * 32}


@pytest.mark.asyncio
async def test_reauth_keeps_name_and_syslog_settings():
    flow, entry = _flow("user")
    entry.data.update(
        {
            CONF_CLIENT_PREFIX: "Wi-Fi",
            CONF_CLIENT_POSTFIX: "Client",
            CONF_DECO_PREFIX: "Mesh",
            CONF_DECO_POSTFIX: "Deco",
            CONF_SYSLOG_ENABLED: True,
            CONF_SYSLOG_HOST: "192.0.2.10",
        }
    )
    expected = entry.data | {CONF_PASSWORD: "new-password"}
    flow.reauth_entry = entry
    flow.hass.config_entries.async_reload = AsyncMock()
    flow.async_abort = MagicMock(return_value={"type": "abort"})

    with patch.object(
        config_flow, "_async_test_credentials", AsyncMock(return_value={})
    ) as check:
        result = await flow.async_step_reauth_confirm(
            {CONF_USERNAME: "admin", CONF_PASSWORD: "new-password"}
        )

    assert result == {"type": "abort"}
    check.assert_awaited_once_with(flow.hass, expected)
    flow.hass.config_entries.async_update_entry.assert_called_once_with(
        entry, data=expected
    )


def test_schema_rejects_negative_interval():
    schema = vol.Schema(config_flow._get_schema({}))

    with pytest.raises(vol.Invalid):
        schema(_data(-1))
