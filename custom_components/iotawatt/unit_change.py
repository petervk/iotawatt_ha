"""Follows a unit changed on the IoTaWatt without a restart.

Fork-only module (issue #195; core has the same problem). The library keeps a
sensor's key when its unit changes and only updates the unit, while an entity
picks its unit, device class and (for inputs) unique ID when it is created.
So the sensor platform replaces the entity, which leaves Home Assistant as a
restart would:

* An output keeps its unique ID, so the same registry entry gets the new unit.
* An input's unique ID contains the unit, so it gets a new entity. The old one
  stays, unavailable.
* The library also keeps the energy sensors of a sensor that is no longer in
  Watts. A restart would not create them, so they are unloaded (not deleted)
  and come back if the unit returns to Watts.

Delete this module once core or the library handles a changed unit.
"""

from iotawattpy.sensor import Sensor

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback


def stale_energy_keys(sensors: dict[str, Sensor]) -> set[str]:
    """Return the energy sensors whose source is no longer in Watts."""
    not_power = {
        (sensor.getType(), sensor.getBaseName())
        for sensor in sensors.values()
        if sensor.getSuffix() is None and sensor.getUnit() != "Watts"
    }
    return {
        key
        for key, sensor in sensors.items()
        if sensor.getSuffix() == ".wh"
        and (sensor.getType(), sensor.getBaseName()) in not_power
    }


def async_replace_entity(
    hass: HomeAssistant,
    old: Entity,
    new: Entity | None,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Unload ``old`` (keeping its registry entry), then add ``new``."""

    async def _replace() -> None:
        # A disabled entity was never added, so there is nothing to unload.
        if old.hass is not None:
            await old.async_remove()
        if new is not None:
            async_add_entities([new])

    hass.async_create_task(_replace())
