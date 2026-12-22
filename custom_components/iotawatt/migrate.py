"""Unique ID migration for users coming from other IoTaWatt custom integrations.

kuralabs/iotawatt_ha 1.0.0 used ``{MAC}_{Type}_{name}`` for every sensor. This
integration uses Home Assistant core's ID format for inputs, so leaving this
fork for core only affects outputs.

Other forks kept core's input IDs but gave outputs their own format (read from
their source code, not copied from it):

- darek-margas/iotawatt_ha: ``{MAC}-output-{source name}``
- llamafilm/iotawatt-hacs and No-Signal/ha-iotawatt:
  ``{MAC}-output-{name}-{unit}``

Those output IDs are rewritten to this fork's ``{MAC}_Output_{name}``, so the
entities keep their entity ID, settings and history. Entities those forks had
and this one does not (lifetime, live, device status) are left alone.

Entries made before the setup flow set a unique ID have none. On setup they are
given the device's MAC address, as new entries are (docs/fixes.md). If another
entry already has that MAC, this one is left without. ``duplicate.py`` has by
then stopped it, unless the other entry is ignored or disabled.

The migration is safe to run on every start: it only rewrites registry entries
whose unique ID still has an old format, and it never deletes anything.
"""

import logging

from iotawattpy.sensor import Sensor

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN
from .unique_id import input_unique_id, output_unique_id

_LOGGER = logging.getLogger(__name__)


@callback
def async_migrate_unique_ids(
    hass: HomeAssistant, entry: ConfigEntry, sensors: dict[str, Sensor]
) -> None:
    """Rewrite unique IDs left by other integrations, using live sensor data."""
    mapping: dict[str, str] = {}
    for data in sensors.values():
        if data.getType() == "Input":
            # kuralabs/iotawatt_ha 1.0.0
            old_id = data.getSensorID()
            new_id = input_unique_id(data)
            if old_id != new_id:
                mapping[old_id] = new_id
        elif data.getType() == "Output":
            new_id = output_unique_id(data)
            mac = data.hub_mac_address
            for old_id in (
                # darek-margas/iotawatt_ha
                f"{mac}-output-{data.getSourceName()}",
                # llamafilm/iotawatt-hacs and No-Signal/ha-iotawatt
                f"{mac}-output-{data.getName()}-{data.getUnit()}",
            ):
                mapping[old_id] = new_id

    if not mapping:
        return

    registry = er.async_get(hass)
    for entity_entry in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity_entry.platform != DOMAIN or entity_entry.domain != "sensor":
            continue
        target_id = mapping.get(entity_entry.unique_id)
        if target_id is None:
            continue
        if registry.async_get_entity_id("sensor", DOMAIN, target_id) is not None:
            _LOGGER.warning(
                "Not migrating %s: unique ID %s is already used by another entity. "
                "Remove the duplicate entity manually",
                entity_entry.entity_id,
                target_id,
            )
            continue
        _LOGGER.info(
            "Migrating unique ID of %s from %s to %s",
            entity_entry.entity_id,
            entity_entry.unique_id,
            target_id,
        )
        registry.async_update_entity(entity_entry.entity_id, new_unique_id=target_id)


@callback
def async_set_entry_unique_id(
    hass: HomeAssistant, entry: ConfigEntry, mac: str | None
) -> None:
    """Give an entry without a unique ID the device's MAC address; never fails."""
    if entry.unique_id is not None or not mac:
        return
    mac = mac.upper()
    if any(
        other.unique_id == mac
        for other in hass.config_entries.async_entries(DOMAIN)
        if other.entry_id != entry.entry_id
    ):
        _LOGGER.info(
            "Not setting the unique ID of %s: an ignored or disabled entry uses "
            "this device's MAC address",
            entry.title,
        )
        return
    hass.config_entries.async_update_entry(entry, unique_id=mac)
