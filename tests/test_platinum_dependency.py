"""Platinum rules async-dependency and inject-websession (issue #79).

The library does all its I/O with ``await`` on an HTTP client we hand it, and
that client is the shared one Home Assistant owns.
"""

from __future__ import annotations

import inspect
from unittest.mock import patch

import iotawattpy.connection
import iotawattpy.iotawatt
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import config_flow, coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import httpx_client


async def test_the_library_uses_home_assistants_shared_client(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """Setup gives the library Home Assistant's shared client, not its own."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: fake_iotawatt.host})
    entry.add_to_hass(hass)
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    shared = httpx_client.get_async_client(hass)
    assert entry.runtime_data.api._connection._websession is shared


async def test_the_setup_form_check_uses_the_shared_client(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """The connection test in the config flow uses the shared client too."""
    seen: list[object] = []
    real = iotawattpy.connection.Connection.__init__

    def spy(self, websession, host):
        seen.append(websession)
        real(self, websession, host)

    with patch.object(iotawattpy.connection.Connection, "__init__", spy):
        errors, mac = await config_flow.read_device(
            hass, {CONF_HOST: fake_iotawatt.host}
        )

    assert errors == {}
    assert mac
    assert seen == [httpx_client.get_async_client(hass)]


def test_every_request_the_library_makes_is_a_coroutine() -> None:
    """Methods that touch the network are ``async def``, so nothing blocks."""
    network = {
        iotawattpy.connection.Connection: ["get"],
        iotawattpy.iotawatt.Iotawatt: [
            "connect",
            "update",
            "_getInputsandOutputs",
            "_refreshSensors",
            "_getDataLogStart",
            "_getQueryShowSeries",
            "_getQuerySelectSeriesCurrent",
            "_getQuerySelectSeriesIntegrate",
        ],
    }
    for cls, names in network.items():
        for name in names:
            assert inspect.iscoroutinefunction(getattr(cls, name)), (cls, name)
