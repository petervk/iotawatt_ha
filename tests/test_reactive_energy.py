"""Tests for the reactive energy (VARh) sensors (issues #193 and #198).

The sensors are set up as in Home Assistant core: no device class, state class
``measurement``, unit ``VARh``. 2.11.0 and 2.11.1 used the ``reactive_energy``
device class and renamed recorded statistics to ``varh``, so those statistics
are renamed back, or Home Assistant shows a "units changed" notice.
"""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import async_wait_recording_done
from sqlalchemy.exc import OperationalError

from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.diagnostic_entities import (
    BINARY_SENSORS,
    SENSORS,
    uploader_descriptions,
)
from custom_components.iotawatt.sensor import ENTITY_DESCRIPTION_KEY_MAP
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import StatisticMeanType
from homeassistant.components.recorder.statistics import (
    async_import_statistics,
    get_metadata,
    statistics_during_period,
    validate_statistics,
)
from homeassistant.components.sensor.const import DEVICE_CLASS_STATE_CLASSES
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

MAC = "AABBCCDDEEFF"
ENTITY_ID = "sensor.iotawatt_pump_varh"
UNIQUE_ID = f"{MAC}-input-2-VARh"
WATTS_ID = "sensor.iotawatt_pump_watts"
START = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)
GET_METADATA = "custom_components.iotawatt.reactive_energy.get_metadata"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations():
    """Replace the conftest fixture: the recorder must exist before ``hass``."""


def _api(varh: bool = True) -> type:
    sensors = {
        "input_2": Sensor("2", "pump_varh", None, "Input", "VARh", 3.0, None, MAC),
        "input_3": Sensor("3", "pump_watts", None, "Input", "Watts", 9.0, None, MAC),
    }

    if not varh:
        del sensors["input_2"]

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


async def _set_up(hass: HomeAssistant, *, varh: bool = True) -> MockConfigEntry:
    """Set up the entry with the VARh sensor enabled (it is off by default)."""
    entry = MockConfigEntry(domain=DOMAIN, title="IoTaWatt", data={"host": "x.local"})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    sensors = [(f"{MAC}-input-3-Watts", "iotawatt_pump_watts")]
    if varh:
        sensors.append((UNIQUE_ID, "iotawatt_pump_varh"))
    for unique_id, object_id in sensors:
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=entry,
            suggested_object_id=object_id,
        )
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(varh)):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _reload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api()):
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()


async def _record(
    hass: HomeAssistant, statistic_id: str, unit: str, unit_class: str | None
) -> None:
    """Record one hour of statistics, as an earlier run would have."""
    async_import_statistics(
        hass,
        {
            "source": "recorder",
            "statistic_id": statistic_id,
            "name": None,
            "unit_of_measurement": unit,
            "unit_class": unit_class,
            "has_sum": False,
            "mean_type": StatisticMeanType.ARITHMETIC,
        },
        [{"start": START, "mean": 2.5, "min": 2.0, "max": 3.0}],
    )
    await async_wait_recording_done(hass)


async def _unit(hass: HomeAssistant, statistic_id: str) -> str:
    await async_wait_recording_done(hass)
    metadata = await get_instance(hass).async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids={statistic_id})
    )
    return metadata[statistic_id][1]["unit_of_measurement"]


async def _assert_history_kept_without_notice(hass: HomeAssistant) -> None:
    instance = get_instance(hass)
    stats = await instance.async_add_executor_job(
        lambda: statistics_during_period(
            hass, START, None, {ENTITY_ID}, "hour", None, {"mean", "min", "max"}
        )
    )
    assert [(row["mean"], row["min"], row["max"]) for row in stats[ENTITY_ID]] == [
        (2.5, 2.0, 3.0)
    ]
    issues = await instance.async_add_executor_job(lambda: validate_statistics(hass))
    assert issues.get(ENTITY_ID, []) == []


async def test_varh_sensor_is_set_up_as_in_core(
    recorder_mock,
    hass: HomeAssistant,
    enable_custom_integrations,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No device class, state class measurement, unit VARh, and no warning."""
    await _set_up(hass)

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "3.0"
    assert "device_class" not in state.attributes
    assert state.attributes["unit_of_measurement"] == "VARh"
    assert state.attributes["state_class"] == "measurement"
    assert er.async_get(hass).async_get(ENTITY_ID).unique_id == UNIQUE_ID
    assert "is using state class" not in caplog.text


def test_device_and_state_classes_are_allowed_together() -> None:
    """Home Assistant warns about a state class its device class does not allow."""
    descriptions = [
        *ENTITY_DESCRIPTION_KEY_MAP.values(),
        *SENSORS,
        *uploader_descriptions("1"),
    ]
    for description in descriptions:
        if description.device_class and description.state_class:
            allowed = DEVICE_CLASS_STATE_CLASSES[description.device_class]
            assert description.state_class in allowed, description.key
    # Binary sensors have no state class at all.
    assert all(not hasattr(d, "state_class") for d in BINARY_SENSORS)


async def test_statistics_stored_as_varh_are_renamed_back(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """History from 2.11.0 and 2.11.1 stays, now as ``VARh``, with no notice."""
    await _record(hass, ENTITY_ID, "varh", "reactive_energy")
    await _record(hass, WATTS_ID, "W", "power")

    await _set_up(hass)

    assert await _unit(hass, ENTITY_ID) == "VARh"
    # Other sensors' statistics are left alone.
    assert await _unit(hass, WATTS_ID) == "W"
    await _assert_history_kept_without_notice(hass)


async def test_statistics_already_in_varh_capitals_are_untouched(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """History from core or 2.10.x needs no change and shows no notice."""
    await _record(hass, ENTITY_ID, "VARh", None)

    await _set_up(hass)

    assert await _unit(hass, ENTITY_ID) == "VARh"
    await _assert_history_kept_without_notice(hass)


@pytest.mark.expect_log("Could not check the statistics of the VARh sensors")
async def test_a_failed_lookup_does_not_stop_setup(
    recorder_mock,
    hass: HomeAssistant,
    enable_custom_integrations,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A locked database is logged; the next start renames the statistics."""
    await _record(hass, ENTITY_ID, "varh", "reactive_energy")

    with patch(GET_METADATA, side_effect=OperationalError("x", None, Exception())):
        entry = await _set_up(hass)

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(ENTITY_ID).state == "3.0"
    assert "Could not check the statistics of the VARh sensors" in caplog.text

    await _reload(hass, entry)
    assert await _unit(hass, ENTITY_ID) == "VARh"


async def test_no_lookup_without_a_varh_sensor(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """Most installs have no VARh sensor, so the database is not asked."""
    with patch(GET_METADATA) as lookup:
        entry = await _set_up(hass, varh=False)

    assert entry.state is ConfigEntryState.LOADED
    lookup.assert_not_called()


async def test_no_lookup_once_it_has_been_done(
    recorder_mock, hass: HomeAssistant, enable_custom_integrations
) -> None:
    """The statistics are checked at one start only."""
    entry = await _set_up(hass)
    assert entry.state is ConfigEntryState.LOADED

    with patch(GET_METADATA) as lookup:
        await _reload(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    lookup.assert_not_called()
