"""Binary sensors for the IoTaWatt itself (fork addition)."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import IotawattConfigEntry
from .diagnostic_entities import (
    async_add_connectivity_entity,
    async_add_status_entities,
)

# Entities only read the coordinator's data, so updates need no limit.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IotawattConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the connection and clock battery sensors."""
    async_add_connectivity_entity(entry, async_add_entities)
    async_add_status_entities(entry, async_add_entities, sensors=False)
