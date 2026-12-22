"""Tests for migrating output IDs from darek-margas, llamafilm and No-Signal."""

from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.migrate import async_migrate_unique_ids
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

MAC = "AABBCCDDEEFF"
INPUT_ID = f"{MAC}-input-14-Watts"


def _live_sensors() -> dict[str, Sensor]:
    return {
        "input_14": Sensor("14", "solar", None, "Input", "Watts", 1.0, None, MAC),
        "output_grid": Sensor(
            "N/A", "grid_import", None, "Output", "Watts", 1.0, None, MAC
        ),
        "output_grid_total_energy": Sensor(
            "N/A", "grid_import", ".wh", "Output", "WattHours", 1.0, None, MAC, True
        ),
    }


# Registry entries as each fork leaves them: power, daily energy, and one entity
# this fork does not have (lifetime or live), which must be left alone.
FORKS = {
    "darek-margas": (
        f"{MAC}-output-grid_import",
        f"{MAC}-output-grid_import.wh",
        f"{MAC}-output-grid_import.wh-lifetime",
    ),
    "llamafilm": (
        f"{MAC}-output-grid_import-Watts",
        f"{MAC}-output-grid_import.wh-WattHours",
        f"{MAC}-output-grid_import.wh_last-WattHours",
    ),
    "No-Signal": (
        f"{MAC}-output-grid_import-Watts",
        f"{MAC}-output-grid_import.wh-WattHours",
        f"{MAC}-output-grid_import-Watts-live",
    ),
}


@pytest.mark.parametrize("fork", FORKS)
async def test_outputs_are_migrated(hass: HomeAssistant, fork: str) -> None:
    """Output entities keep their entity ID; extras and inputs are untouched."""
    power, energy, extra = FORKS[fork]
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iotawatt.local"})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for unique_id, object_id in (
        (power, "grid_import"),
        (energy, "grid_import_wh"),
        (extra, "grid_import_extra"),
        (INPUT_ID, "solar"),
    ):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=entry,
            suggested_object_id=object_id,
        )

    async_migrate_unique_ids(hass, entry, _live_sensors())

    def unique_id_of(entity_id: str) -> str:
        return registry.async_get(entity_id).unique_id

    assert unique_id_of("sensor.grid_import") == f"{MAC}_Output_grid_import"
    assert unique_id_of("sensor.grid_import_wh") == f"{MAC}_Output_grid_import.wh"
    assert unique_id_of("sensor.grid_import_extra") == extra
    assert unique_id_of("sensor.solar") == INPUT_ID

    # Running again changes nothing.
    async_migrate_unique_ids(hass, entry, _live_sensors())
    assert unique_id_of("sensor.grid_import") == f"{MAC}_Output_grid_import"


@pytest.mark.expect_log(r"Not migrating sensor\.\w+: unique ID \S+ is already used")
async def test_existing_fork_entity_is_not_overwritten(
    hass: HomeAssistant, caplog
) -> None:
    """If this fork's entity already exists, the old one is left and logged."""
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iotawatt.local"})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    for unique_id, object_id in (
        (f"{MAC}-output-grid_import", "old_grid_import"),
        (f"{MAC}_Output_grid_import", "grid_import"),
    ):
        registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=entry,
            suggested_object_id=object_id,
        )

    async_migrate_unique_ids(hass, entry, _live_sensors())

    assert (
        registry.async_get("sensor.old_grid_import").unique_id
        == f"{MAC}-output-grid_import"
    )
    assert "already used by another entity" in caplog.text
