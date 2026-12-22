"""Tests for waiting longer between polls while the IoTaWatt keeps failing."""

from datetime import timedelta
from typing import Any
from unittest.mock import patch

import httpx2
from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.core import HomeAssistant

from .log_check import EXPECT_UNREACHABLE

MAC = "AABBCCDDEEFF"


class _Device:
    """Stands in for the library; fails every update while ``down`` is set."""

    def __init__(self) -> None:
        self.sensors = {
            "input_3": Sensor(
                "3", "heat_pump", None, "Input", "Watts", 100.0, None, MAC
            ),
        }
        self.down = False

    def api(self) -> type:
        device = self

        class FakeApi:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def connect(self) -> bool:
                return True

            async def update(self, lastUpdate=None) -> None:
                if device.down:
                    raise httpx2.ConnectTimeout("timed out")

            def getSensors(self) -> dict[str, Any]:
                return {"sensors": device.sensors}

        return FakeApi


@pytest.fixture(autouse=True)
def no_retry_delay():
    """Do not wait between the two tries in tests."""
    with patch("custom_components.iotawatt.coordinator.RETRY_DELAY", 0):
        yield


async def _setup(hass: HomeAssistant) -> tuple[MockConfigEntry, _Device]:
    device = _Device()
    patcher = patch("custom_components.iotawatt.coordinator.Iotawatt", device.api())
    patcher.start()
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iotawatt.local"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entry.async_on_unload(patcher.stop)
    return entry, device


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> timedelta:
    """Run one poll and return the wait until the next one."""
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    return entry.runtime_data.update_interval


@EXPECT_UNREACHABLE
async def test_wait_grows_after_three_failures_and_stops_at_two_minutes(
    hass: HomeAssistant,
) -> None:
    """Three failures in a row still wait 30 s; then 60 s, then 120 s at most."""
    entry, device = await _setup(hass)
    device.down = True

    waits = [(await _poll(hass, entry)).total_seconds() for _ in range(6)]

    assert waits == [30, 30, 60, 120, 120, 120]


@EXPECT_UNREACHABLE
async def test_first_success_goes_back_to_thirty_seconds(hass: HomeAssistant) -> None:
    """One good poll ends the back-off straight away."""
    entry, device = await _setup(hass)
    device.down = True
    for _ in range(4):
        await _poll(hass, entry)
    assert entry.runtime_data.update_interval == timedelta(seconds=120)

    device.down = False
    wait = await _poll(hass, entry)

    assert wait == timedelta(seconds=30)
    assert entry.runtime_data.last_update_success


@EXPECT_UNREACHABLE
async def test_short_dropouts_never_slow_polling(hass: HomeAssistant) -> None:
    """Failures separated by successes never reach three in a row."""
    entry, device = await _setup(hass)

    for _ in range(3):
        device.down = True
        await _poll(hass, entry)
        await _poll(hass, entry)
        device.down = False
        wait = await _poll(hass, entry)
        assert wait == timedelta(seconds=30)
