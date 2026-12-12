"""Restart button for the IoTaWatt (fork addition).

Sends the device's own ``/command?restart`` request (needs the admin login).
It is off until the user turns it on, and it is the only ``/command`` action
the fork offers: the others delete logs or are calibration tools. The device
answers first and restarts half a second later.
"""

from __future__ import annotations

from typing import override

import httpx2

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONNECTION_ERRORS
from .coordinator import IotawattConfigEntry, IotawattUpdater

RESTART_PATH = "/command?restart"

<<<<<<< HEAD
=======
# The button sends a command to the device: run one press at a time.
PARALLEL_UPDATES = 1

>>>>>>> origin/main

class RestartButton(CoordinatorEntity[IotawattUpdater], ButtonEntity):
    """Restarts the IoTaWatt. Off by default."""

    _attr_has_entity_name = True
    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "restart"

    def __init__(self, coordinator: IotawattUpdater, mac: str) -> None:
        """Attach to the IoTaWatt's device (found by its MAC address)."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{mac}-command-restart"
        self._attr_device_info = dr.DeviceInfo(
            connections={(dr.CONNECTION_NETWORK_MAC, mac)},
            manufacturer="IoTaWatt",
            model="IoTaWatt",
        )

    @override
    async def async_press(self) -> None:
        """Ask the device to restart."""
        api = self.coordinator.api
        connection = getattr(api, "_connection", None)
        if connection is None:
            raise HomeAssistantError("This library version cannot restart the device")
        try:
            response = await connection.get(
                f"http://{api._ip}{RESTART_PATH}", api._username, api._password
            )
            response.raise_for_status()
        except httpx2.HTTPStatusError as err:
            if err.response.status_code in (401, 403):
                raise HomeAssistantError(
                    "The IoTaWatt refused the restart: it needs the admin password"
                ) from err
            raise HomeAssistantError(
                f"The IoTaWatt refused the restart: {err}"
            ) from err
        except CONNECTION_ERRORS as err:
            raise HomeAssistantError(f"Could not reach the IoTaWatt: {err!r}") from err


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IotawattConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the restart button, using the MAC address of any power sensor."""
    coordinator = entry.runtime_data
    sensors = coordinator.data["sensors"] if coordinator.data else {}
    for sensor in sensors.values():
        async_add_entities([RestartButton(coordinator, sensor.hub_mac_address)])
        return
