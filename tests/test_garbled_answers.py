"""Garbled answers that used to skip the retry and the longer waits (#192).

The real integration and library run against ``tests/fake_iotawatt``.
"""

from __future__ import annotations

from datetime import timedelta
import logging
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .fake_iotawatt import Fault
from .log_check import EXPECT_UNREACHABLE

# The bad answer, and which request gets it.
CASES = [
    pytest.param(Fault.BAD_BYTES, "query", id="bytes-that-are-not-text"),
    pytest.param(Fault.NULL_LISTS, "io", id="null-inputs-and-outputs"),
    pytest.param(Fault.INCOMPLETE, "series", id="fewer-series-than-inputs"),
]


@pytest.fixture(autouse=True)
def no_waiting():
    """Do not wait between requests or before the second try."""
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


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Poll the device now, reading its lists too."""
    entry.runtime_data.api.expire_lists()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def _heat_pump(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    registry = er.async_get(hass)
    (entity,) = [
        e
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.original_name == "heat_pump"
    ]
    return hass.states.get(entity.entity_id).state


@pytest.mark.parametrize(("fault", "kind"), CASES)
async def test_one_garbled_answer_is_retried(
    hass: HomeAssistant, fake_iotawatt, fault: str, kind: str
) -> None:
    """One bad answer costs a retry with fresh lists, not an outage."""
    entry = await _setup(hass, fake_iotawatt.host)
    reads = fake_iotawatt.count("io"), fake_iotawatt.count("series")

    fake_iotawatt.series[1].value = 900.0
    fake_iotawatt.inject(fault, kind)
    await _refresh(hass, entry)

    assert entry.runtime_data.last_update_success
    assert _heat_pump(hass, entry) == "900"
    # The second try read the lists again. (A bad input list stops the first
    # try before it asks for the series.)
    assert fake_iotawatt.count("io") == reads[0] + 2
    assert fake_iotawatt.count("series") == reads[1] + (1 if kind == "io" else 2)


@EXPECT_UNREACHABLE
@pytest.mark.parametrize(("fault", "kind"), CASES)
async def test_repeated_garbled_answers_slow_the_polling(
    hass: HomeAssistant,
    fake_iotawatt,
    caplog: pytest.LogCaptureFixture,
    fault: str,
    kind: str,
) -> None:
    """A device that stays garbled is polled less often, without a trace."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.inject(fault, kind, times=100)
    for _ in range(3):
        await _refresh(hass, entry)

    assert not entry.runtime_data.last_update_success
    assert entry.runtime_data.update_interval == timedelta(seconds=60)
    assert _heat_pump(hass, entry) == "unavailable"
    assert "Unexpected error" not in caplog.text
    # Home Assistant 2026.11 adds a trace to any failed update, at debug level.
    assert not [
        r
        for r in caplog.records
        if r.levelno > logging.DEBUG and (r.exc_info or "Traceback" in r.getMessage())
    ]

    fake_iotawatt.clear_faults()
    await _refresh(hass, entry)

    assert entry.runtime_data.update_interval == timedelta(seconds=30)
    assert _heat_pump(hass, entry) == "850"
