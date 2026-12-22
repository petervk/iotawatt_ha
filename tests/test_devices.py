"""Dynamic and stale devices (quality-scale rules, issue #74).

The IoTaWatt is one device, found by its MAC address. Every input and output
is an entity of that device, so there are no per-channel devices to add or
clean up: channels that appear get entities without a restart, and channels
that go away lose their entities while the device stays.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry
import yaml

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.missing import MISSING_POLLS_BEFORE_REMOVAL
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .fake_iotawatt.device import Series

QUALITY_SCALE = (
    Path(__file__).parents[1] / "custom_components/iotawatt/quality_scale.yaml"
)


async def _setup(hass: HomeAssistant, host: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: host}, title="t")
    entry.add_to_hass(hass)
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(gentle, "LIST_REFRESH", 0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(gentle, "LIST_REFRESH", 0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()


def _sensor_unique_ids(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    registry = er.async_get(hass)
    return {
        e.unique_id
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.domain == "sensor" and "-status-" not in e.unique_id
    }


def _devices(hass: HomeAssistant, entry: MockConfigEntry) -> list[dr.DeviceEntry]:
    return dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)


async def test_all_inputs_and_outputs_share_one_device(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """Inputs and outputs are entities of the one IoTaWatt device."""
    entry = await _setup(hass, fake_iotawatt.host)

    assert len(_devices(hass, entry)) == 1
    assert len(_sensor_unique_ids(hass, entry)) >= 4


async def test_new_inputs_and_outputs_appear_without_a_restart(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """A channel or output added on the device gets a sensor after two polls."""
    entry = await _setup(hass, fake_iotawatt.host)
    before = _sensor_unique_ids(hass, entry)

    fake_iotawatt.series.append(Series("oven", "Watts", 1200.0, channel=3, wh=10.0))
    fake_iotawatt.series.append(Series("house", "Watts", 900.0, wh=8.0))
    await _poll(hass, entry)
    await _poll(hass, entry)

    added = _sensor_unique_ids(hass, entry) - before
    # Each of the two gets a power and an energy sensor.
    assert len(added) == 4
    assert any("Output" in unique_id for unique_id in added)
    assert len(_devices(hass, entry)) == 1


@pytest.mark.expect_log(
    r"IoTaWatt sensor \S+ \(solar(\.wh)?\) (is|was) missing from the device"
)
async def test_a_removed_channel_loses_its_entity_but_not_the_device(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """When a channel is deleted on the device only its entities go."""
    entry = await _setup(hass, fake_iotawatt.host)
    before = _sensor_unique_ids(hass, entry)
    device_id = _devices(hass, entry)[0].id

    fake_iotawatt.series[:] = [s for s in fake_iotawatt.series if s.name != "solar"]
    for _ in range(MISSING_POLLS_BEFORE_REMOVAL):
        await _poll(hass, entry)

    removed = before - _sensor_unique_ids(hass, entry)
    assert removed
    assert all("-input-2-" in unique_id for unique_id in removed)
    assert [d.id for d in _devices(hass, entry)] == [device_id]


def test_quality_scale_records_the_decisions() -> None:
    """Dynamic devices are met; stale devices are exempt with the reason."""
    rules = yaml.safe_load(QUALITY_SCALE.read_text(encoding="utf-8"))["rules"]

    assert rules["dynamic-devices"]["status"] == "done"
    assert rules["stale-devices"]["status"] == "exempt"
    assert "one device" in rules["stale-devices"]["comment"]
