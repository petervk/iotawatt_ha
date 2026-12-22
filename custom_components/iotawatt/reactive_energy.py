"""Renames the unit of reactive energy statistics from ``varh`` back to ``VARh``.

Fork-only module. 2.11.0 and 2.11.1 gave the reactive energy sensors Home
Assistant's ``reactive_energy`` device class (unit ``varh``) and renamed their
recorded statistics to match. That device class does not allow the state class
``measurement``, which these readings need, so the sensors are set up as in core
again (no device class, unit ``VARh``). Home Assistant would treat the changed
spelling as a different unit and show a "units changed" notice, so the unit of
those statistics is renamed before the sensors start, and their history is kept
as it is.

Only statistics of this entry's VARh sensors that are recorded as ``varh`` are
touched, and only until one check has succeeded. A failure is logged and never
stops setup. Delete this module (and its call in ``__init__.py``) once nobody
can still be upgrading from 2.11.x.
"""

import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    async_update_statistics_metadata,
    get_metadata,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN, VOLT_AMPERE_REACTIVE_HOURS
from .coordinator import IotawattConfigEntry
from .unique_id import sensor_unique_id

_LOGGER = logging.getLogger(__name__)

OLD_UNIT = "varh"
# Set in the entry's data once the statistics have been checked.
CHECKED = "varh_statistics_checked"


async def async_restore_reactive_energy_statistics(
    hass: HomeAssistant, entry: IotawattConfigEntry
) -> None:
    """Rename ``varh`` to ``VARh`` on the recorded statistics of this entry."""
    if entry.data.get(CHECKED) or "recorder" not in hass.config.components:
        return
    registry = er.async_get(hass)
    statistic_ids = {
        entity_id
        for sensor in entry.runtime_data.data["sensors"].values()
        if sensor.getUnit() == VOLT_AMPERE_REACTIVE_HOURS
        and (unique_id := sensor_unique_id(sensor))
        and (
            entity_id := registry.async_get_entity_id(
                Platform.SENSOR, DOMAIN, unique_id
            )
        )
    }
    if not statistic_ids:
        return
    try:
        metadata = await get_instance(hass).async_add_executor_job(
            lambda: get_metadata(hass, statistic_ids=statistic_ids)
        )
        for statistic_id, (_, meta) in metadata.items():
            if meta["unit_of_measurement"] != OLD_UNIT:
                continue
            _LOGGER.debug(
                "Renaming the unit of %s statistics from varh to VARh", statistic_id
            )
            async_update_statistics_metadata(
                hass,
                statistic_id,
                new_unit_class=None,
                new_unit_of_measurement=VOLT_AMPERE_REACTIVE_HOURS,
            )
    except Exception:
        _LOGGER.exception(
            "Could not check the statistics of the VARh sensors; "
            "trying again at the next start"
        )
        return
    hass.config_entries.async_update_entry(entry, data={**entry.data, CHECKED: True})
