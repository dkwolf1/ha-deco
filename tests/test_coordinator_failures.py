"""Tests for how Home Assistant reports connection failures during polling."""

import logging
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest

from custom_components.tplink_deco.coordinator import TpLinkDeco
from custom_components.tplink_deco.coordinator import TpLinkDecoData
from custom_components.tplink_deco.coordinator import TplinkDecoClientUpdateCoordinator
from custom_components.tplink_deco.coordinator import TplinkDecoUpdateCoordinator
from custom_components.tplink_deco.exceptions import TimeoutException
from custom_components.tplink_deco.exceptions import TransientConnectionException


def _coordinators(api):
    deco = TpLinkDeco("main")
    decos = TplinkDecoUpdateCoordinator(
        MagicMock(), api, None, data=TpLinkDecoData(deco, {deco.mac: deco})
    )
    return decos, TplinkDecoClientUpdateCoordinator(MagicMock(), api, None, decos, 180)


@pytest.mark.asyncio
@pytest.mark.parametrize("index", [0, 1], ids=["decos", "clients"])
@pytest.mark.parametrize(
    "error",
    [TimeoutException(), TransientConnectionException("dropped")],
    ids=["timeout", "dropped"],
)
async def test_repeated_failures_are_logged_once_without_traceback(
    index, error, caplog
):
    """An unreachable Deco must not add a traceback to the log on every poll."""
    api = MagicMock()
    api.async_list_devices = AsyncMock(side_effect=error)
    api.async_list_clients = AsyncMock(side_effect=error)
    coordinator = _coordinators(api)[index]

    for _ in range(3):
        await coordinator.async_refresh()

    errors = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert len(errors) == 1
    assert coordinator.name in errors[0].getMessage()
    assert errors[0].exc_info is None
    assert coordinator.last_update_success is False
    assert coordinator.health.last_error == type(error).__name__
