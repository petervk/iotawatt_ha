"""Base class shared by every IoTaWatt entity (fork addition).

Home Assistant's ``common-modules`` rule asks for one base entity that holds
what all entities have in common: the coordinator link, ``has_entity_name`` and
the device they belong to. The device is found by the IoTaWatt's MAC address.
"""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)


class IotawattEntity[CoordinatorT: DataUpdateCoordinator[Any]](
    CoordinatorEntity[CoordinatorT]
):
    """An entity of the IoTaWatt device, named after the device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: CoordinatorT,
        mac: str,
        *,
        sw_version: str | None = None,
    ) -> None:
        """Attach to the IoTaWatt's device (found by its MAC address)."""
        super().__init__(coordinator)
        self._attr_device_info = dr.DeviceInfo(
            connections={(dr.CONNECTION_NETWORK_MAC, mac)},
            manufacturer="IoTaWatt",
            model="IoTaWatt",
        )
        # Leave the key out when unknown: an explicit None would clear the
        # firmware version another entity of the device has already set.
        if sw_version is not None:
            self._attr_device_info["sw_version"] = sw_version
