"""Tests for the reactive energy (VARh) sensors' device class (issue #154).

Home Assistant has a ``reactive_energy`` device class with the unit ``varh``.
The sensors used the unit text ``VARh`` and no device class. Moving to the
device class changes the unit text, so statistics recorded under ``VARh`` must
be renamed with it, or Home Assistant shows a "units changed" notice.
"""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recording_done

from custom_components.iotawatt.const import DOMAIN
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    get_metadata,
    statistics_during_period,
    validate_statistics,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

MAC = "AABBCCDDEEFF"
ENTITY_ID = "sensor.iotawatt_pump_varh"
UNIQUE_ID = f"{MAC}-input-2-VARh"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations():
    """Replace the conftest fixture: the recorder must exist before ``hass``."""


def _api() -> type:
    sensors = {
        "input_2": Sensor("2", "pump_varh", None, "Input", "VARh", 3.0, None, MAC),
        "input_3": Sensor("3", "pump_watts", None, "Input", "Watts", 9.0, None, MAC),
    }

    class FakeApi:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        async def connect(self) -> bool:
            return True

        async def update(self, lastUpdate=None) -> None:
            return None

        def getSensors(self) -> dict[str, Any]:
            return {"sensors": sensors}

    return FakeApi


async def _set_up(hass: HomeAssistant) -> MockConfigEntry:
    """Set up the entry with the VARh sensor enabled (it is off by default)."""
    entry = MockConfigEntry(domain=DOMAIN, title="IoTaWatt", data={"host": "x.local"})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for unique_id, object_id in (
        (UNIQUE_ID, "iotawatt_pump_varh"),
        (f"{MAC}-input-3-Watts", "iotawatt_pump_watts"),
    ):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=entry,
            suggested_object_id=object_id,
        )
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def test_varh_sensor_is_a_reactive_energy_sensor(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """The sensor has the reactive_energy device class and the unit varh."""
    await _set_up(hass)

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "3.0"
    assert state.attributes["device_class"] == "reactive_energy"
    assert state.attributes["unit_of_measurement"] == "varh"
    # Nothing else changes: the state class and the entity stay as they were.
    assert state.attributes["state_class"] == "measurement"
    assert er.async_get(hass).async_get(ENTITY_ID).unique_id == UNIQUE_ID


async def test_old_varh_statistics_are_renamed_and_kept(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """History recorded as ``VARh`` stays, now as ``varh``, with no notice."""
    start = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
    async_import_statistics(
        hass,
        {
            "source": "recorder",
            "statistic_id": ENTITY_ID,
            "name": None,
            "unit_of_measurement": "VARh",
            "unit_class": None,
            "has_sum": False,
            "mean_type": StatisticMeanType.ARITHMETIC,
        },
        [{"start": start, "mean": 2.5, "min": 2.0, "max": 3.0}],
    )
    async_import_statistics(
        hass,
        {
            "source": "recorder",
            "statistic_id": "sensor.iotawatt_pump_watts",
            "name": None,
            "unit_of_measurement": "W",
            "unit_class": "power",
            "has_sum": False,
            "mean_type": StatisticMeanType.ARITHMETIC,
        },
        [{"start": start, "mean": 9.0, "min": 8.0, "max": 10.0}],
    )
    await async_wait_recording_done(hass)

    await _set_up(hass)
    await async_wait_recording_done(hass)

    instance = get_instance(hass)
    metadata = await instance.async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids={ENTITY_ID})
    )
    assert metadata[ENTITY_ID][1]["unit_of_measurement"] == "varh"
    assert metadata[ENTITY_ID][1]["unit_class"] == "reactive_energy"

    stats = await instance.async_add_executor_job(
        lambda: statistics_during_period(
            hass, start, None, {ENTITY_ID}, "hour", None, {"mean", "min", "max"}
        )
    )
    assert [(row["mean"], row["min"], row["max"]) for row in stats[ENTITY_ID]] == [
        (2.5, 2.0, 3.0)
    ]

    # Other sensors' statistics are left alone.
    watts = await instance.async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids={"sensor.iotawatt_pump_watts"})
    )
    assert watts["sensor.iotawatt_pump_watts"][1]["unit_of_measurement"] == "W"

    issues = await instance.async_add_executor_job(lambda: validate_statistics(hass))
    assert issues.get(ENTITY_ID, []) == []


async def test_setup_without_old_statistics_is_unchanged(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """With no recorded history there is nothing to rename and nothing breaks."""
    await _set_up(hass)
    await async_wait_recording_done(hass)

    metadata = await get_instance(hass).async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids={ENTITY_ID})
    )
    assert metadata == {} or (metadata[ENTITY_ID][1]["unit_of_measurement"] == "varh")
