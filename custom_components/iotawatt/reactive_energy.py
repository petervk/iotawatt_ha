"""Renames the unit of old reactive energy statistics from ``VARh`` to ``varh``.

Fork-only module. The reactive energy sensors used the unit text ``VARh`` and
no device class. They now use Home Assistant's ``reactive_energy`` device class,
whose unit is ``varh`` (same quantity, only the spelling differs). Home Assistant
would treat the new unit as a different one and show a "units changed" notice
for every sensor that has recorded statistics, so the unit of those statistics
is renamed before the sensors start, and their history is kept as it is.

Only statistics of this integration's own sensors that are recorded as ``VARh``
are touched. Delete this module (and its call in ``__init__.py``) once nobody
can still be upgrading from 2.10.x or older.
"""

import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    async_update_statistics_metadata,
    get_metadata,
)
from homeassistant.const import UnitOfReactiveEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_conversion import ReactiveEnergyConverter

from .coordinator import IotawattConfigEntry

_LOGGER = logging.getLogger(__name__)

OLD_UNIT = "VARh"


async def async_rename_reactive_energy_statistics(
    hass: HomeAssistant, entry: IotawattConfigEntry
) -> None:
    """Rename ``VARh`` to ``varh`` on the recorded statistics of this entry."""
    if "recorder" not in hass.config.components:
        return
    statistic_ids = {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if entity.domain == "sensor"
    }
    if not statistic_ids:
        return
    metadata = await get_instance(hass).async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids=statistic_ids)
    )
    for statistic_id, (_, meta) in metadata.items():
        if meta["unit_of_measurement"] != OLD_UNIT:
            continue
        _LOGGER.debug(
            "Renaming the unit of %s statistics from VARh to varh", statistic_id
        )
        async_update_statistics_metadata(
            hass,
            statistic_id,
            new_unit_class=ReactiveEnergyConverter.UNIT_CLASS,
            new_unit_of_measurement=UnitOfReactiveEnergy.VOLT_AMPERE_REACTIVE_HOUR,
        )
