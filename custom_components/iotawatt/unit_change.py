"""Follows a unit changed on the IoTaWatt without a restart.

Fork-only module (issue #195; core has the same problem). The library keeps a
sensor's key when its unit changes and only updates the unit, while an entity
picks its unit, device class and (for inputs) unique ID when it is created.
So the sensor platform replaces the entity, which leaves Home Assistant as a
restart would.

The device sometimes answers with damaged data, and the library stores what it
read even if the update then fails. So a new unit, or a new sensor, is only
acted on once two successful updates in a row agree on it (issue #234). Until
then an entity with another unit is unavailable. Then:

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

# The endings the library adds to a power sensor's key for its energy sensors.
_ENERGY_ENDINGS = ("_lifetime_energy", "_total_energy", "_energy")


def _source_key(key: str) -> str:
    """Return the key of the sensor an energy sensor was made from."""
    for ending in _ENERGY_ENDINGS:
        if key.endswith(ending):
            return key.removesuffix(ending)
    return key


def stale_energy_keys(sensors: dict[str, Sensor]) -> set[str]:
    """Return the energy sensors whose source is no longer in Watts.

    The source is found by key, not name: a damaged answer can leave an input
    with an energy sensor that carries another input's name.
    """
    return {
        key
        for key, sensor in sensors.items()
        if sensor.getSuffix() == ".wh"
        and (source := sensors.get(_source_key(key))) is not None
        and source.getUnit() != "Watts"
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
