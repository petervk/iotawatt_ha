"""A unit changed on the IoTaWatt reaches Home Assistant without a restart (#195).

The real integration and library run against the fake IoTaWatt.
"""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event

from .test_fake_device import _refresh, _setup

OUTPUT_ID = "AABBCCDDEEFF_Output_total"
OUTPUT_ENERGY_ID = "AABBCCDDEEFF_Output_total.wh"


def _entity_id(hass: HomeAssistant, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", "iotawatt", unique_id)


def _state(hass: HomeAssistant, unique_id: str):
    return hass.states.get(_entity_id(hass, unique_id))


async def _change(hass, entry, series, unit: str, value: float) -> None:
    """Change a unit on the device and let two updates see it."""
    series.unit = unit
    series.value = value
    entry.runtime_data.api.expire_lists()
    await _refresh(hass, entry)
    await _refresh(hass, entry)


async def test_an_output_changed_to_va(hass: HomeAssistant, fake_iotawatt) -> None:
    """The same entity gets the new unit, device class and state class."""
    entry = await _setup(hass, fake_iotawatt.host)
    entity_id = _entity_id(hass, OUTPUT_ID)
    registry_id = er.async_get(hass).async_get(entity_id).id
    seen = []

    @callback
    def _record(event: Event) -> None:
        if state := event.data["new_state"]:
            seen.append((state.state, state.attributes.get("unit_of_measurement")))

    async_track_state_change_event(hass, [entity_id], _record)

    await _change(hass, entry, fake_iotawatt.series[3], "VA", 500.0)

    state = hass.states.get(entity_id)
    assert state.state == "500"
    assert state.attributes["unit_of_measurement"] == "VA"
    assert state.attributes["device_class"] == "apparent_power"
    assert state.attributes["state_class"] == "measurement"
    assert er.async_get(hass).async_get(entity_id).id == registry_id
    # The new number is never shown with the old unit.
    assert ("500", "W") not in seen


async def test_an_output_energy_sensor_follows_the_unit(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """No energy sensor while the output is not in Watts; it is kept, not deleted."""
    entry = await _setup(hass, fake_iotawatt.host)
    total = fake_iotawatt.series[3]

    await _change(hass, entry, total, "VA", 500.0)
    for _ in range(11):  # longer than a missing sensor is held
        await _refresh(hass, entry)

    assert _state(hass, OUTPUT_ENERGY_ID).state == "unavailable"

    await _change(hass, entry, total, "Watts", 450.0)

    assert _state(hass, OUTPUT_ENERGY_ID).state == "4"
    assert _state(hass, OUTPUT_ID).attributes["unit_of_measurement"] == "W"


async def test_an_input_changed_from_volts_to_watts(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """A new power sensor appears, although the old one was off by default."""
    entry = await _setup(hass, fake_iotawatt.host)

    await _change(hass, entry, fake_iotawatt.series[0], "Watts", 60.0)

    assert _entity_id(hass, "AABBCCDDEEFF-input-0-Watts") is not None
    state = _state(hass, "AABBCCDDEEFF-input-0-Watts")
    assert state.state == "60"
    assert state.attributes["unit_of_measurement"] == "W"
    assert state.attributes["device_class"] == "power"
    assert state.attributes["state_class"] == "measurement"


async def test_an_input_changed_from_watts_to_volts(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """The power and energy sensors are kept as unavailable; a Volts one is added."""
    entry = await _setup(hass, fake_iotawatt.host)
    power = _entity_id(hass, "AABBCCDDEEFF-input-1-Watts")
    energy = _entity_id(hass, "AABBCCDDEEFF-input-1-WattHours")

    await _change(hass, entry, fake_iotawatt.series[1], "Volts", 230.0)

    assert hass.states.get(power).state == "unavailable"
    assert hass.states.get(energy).state == "unavailable"
    new = er.async_get(hass).async_get(_entity_id(hass, "AABBCCDDEEFF-input-1-Volts"))
    assert new.unit_of_measurement == "V"
    assert new.original_device_class == "voltage"


async def test_a_list_with_an_entry_missing_once_leaves_no_extra_sensors(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """One damaged series list must not create sensors (#234).

    Inputs take their name and unit by position, so for one update the first
    input looks like a power sensor, which would also get an energy sensor.
    """
    entry = await _setup(hass, fake_iotawatt.host)
    registry = er.async_get(hass)

    def _unique_ids() -> set[str]:
        entries = er.async_entries_for_config_entry(registry, entry.entry_id)
        return {e.unique_id for e in entries}

    before = _unique_ids()
    listed = fake_iotawatt._series_list(incomplete=False)["series"]
    with patch.object(
        fake_iotawatt, "_series_list", lambda **_: {"series": listed[1:]}
    ):
        entry.runtime_data.api.expire_lists()
        await _refresh(hass, entry)
    for _ in range(3):
        await _refresh(hass, entry)

    assert _unique_ids() == before
    assert _state(hass, "AABBCCDDEEFF-input-1-Watts").state == "850"
