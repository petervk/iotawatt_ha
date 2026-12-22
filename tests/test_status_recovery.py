"""The device status is read again soon after the power poll recovers (#197).

End to end against ``tests/fake_iotawatt``: its ``device_status`` count is the
number of status reads the device was asked for.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .fake_iotawatt import Fault
from .log_check import EXPECT_UNREACHABLE


@pytest.fixture(autouse=True)
def _no_delays():
    """Do not wait between requests or before the retry."""
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        yield


async def _setup(hass: HomeAssistant, host: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: host}, title="t")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Run one power poll and whatever it starts."""
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def _outage(hass: HomeAssistant, entry: MockConfigEntry, device) -> None:
    """Fail one power poll, then answer again."""
    device.inject(Fault.SERVER_ERROR, "any", times=10)
    await _poll(hass, entry)
    assert not entry.runtime_data.last_update_success
    device.clear_faults()
    await _poll(hass, entry)
    assert entry.runtime_data.last_update_success


async def _later(hass: HomeAssistant, freezer, delta: timedelta) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)


@EXPECT_UNREACHABLE
async def test_status_is_read_right_after_a_recovery(
    hass: HomeAssistant, fake_iotawatt, freezer
) -> None:
    """One read when the power poll comes back, none while it is failing."""
    entry = await _setup(hass, fake_iotawatt.host)
    assert fake_iotawatt.count("device_status") == 1
    freezer.tick(timedelta(seconds=150))

    fake_iotawatt.inject(Fault.SERVER_ERROR, "any", times=10)
    await _poll(hass, entry)
    assert fake_iotawatt.count("device_status") == 1
    fake_iotawatt.clear_faults()
    await _poll(hass, entry)
    assert fake_iotawatt.count("device_status") == 2

    # Later good polls ask for nothing more.
    await _poll(hass, entry)
    assert fake_iotawatt.count("device_status") == 2


@EXPECT_UNREACHABLE
async def test_a_recovery_soon_after_a_read_waits_for_the_gap(
    hass: HomeAssistant, fake_iotawatt, freezer
) -> None:
    """A flapping device gets one delayed read, not one per recovery."""
    entry = await _setup(hass, fake_iotawatt.host)

    for _ in range(3):
        freezer.tick(timedelta(seconds=10))
        await _outage(hass, entry, fake_iotawatt)
    assert fake_iotawatt.count("device_status") == 1

    await _later(hass, freezer, timedelta(seconds=91))
    assert fake_iotawatt.count("device_status") == 2


@EXPECT_UNREACHABLE
async def test_no_delayed_read_while_failing_again(
    hass: HomeAssistant, fake_iotawatt, freezer
) -> None:
    """A delayed read is dropped if the power poll fails before it is due."""
    entry = await _setup(hass, fake_iotawatt.host)
    await _outage(hass, entry, fake_iotawatt)

    fake_iotawatt.inject(Fault.SERVER_ERROR, "any", times=100)
    await _poll(hass, entry)
    await _later(hass, freezer, timedelta(seconds=121))
    assert fake_iotawatt.count("device_status") == 1


@EXPECT_UNREACHABLE
async def test_unloading_drops_the_delayed_read(
    hass: HomeAssistant, fake_iotawatt, freezer
) -> None:
    """Nothing is asked of the device after the integration is unloaded."""
    entry = await _setup(hass, fake_iotawatt.host)
    await _outage(hass, entry, fake_iotawatt)

    assert await hass.config_entries.async_unload(entry.entry_id)
    await _later(hass, freezer, timedelta(seconds=121))
    assert fake_iotawatt.count("device_status") == 1
