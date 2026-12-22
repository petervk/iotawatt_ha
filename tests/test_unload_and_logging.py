"""Tests for unloading an entry and for logging while the device is down (#141).

Quality-scale rules ``config-entry-unloading`` and ``log-when-unavailable``.
Both already held when these tests were written (checked by hand in #70), so
they passed on their first run; they now keep the rules true in CI.
"""

from __future__ import annotations

import logging

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, update_coordinator

from .fake_iotawatt import Fault
from .log_check import EXPECT_UNREACHABLE
from .test_fake_device import _refresh, _setup, _states


async def test_unloading_removes_the_entities_and_setup_works_again(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """Unload ends NOT_LOADED with no live states; a second setup restores them."""
    entry = await _setup(hass, fake_iotawatt.host)
    assert _states(hass, entry)["heat_pump"] == "850"

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    registry = er.async_get(hass)
    entity_ids = [
        e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    ]
    assert entity_ids
    assert all(
        hass.states.get(entity_id).state == "unavailable"
        and hass.states.get(entity_id).attributes.get("restored")
        for entity_id in entity_ids
        if hass.states.get(entity_id) is not None
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert _states(hass, entry)["heat_pump"] == "850"


@EXPECT_UNREACHABLE
async def test_a_down_device_is_logged_once_then_recovery_once(
    hass: HomeAssistant, fake_iotawatt, caplog: pytest.LogCaptureFixture
) -> None:
    """Four failed polls give one info line; the first good poll gives one recovery."""
    entry = await _setup(hass, fake_iotawatt.host)
    caplog.set_level(logging.INFO, logger="custom_components.iotawatt.coordinator")

    fake_iotawatt.inject(Fault.SERVER_ERROR, "any", times=50)
    for _ in range(4):
        await _refresh(hass, entry)
    fake_iotawatt.clear_faults()
    await _refresh(hass, entry)

    messages = [
        (r.levelname, r.getMessage())
        for r in caplog.records
        if r.name == "custom_components.iotawatt.coordinator"
        and r.levelno >= logging.INFO
    ]
    assert messages == [
        (
            ("INFO", "t is unavailable: The IoTaWatt does not answer")
            if hasattr(update_coordinator, "UpdateFailedUnreachable")
            else ("ERROR", "Error fetching t data: The IoTaWatt does not answer")
        ),
        ("INFO", "Fetching t data recovered"),
    ]
