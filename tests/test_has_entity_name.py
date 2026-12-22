"""Tests for ``has_entity_name`` on the power and energy sensors (issue #66).

Before the change the sensors named themselves completely (``name`` returned the
channel name) and did not set ``has_entity_name``; the diagnostic entities
already did. These tests start from the entity registry exactly as version
2.9.x left it, set the integration up with the new code, and check that
nothing a user can see or has recorded was lost.
"""

from typing import Any
from unittest.mock import patch

from iotawattpy.sensor import Sensor
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

MAC = "AABBCCDDEEFF"
HEAT_PUMP_ID = f"{MAC}-input-3-Watts"
OVEN_ID = f"{MAC}-input-5-Watts"
GRID_ID = f"{MAC}_Output_grid"


def _sensors(*, with_oven: bool = False) -> dict[str, Sensor]:
    sensors = {
        "input_3": Sensor("3", "heat_pump", None, "Input", "Watts", 100.0, None, MAC),
        "output_grid": Sensor("N/A", "grid", None, "Output", "Watts", 5.0, None, MAC),
    }
    if with_oven:
        sensors["input_5"] = Sensor("5", "oven", None, "Input", "Watts", 7.0, None, MAC)
    return sensors


def _api(sensors: dict[str, Sensor]) -> type:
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


def _seed_version_2_9(
    hass: HomeAssistant, entry: MockConfigEntry, *, device_name_by_user: str | None
) -> dict[str, str]:
    """Create the registry as version 2.9.x left it; return the entity IDs."""
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, MAC)},
        manufacturer="IoTaWatt",
        model="IoTaWatt",
        name="IoTaWatt",
    )
    if device_name_by_user:
        devices.async_update_device(device.id, name_by_user=device_name_by_user)

    registry = er.async_get(hass)
    ids: dict[str, str] = {}
    for key, unique_id, original_name, object_id in (
        ("heat_pump", HEAT_PUMP_ID, "heat_pump", "iotawatt_heat_pump"),
        ("grid", GRID_ID, "grid", "iotawatt_grid"),
    ):
        created = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=entry,
            device_id=device.id,
            original_name=original_name,
            suggested_object_id=object_id,
            has_entity_name=False,
        )
        ids[key] = created.entity_id
    return ids


def _friendly_name(hass: HomeAssistant, entity_id: str) -> str | None:
    state = hass.states.get(entity_id)
    assert state is not None
    return state.attributes.get("friendly_name")


async def test_sensors_use_has_entity_name_without_changing_ids_or_names(
    hass: HomeAssistant,
) -> None:
    """Upgrading from 2.9.x keeps entity IDs and names; the flag is now on."""
    registry = er.async_get(hass)
    sensors = _sensors()
    seeded_before = {}
    # What the user sees before the upgrade, with the old code's registry.
    entry = MockConfigEntry(domain=DOMAIN, title="IoTaWatt", data={"host": "x.local"})
    entry.add_to_hass(hass)
    ids = _seed_version_2_9(hass, entry, device_name_by_user=None)
    for key, entity_id in ids.items():
        seeded_before[key] = registry.async_get(entity_id).id
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(sensors)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert ids == {
        "heat_pump": "sensor.iotawatt_heat_pump",
        "grid": "sensor.iotawatt_grid",
    }
    for key, entity_id in ids.items():
        entity = registry.async_get(entity_id)
        # Same registry entry (history, statistics and dashboards follow it).
        assert entity.id == seeded_before[key]
        assert entity.entity_id == entity_id
        # The point of the change.
        assert entity.has_entity_name is True
    assert _friendly_name(hass, ids["heat_pump"]) == "IoTaWatt heat_pump"
    assert _friendly_name(hass, ids["grid"]) == "IoTaWatt grid"
    assert hass.states.get(ids["heat_pump"]).state == "100.0"
    assert hass.states.get(ids["grid"]).state == "5.0"


async def test_a_name_the_user_set_is_kept(hass: HomeAssistant) -> None:
    """A hand-made entity name is still the entity name after the upgrade."""
    entry = MockConfigEntry(domain=DOMAIN, title="IoTaWatt", data={"host": "x.local"})
    entry.add_to_hass(hass)
    ids = _seed_version_2_9(hass, entry, device_name_by_user=None)
    registry = er.async_get(hass)
    registry.async_update_entity(ids["heat_pump"], name="Heat pump (mine)")
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(_sensors())):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    entity = registry.async_get(ids["heat_pump"])
    assert entity.name == "Heat pump (mine)"
    assert entity.has_entity_name is True
    assert entity.entity_id == "sensor.iotawatt_heat_pump"
    assert _friendly_name(hass, ids["heat_pump"]) == "IoTaWatt Heat pump (mine)"


async def test_a_channel_added_later_gets_the_same_style_of_entity_id(
    hass: HomeAssistant,
) -> None:
    """New channels are named like the old ones: device name, then channel."""
    sensors = _sensors()
    entry = MockConfigEntry(domain=DOMAIN, title="IoTaWatt", data={"host": "x.local"})
    entry.add_to_hass(hass)
    _seed_version_2_9(hass, entry, device_name_by_user=None)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(sensors)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        sensors.update(_sensors(with_oven=True))
        # A new sensor is created once two updates agree on it.
        for _ in range(2):
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()

    registry = er.async_get(hass)
    oven = registry.async_get_entity_id("sensor", DOMAIN, OVEN_ID)
    assert oven == "sensor.iotawatt_oven"
    assert registry.async_get(oven).has_entity_name is True
    assert _friendly_name(hass, oven) == "IoTaWatt oven"


async def test_a_device_the_user_renamed_keeps_the_same_displayed_names(
    hass: HomeAssistant,
) -> None:
    """Renaming the device in Home Assistant does not change the sensor names."""
    entry = MockConfigEntry(domain=DOMAIN, title="IoTaWatt", data={"host": "x.local"})
    entry.add_to_hass(hass)
    ids = _seed_version_2_9(hass, entry, device_name_by_user="Utility Room")
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(_sensors())):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert ids["heat_pump"] == "sensor.iotawatt_heat_pump"
    assert _friendly_name(hass, ids["heat_pump"]) == "Utility Room heat_pump"
    assert _friendly_name(hass, ids["grid"]) == "Utility Room grid"
