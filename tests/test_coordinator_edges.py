"""Tests for the coordinator's less common failure paths."""

from typing import Any
from unittest.mock import patch

import httpx2
from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant

MAC = "AABBCCDDEEFF"
HOST = "iotawatt.local"


def _unauthorized() -> httpx2.HTTPStatusError:
    request = httpx2.Request("GET", f"http://{HOST}/query")
    return httpx2.HTTPStatusError(
        "401", request=request, response=httpx2.Response(401, request=request)
    )


class _Device:
    """Stands in for the library; each failure list is used up one by one."""

    def __init__(self) -> None:
        self.connect_results: list[Any] = []  # bool, or an exception to raise
        self.update_errors: list[Exception | None] = []
        self.sensors = {
            "input_3": Sensor(
                "3", "heat_pump", None, "Input", "Watts", 100.0, None, MAC
            ),
        }

    def api(self) -> type:
        device = self

        class FakeApi:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def connect(self) -> bool:
                result = (
                    device.connect_results.pop(0) if device.connect_results else True
                )
                if isinstance(result, Exception):
                    raise result
                return result

            async def update(self, lastUpdate=None) -> None:
                if device.update_errors and (error := device.update_errors.pop(0)):
                    raise error

            def getSensors(self) -> dict[str, Any]:
                return {"sensors": device.sensors}

        return FakeApi


@pytest.fixture(autouse=True)
def no_retry_delay():
    """Do not wait between the two tries in tests."""
    with patch("custom_components.iotawatt.coordinator.RETRY_DELAY", 0):
        yield


@pytest.fixture
def device():
    """Patch the library in the coordinator."""
    device = _Device()
    with patch("custom_components.iotawatt.coordinator.Iotawatt", device.api()):
        yield device


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title=HOST, data={"host": HOST})
    entry.add_to_hass(hass)
    return entry


async def _start(hass: HomeAssistant) -> MockConfigEntry:
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _reauth_flows(hass: HomeAssistant) -> list[dict[str, Any]]:
    return [
        flow
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


async def test_connection_failure_at_startup_is_retried_later(
    hass: HomeAssistant, device: _Device
) -> None:
    """If the first login cannot reach the device, setup waits and tries again."""
    device.connect_results = [httpx2.ConnectTimeout("timed out")]
    entry = _entry(hass)

    assert not await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert not _reauth_flows(hass)


async def test_unreachable_while_rechecking_the_password_fails_the_poll(
    hass: HomeAssistant, device: _Device
) -> None:
    """A rejection followed by an unreachable device is a failed poll, not reauth."""
    entry = await _start(hass)

    device.update_errors = [_unauthorized(), _unauthorized()]
    device.connect_results = [httpx2.ConnectTimeout("timed out")]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert not entry.runtime_data.last_update_success
    assert not _reauth_flows(hass)
