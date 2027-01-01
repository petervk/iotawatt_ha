"""Tests for sensors that vanish from the device's answer for one update."""

from typing import Any
from unittest.mock import patch

from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

MAC = "AABBCCDDEEFF"
INPUT_ID = f"{MAC}-input-3-Watts"
OUTPUT_ID = f"{MAC}_Output_grid"


def _sensors() -> dict[str, Sensor]:
    return {
        "input_3": Sensor("3", "heat_pump", None, "Input", "Watts", 100.0, None, MAC),
        "output_grid": Sensor("N/A", "grid", None, "Output", "Watts", 5.0, None, MAC),
    }


class _Device:
    """Stands in for the library; ``sensors`` is edited in place like it does."""

    def __init__(self) -> None:
        self.sensors = _sensors()
        self.fail = False

    def api(self) -> type:
        device = self

        class FakeApi:
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                pass

            async def connect(self) -> bool:
                return True

            async def update(self, lastUpdate=None) -> None:
                if device.fail:
                    raise IndexError("series list shorter than the inputs")

            def getSensors(self) -> dict[str, Any]:
                return {"sensors": device.sensors}

        return FakeApi


async def _setup(hass: HomeAssistant, device: _Device) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iotawatt.local"})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


@pytest.mark.parametrize(
    "poll_fails",
    [
        False,
        pytest.param(
            True,
            marks=pytest.mark.expect_log(r"Unexpected error fetching .+ data"),
        ),
    ],
)
async def test_one_incomplete_answer_loses_nothing(
    hass: HomeAssistant, poll_fails: bool
) -> None:
    """After a one-update gap both entities return with the same ID and name."""
    device = _Device()
    registry = er.async_get(hass)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", device.api()):
        entry = await _setup(hass, device)
        ids = {}
        for unique_id in (INPUT_ID, OUTPUT_ID):
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
            assert entity_id
            registry.async_update_entity(entity_id, name=f"My {unique_id}")
            ids[unique_id] = entity_id
        await hass.async_block_till_done()

        backup = dict(device.sensors)
        device.sensors.clear()
        device.fail = poll_fails
        await _poll(hass, entry)

        device.fail = False
        device.sensors.update(backup)
        # A returning sensor is created again once two updates in a row agree
        # (see docs/fixes.md, damaged answers).
        await _poll(hass, entry)
        await _poll(hass, entry)

        for unique_id, entity_id in ids.items():
            assert (
                registry.async_get_entity_id("sensor", DOMAIN, unique_id) == entity_id
            )
            assert registry.async_get(entity_id).name == f"My {unique_id}"
        assert hass.states.get(ids[INPUT_ID]).state == "100.0"
        assert hass.states.get(ids[OUTPUT_ID]).state == "5.0"


async def test_a_removed_output_is_deleted_at_once(hass: HomeAssistant) -> None:
    """An output removed on the IoTaWatt disappears at the next update."""
    device = _Device()
    registry = er.async_get(hass)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", device.api()):
        entry = await _setup(hass, device)
        output_entity = registry.async_get_entity_id("sensor", DOMAIN, OUTPUT_ID)
        assert output_entity

        device.sensors.pop("output_grid")
        await _poll(hass, entry)

        assert registry.async_get(output_entity) is None
        assert registry.async_get_entity_id("sensor", DOMAIN, INPUT_ID)
