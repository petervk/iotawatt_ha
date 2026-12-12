"""Tests for icon translations (issues #72, #86 and #87).

Icons used to be set in code with ``icon=``. Home Assistant wants them in
``icons.json``, keyed by translation key. Users must see exactly the icons they
saw before, and no entity ID or name may change.
"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from iotawattpy.sensor import Sensor
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import diagnostic_entities, sensor
from custom_components.iotawatt.const import DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.icon import async_get_icons

COMPONENT = Path(sensor.__file__).parent
MAC = "AABBCCDDEEFF"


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


async def test_frequency_and_reactive_energy_keep_their_flash_icon(
    hass: HomeAssistant,
) -> None:
    """Hz and VARh sensors show mdi:flash, now through a translation key."""
    sensors = {
        "input_1": Sensor("1", "mains_hz", None, "Input", "Hz", 50.0, None, MAC),
        "input_2": Sensor("2", "pump_varh", None, "Input", "VARh", 3.0, None, MAC),
        "input_3": Sensor("3", "pump_watts", None, "Input", "Watts", 9.0, None, MAC),
    }
    entry = MockConfigEntry(domain=DOMAIN, title="IoTaWatt", data={"host": "x.local"})
    entry.add_to_hass(hass)
    # Hz and VARh sensors are off by default; the user has switched them on.
    registry = er.async_get(hass)
    for unique_id, object_id in (
        (f"{MAC}-input-1-Hz", "iotawatt_mains_hz"),
        (f"{MAC}-input-2-VARh", "iotawatt_pump_varh"),
    ):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=entry,
            suggested_object_id=object_id,
        )
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(sensors)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    hz = registry.async_get("sensor.iotawatt_mains_hz")
    varh = registry.async_get("sensor.iotawatt_pump_varh")
    watts = registry.async_get("sensor.iotawatt_pump_watts")
    # Entity IDs and names are unchanged.
    assert hz is not None
    assert varh is not None
    assert watts is not None
    assert hass.states.get(hz.entity_id).name == "IoTaWatt mains_hz"
    # The icon the user sees is unchanged...
    # ...but now comes from icons.json through a translation key, which is
    # how the frontend looks it up.
    assert hz.translation_key == "frequency"
    assert varh.translation_key == "reactive_energy"
    assert watts.translation_key is None
    icons = await async_get_icons(hass, "entity", integrations=[DOMAIN])
    sensor_icons = icons[DOMAIN]["sensor"]
    assert sensor_icons[hz.translation_key]["default"] == "mdi:flash"
    assert sensor_icons[varh.translation_key]["default"] == "mdi:flash"
    # Nothing sets an icon on the state itself, so the translation is used.
    assert "icon" not in hass.states.get(hz.entity_id).attributes


def test_no_icon_is_set_in_code() -> None:
    """Every entity description leaves ``icon`` to icons.json."""
    descriptions = [
        *sensor.ENTITY_DESCRIPTION_KEY_MAP.values(),
        *diagnostic_entities.SENSORS,
        *diagnostic_entities.BINARY_SENSORS,
    ]
    assert [d.key for d in descriptions if d.icon is not None] == []


def test_icons_json_holds_the_flash_icons() -> None:
    """icons.json maps the two translation keys to the icons users had."""
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    assert icons == {
        "entity": {
            "sensor": {
                "frequency": {"default": "mdi:flash"},
                "reactive_energy": {"default": "mdi:flash"},
            }
        }
    }
