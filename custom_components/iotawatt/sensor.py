"""Support for IoTaWatt Energy monitor."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import logging
from time import monotonic
from typing import override

from iotawattpy.sensor import Sensor

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
    UnitOfReactivePower,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.util import dt as dt_util

from .const import VOLT_AMPERE_REACTIVE_HOURS
from .coordinator import IotawattConfigEntry, IotawattUpdater
from .diagnostic_entities import async_add_status_entities
from .entity import IotawattEntity
from .limits import is_plausible, is_plausible_reset
from .unique_id import sensor_unique_id
from .unit_change import async_replace_entity

_LOGGER = logging.getLogger(__name__)

# Entities only read the coordinator's data, so updates need no limit.
PARALLEL_UPDATES = 0

# Seconds between two warnings about rejected readings of the same sensor.
REJECTION_WARNING_INTERVAL = 3600


@dataclass(frozen=True)
class IotaWattSensorEntityDescription(SensorEntityDescription):
    """Class describing IotaWatt sensor entities."""

    value: Callable[[float], StateType] | None = None


ENTITY_DESCRIPTION_KEY_MAP: dict[str, IotaWattSensorEntityDescription] = {
    "Amps": IotaWattSensorEntityDescription(
        key="Amps",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.CURRENT,
        entity_registry_enabled_default=False,
    ),
    "Hz": IotaWattSensorEntityDescription(
        key="Hz",
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.FREQUENCY,
        translation_key="frequency",
        entity_registry_enabled_default=False,
    ),
    "PF": IotaWattSensorEntityDescription(
        key="PF",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER_FACTOR,
        value=lambda value: value * 100,
        entity_registry_enabled_default=False,
    ),
    "Watts": IotaWattSensorEntityDescription(
        key="Watts",
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.POWER,
    ),
    "WattHours": IotaWattSensorEntityDescription(
        key="WattHours",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        state_class=SensorStateClass.TOTAL,
        device_class=SensorDeviceClass.ENERGY,
    ),
    "VA": IotaWattSensorEntityDescription(
        key="VA",
        native_unit_of_measurement=UnitOfApparentPower.VOLT_AMPERE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.APPARENT_POWER,
        entity_registry_enabled_default=False,
    ),
    "VAR": IotaWattSensorEntityDescription(
        key="VAR",
        native_unit_of_measurement=UnitOfReactivePower.VOLT_AMPERE_REACTIVE,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.REACTIVE_POWER,
        entity_registry_enabled_default=False,
    ),
    "VARh": IotaWattSensorEntityDescription(
        key="VARh",
        native_unit_of_measurement=VOLT_AMPERE_REACTIVE_HOURS,
        state_class=SensorStateClass.MEASUREMENT,
        translation_key="reactive_energy",
        entity_registry_enabled_default=False,
    ),
    "Volts": IotaWattSensorEntityDescription(
        key="Volts",
        native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        state_class=SensorStateClass.MEASUREMENT,
        device_class=SensorDeviceClass.VOLTAGE,
        entity_registry_enabled_default=False,
    ),
}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: IotawattConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add sensors for passed config_entry in HA."""
    coordinator = config_entry.runtime_data
    # Fork change: keeps the entity too, to replace it when its unit changes
    # (see unit_change.py).
    created: dict[str, IotaWattSensor] = {}

    @callback
    def _create_entity(key: str) -> IotaWattSensor:
        """Create a sensor entity."""
        data = coordinator.data["sensors"][key]
        description = ENTITY_DESCRIPTION_KEY_MAP.get(
            data.getUnit(), IotaWattSensorEntityDescription(key="base_sensor")
        )

        created[key] = IotaWattSensor(
            coordinator=coordinator,
            key=key,
            entity_description=description,
        )
        return created[key]

    async_add_entities(_create_entity(key) for key in coordinator.data["sensors"])
    # Fork change: the new sensors and units the last successful update
    # reported, waiting for the next one to agree (see unit_change.py).
    pending: dict[str, str] = {}

    @callback
    def new_data_received() -> None:
        """Check for new sensors."""
        # Fork change: a failed update can leave damaged data behind.
        if not coordinator.last_update_success:
            return
        sensors = coordinator.data["sensors"]
        # Forget sensors that are gone, so one that comes back is created again.
        for key in created.keys() - sensors.keys():
            entity = created.pop(key)
            # Fork change: see unit_change.py. Not deleted, only unloaded.
            if key in coordinator.stale_energy:
                async_replace_entity(hass, entity, None, async_add_entities)
        # Fork change: see unit_change.py. A new unit needs a new entity, and
        # neither is created until two updates in a row agree.
        changed = {
            key: data.getUnit()
            for key, data in sensors.items()
            if key not in created or created[key].unit_changed
        }
        confirmed = [key for key, unit in changed.items() if pending.get(key) == unit]
        pending.clear()
        pending.update(changed)
        entities = []
        for key in confirmed:
            if old := created.get(key):
                async_replace_entity(hass, old, _create_entity(key), async_add_entities)
            else:
                entities.append(_create_entity(key))
        async_add_entities(entities)

    coordinator.async_add_listener(new_data_received)
    # Fork addition: diagnostic sensors of the device itself.
    async_add_status_entities(config_entry, async_add_entities, sensors=True)


class IotaWattSensor(IotawattEntity[IotawattUpdater], SensorEntity):
    """Defines a IoTaWatt Energy Sensor."""

    entity_description: IotaWattSensorEntityDescription

    def __init__(
        self,
        coordinator: IotawattUpdater,
        key: str,
        entity_description: IotaWattSensorEntityDescription,
    ) -> None:
        """Initialize the sensor."""
        self._key = key
        data = coordinator.data["sensors"][key]
        self._unit = data.getUnit()
        super().__init__(coordinator, data.hub_mac_address)
        # Fork change: outputs also get a unique ID (and so a device); see
        # unique_id.py. Inputs are identical to Home Assistant core.
        self._attr_unique_id = sensor_unique_id(data)
        self.entity_description = entity_description
        self._last_rejection_warning: float | None = None
        self._update_last_reset()

    @property
    def _sensor_data(self) -> Sensor:
        """Return sensor data."""
        return self.coordinator.data["sensors"][self._key]

    @property
    def unit_changed(self) -> bool:
        """Return True once the device reports another unit for this sensor."""
        data = self.coordinator.data["sensors"].get(self._key)
        return data is not None and data.getUnit() != self._unit

    @property
    @override
    def name(self) -> str | None:
        """Return name of the entity."""
        return self._sensor_data.getName()

    @property
    @override
    def available(self) -> bool:
        """Return False while the device's answer does not fit this sensor."""
        return (
            super().available
            and not self.coordinator.missing.is_missing(self._key)
            # Fork change: never a number with the wrong unit (unit_change.py).
            and not self.unit_changed
        )

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        # Fork change: see unit_change.py. After a failed update, or with
        # another unit, only write that the sensor is unavailable.
        if not self.coordinator.last_update_success or self.unit_changed:
            super()._handle_coordinator_update()
            return
        # This entity is being unloaded.
        if self._key in self.coordinator.stale_energy:
            return

        if self._key not in self.coordinator.data["sensors"]:
            if self._attr_unique_id:
                er.async_get(self.hass).async_remove(self.entity_id)
            else:
                self.hass.async_create_task(self.async_remove())
            return

        self._update_last_reset()
        super()._handle_coordinator_update()

    def _update_last_reset(self) -> None:
        """Set last_reset from the start of the IoTaWatt query period."""
        # Fork change: only for sensors with state class total (Home Assistant
        # refuses last_reset on any other), and an impossible reset time is not
        # passed on (see ``limits.py``): a reset time that changes makes the
        # statistics add the sensor's whole value. The last good one is kept;
        # the reading itself is rejected in ``native_value``.
        if (
            self.state_class == SensorStateClass.TOTAL
            and (begin := self._sensor_data.getBegin())
            and (last_reset := self._plausible_reset(begin))
        ):
            self._attr_last_reset = last_reset

    @staticmethod
    def _plausible_reset(begin: object) -> datetime | None:
        """Return the reset time the device reported, or None if impossible."""
        if not isinstance(begin, str):
            return None
        try:
            reset = dt_util.parse_datetime(begin)
        except ValueError:
            return None
        if not is_plausible_reset(reset, dt_util.utcnow()):
            return None
        return reset

    @property
    @override
    def extra_state_attributes(self) -> dict[str, str]:
        """Return the extra state attributes of the entity."""
        data = self._sensor_data
        attrs = {"type": data.getType()}
        if attrs["type"] == "Input":
            attrs["channel"] = data.getChannel()

        return attrs

    @property
    @override
    def native_value(self) -> StateType:
        """Return the state of the sensor.

        An impossible reading or reset time (see ``limits.py``) is not passed
        on: the sensor is unknown until the next good poll.
        """
        data = self._sensor_data
        raw = data.getValue()
        if not is_plausible(data.getUnit(), raw):
            self._warn_rejected(f"{data.getUnit()} reading", raw)
            return None
        # An energy reading that comes with an impossible reset time cannot be
        # trusted either.
        if (
            self.state_class == SensorStateClass.TOTAL
            and (begin := data.getBegin())
            and self._plausible_reset(begin) is None
        ):
            self._warn_rejected("reset time", begin)
            return None

        if raw is not None and (func := self.entity_description.value):
            return func(raw)

        return raw

    def _warn_rejected(self, what: str, raw: object) -> None:
        """Log a rejected reading, at most once per hour for each sensor."""
        now = monotonic()
        last = self._last_rejection_warning
        if last is not None and now - last < REJECTION_WARNING_INTERVAL:
            return
        self._last_rejection_warning = now
        _LOGGER.warning(
            "Ignoring impossible %s %r from IoTaWatt sensor %s; "
            "the sensor is unknown until the next valid reading",
            what,
            raw,
            self._sensor_data.getName(),
        )
