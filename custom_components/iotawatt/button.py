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
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONNECTION_ERRORS, DOMAIN
from .coordinator import IotawattConfigEntry, IotawattUpdater
from .entity import IotawattEntity

RESTART_PATH = "/command?restart"

# The button sends a command to the device: run one press at a time.
PARALLEL_UPDATES = 1


class RestartButton(IotawattEntity[IotawattUpdater], ButtonEntity):
    """Restarts the IoTaWatt. Off by default."""

    _attr_device_class = ButtonDeviceClass.RESTART
    _attr_entity_category = EntityCategory.CONFIG
    _attr_entity_registry_enabled_default = False
    _attr_translation_key = "restart"

    def __init__(self, coordinator: IotawattUpdater, mac: str) -> None:
        """Attach to the IoTaWatt's device (found by its MAC address)."""
        super().__init__(coordinator, mac)
        self._attr_unique_id = f"{mac}-command-restart"

    @override
    async def async_press(self) -> None:
        """Ask the device to restart."""
        api = self.coordinator.api
        connection = getattr(api, "_connection", None)
        if api is None or connection is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="restart_unsupported"
            )
        try:
            response = await connection.get(
                f"http://{api._ip}{RESTART_PATH}", api._username, api._password
            )
            response.raise_for_status()
        except httpx2.HTTPStatusError as err:
            if err.response.status_code in (401, 403):
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="restart_needs_admin"
                ) from err
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="restart_refused",
                translation_placeholders={"error": str(err)},
            ) from err
        except CONNECTION_ERRORS as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="restart_unreachable",
                translation_placeholders={"error": repr(err)},
            ) from err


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
