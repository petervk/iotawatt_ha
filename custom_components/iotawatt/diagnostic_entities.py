"""Diagnostic sensors for the IoTaWatt itself (see ``device_status.py``).

Fork addition, kept apart from the core-derived ``sensor.py`` so it can be
offered to Home Assistant core on its own.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    UnitOfFrequency,
    UnitOfInformation,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import IotawattConfigEntry, IotawattUpdater
from .device_status import DeviceStatus, DeviceStatusUpdater

# Longest text a sensor state may have.
MAX_STATE_LENGTH = 255


def _time(epoch: int | None) -> datetime | None:
    """Return epoch seconds as a time, or None."""
    return datetime.fromtimestamp(epoch, UTC) if epoch is not None else None


def _log_delay(status: DeviceStatus, log_id: str) -> int | None:
    """Seconds between the device clock and the newest record of a log."""
    log = status.datalog(log_id)
    if log is None or log.last is None or status.current_time is None:
        return None
    return max(0, status.current_time - log.last)


def _log_value(log_id: str, field: str) -> Callable[[DeviceStatus], int | None]:
    """Return a getter for one field of one data log."""

    def value(status: DeviceStatus) -> int | None:
        log = status.datalog(log_id)
        return getattr(log, field) if log is not None else None

    return value


@dataclass(frozen=True, kw_only=True)
class StatusSensorDescription(SensorEntityDescription):
    """A sensor fed by the device status."""

    value: Callable[[DeviceStatus], StateType | datetime]


@dataclass(frozen=True, kw_only=True)
class StatusBinarySensorDescription(BinarySensorEntityDescription):
    """A binary sensor fed by the device status."""

    value: Callable[[DeviceStatus], bool | None]


SENSORS: tuple[StatusSensorDescription, ...] = (
    StatusSensorDescription(
        key="last_restart",
        translation_key="last_restart",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: (
            datetime.fromtimestamp(s.start_time, UTC)
            if s.start_time is not None
            else None
        ),
    ),
    StatusSensorDescription(
        key="uptime",
        translation_key="uptime",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.DAYS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.run_seconds,
    ),
    StatusSensorDescription(
        key="wifi_signal",
        translation_key="wifi_signal",
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        native_unit_of_measurement="dBm",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: s.rssi,
    ),
    StatusSensorDescription(
        key="wifi_connected_since",
        translation_key="wifi_connected_since",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: (
            datetime.fromtimestamp(s.wifi_connected, UTC)
            if s.wifi_connected is not None
            else None
        ),
    ),
    StatusSensorDescription(
        key="wifi_ssid",
        translation_key="wifi_ssid",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: s.ssid,
    ),
    StatusSensorDescription(
        key="ip_address",
        translation_key="ip_address",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: s.ip_address,
    ),
    StatusSensorDescription(
        key="wifi_channel",
        translation_key="wifi_channel",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.wifi_channel,
    ),
    StatusSensorDescription(
        key="free_memory",
        translation_key="free_memory",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: s.free_memory,
    ),
    StatusSensorDescription(
        key="datalog_delay",
        translation_key="datalog_delay",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: s.datalog_delay,
    ),
    StatusSensorDescription(
        key="line_frequency",
        translation_key="line_frequency",
        device_class=SensorDeviceClass.FREQUENCY,
        native_unit_of_measurement=UnitOfFrequency.HERTZ,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.frequency,
    ),
    # Everything below is off until the user turns it on.
    StatusSensorDescription(
        key="current_datalog_delay",
        translation_key="current_datalog_delay",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: _log_delay(s, "Current"),
    ),
    StatusSensorDescription(
        key="current_datalog_size",
        translation_key="current_datalog_size",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.MEGABYTES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=_log_value("Current", "size"),
    ),
    StatusSensorDescription(
        key="history_datalog_size",
        translation_key="history_datalog_size",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.MEGABYTES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=_log_value("History", "size"),
    ),
    StatusSensorDescription(
        key="history_datalog_start",
        translation_key="history_datalog_start",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: _time(_log_value("History", "first")(s)),
    ),
    StatusSensorDescription(
        key="cycle_rate",
        translation_key="cycle_rate",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.cycle_rate,
    ),
    StatusSensorDescription(
        key="channel_rate",
        translation_key="channel_rate",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.channel_rate,
    ),
    StatusSensorDescription(
        key="update_channel",
        translation_key="update_channel",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.update_class,
    ),
    StatusSensorDescription(
        key="timezone_offset",
        translation_key="timezone_offset",
        native_unit_of_measurement=UnitOfTime.HOURS,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.timezone_offset,
    ),
)

BINARY_SENSORS: tuple[StatusBinarySensorDescription, ...] = (
    StatusBinarySensorDescription(
        key="clock_battery_low",
        translation_key="clock_battery_low",
        device_class=BinarySensorDeviceClass.BATTERY,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: s.low_battery,
    ),
    StatusBinarySensorDescription(
        key="daylight_saving",
        translation_key="daylight_saving",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.dst_allowed,
    ),
    StatusBinarySensorDescription(
        key="admin_password_set",
        translation_key="admin_password_set",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.admin_password_set,
    ),
    StatusBinarySensorDescription(
        key="user_password_set",
        translation_key="user_password_set",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.user_password_set,
    ),
    StatusBinarySensorDescription(
        key="local_access",
        translation_key="local_access",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda s: s.local_access,
    ),
)


def _uploader_field(uploader_id: str, field: str) -> Callable[[DeviceStatus], Any]:
    """Return a getter for one field of one uploader."""

    def value(status: DeviceStatus) -> Any:
        for uploader in status.uploaders:
            if uploader.id == uploader_id:
                return getattr(uploader, field)
        return None

    return value


def uploader_descriptions(uploader_id: str) -> tuple[StatusSensorDescription, ...]:
    """Return the sensors of one uploader (they exist once it is configured)."""
    status = _uploader_field(uploader_id, "status")
    last_post = _uploader_field(uploader_id, "last_post")
    message = _uploader_field(uploader_id, "message")
    return (
        StatusSensorDescription(
            key=f"uploader_{uploader_id}_status",
            translation_key="uploader_status",
            device_class=SensorDeviceClass.ENUM,
            options=["running", "stopped"],
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            value=status,
        ),
        StatusSensorDescription(
            key=f"uploader_{uploader_id}_last_post",
            translation_key="uploader_last_post",
            device_class=SensorDeviceClass.TIMESTAMP,
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            value=lambda s: _time(last_post(s)),
        ),
        StatusSensorDescription(
            key=f"uploader_{uploader_id}_message",
            translation_key="uploader_message",
            entity_category=EntityCategory.DIAGNOSTIC,
            entity_registry_enabled_default=False,
            value=lambda s: m[:MAX_STATE_LENGTH] if (m := message(s)) else None,
        ),
    )


def integration_log_description(log_id: str) -> StatusSensorDescription:
    """Return the size sensor of one integration log (one per integration)."""
    return StatusSensorDescription(
        key=f"datalog_{log_id}_size",
        translation_key="integration_datalog_size",
        device_class=SensorDeviceClass.DATA_SIZE,
        native_unit_of_measurement=UnitOfInformation.BYTES,
        suggested_unit_of_measurement=UnitOfInformation.MEGABYTES,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=_log_value(log_id, "size"),
    )


def dynamic_descriptions(
    status: DeviceStatus,
) -> list[tuple[str, StatusSensorDescription]]:
    """Return (uploader or log name, sensor) for what the device reports."""
    found: list[tuple[str, StatusSensorDescription]] = []
    for uploader in status.uploaders:
        found += [(uploader.id, d) for d in uploader_descriptions(uploader.id)]
    for log in status.datalogs:
        if log.id not in ("Current", "History"):
            found.append((log.id, integration_log_description(log.id)))
    return found


class ConnectivityBinarySensor(CoordinatorEntity[IotawattUpdater], BinarySensorEntity):
    """On while the last power poll reached the IoTaWatt.

    Unlike the other status entities it never goes unavailable: when the
    device cannot be reached it shows *off* ("Disconnected"), so the history
    records every outage.
    """

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "connectivity"

    def __init__(self, coordinator: IotawattUpdater, mac: str) -> None:
        """Attach to the IoTaWatt's device (found by its MAC address)."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{mac}-status-connectivity"
        self._attr_device_info = dr.DeviceInfo(
            connections={(dr.CONNECTION_NETWORK_MAC, mac)},
            manufacturer="IoTaWatt",
            model="IoTaWatt",
        )

    @property
    @override
    def available(self) -> bool:
        """Always available: an unreachable device is the state *off*."""
        return True

    @property
    @override
    def is_on(self) -> bool:
        """Return True if the last poll of the power readings succeeded."""
        return self.coordinator.last_update_success


@callback
def async_add_connectivity_entity(
    entry: IotawattConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the connectivity sensor, using the MAC address of any power sensor."""
    coordinator = entry.runtime_data
    sensors = coordinator.data["sensors"] if coordinator.data else {}
    for sensor in sensors.values():
        async_add_entities(
            [ConnectivityBinarySensor(coordinator, sensor.hub_mac_address)]
        )
        return


class _StatusEntity(CoordinatorEntity[DeviceStatusUpdater]):
    """Shared parts of the status entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: DeviceStatusUpdater, key: str, mac: str) -> None:
        """Attach to the IoTaWatt's device (found by its MAC address)."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{mac}-status-{key}"
        self._attr_device_info = dr.DeviceInfo(
            connections={(dr.CONNECTION_NETWORK_MAC, mac)},
            manufacturer="IoTaWatt",
            model="IoTaWatt",
            sw_version=(
                coordinator.data.firmware if coordinator.data is not None else None
            ),
        )

    @property
    def _status(self) -> DeviceStatus | None:
        return self.coordinator.data


class StatusSensor(_StatusEntity, SensorEntity):
    """A diagnostic sensor of the IoTaWatt."""

    entity_description: StatusSensorDescription

    def __init__(
        self,
        coordinator: DeviceStatusUpdater,
        description: StatusSensorDescription,
        mac: str,
        item: str | None = None,
    ) -> None:
        """Initialize; ``item`` names the uploader or log of a per-item sensor."""
        super().__init__(coordinator, description.key, mac)
        self.entity_description = description
        if item is not None:
            self._attr_translation_placeholders = {"item": item}

    @property
    @override
    def native_value(self) -> StateType | datetime:
        """Return the value, or None if the device did not report it."""
        status = self._status
        return self.entity_description.value(status) if status else None


class StatusBinarySensor(_StatusEntity, BinarySensorEntity):
    """A diagnostic on/off sensor of the IoTaWatt."""

    entity_description: StatusBinarySensorDescription

    def __init__(
        self,
        coordinator: DeviceStatusUpdater,
        description: StatusBinarySensorDescription,
        mac: str,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, description.key, mac)
        self.entity_description = description

    @property
    @override
    def is_on(self) -> bool | None:
        """Return the state, or None if the device did not report it."""
        status = self._status
        return self.entity_description.value(status) if status else None


@callback
def async_add_status_entities(
    entry: IotawattConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    sensors: bool,
) -> None:
    """Add the status entities once the first status answer has arrived.

    Per-uploader and per-integration-log sensors are added whenever a later
    answer shows one that is new.

    ``sensors`` picks the sensor platform (True) or the binary sensor platform.
    Nothing is added when the device never answered (the status read failed or
    the library is not supported); the entities appear after a later read.
    """
    coordinator = entry.runtime_data.device_status
    if coordinator is None:
        return
    added = False
    known: set[str] = set()

    @callback
    def _add() -> None:
        nonlocal added
        status = coordinator.data
        if status is None or status.mac is None:
            return
        mac = status.mac
        new_entities: list[StatusSensor | StatusBinarySensor] = []
        if not added:
            added = True
            if sensors:
                new_entities += [StatusSensor(coordinator, d, mac) for d in SENSORS]
            else:
                new_entities += [
                    StatusBinarySensor(coordinator, d, mac) for d in BINARY_SENSORS
                ]
        if sensors:
            # Uploaders and integration logs depend on the device's setup, so
            # they are added as they show up in an answer.
            for item, description in dynamic_descriptions(status):
                if description.key not in known:
                    known.add(description.key)
                    new_entities.append(
                        StatusSensor(coordinator, description, mac, item)
                    )
        if new_entities:
            async_add_entities(new_entities)

    _add()
    entry.async_on_unload(coordinator.async_add_listener(_add))
