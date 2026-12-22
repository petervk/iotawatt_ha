"""Base class shared by every IoTaWatt entity (fork addition).

Home Assistant's ``common-modules`` rule asks for one base entity that holds
what all entities have in common: the coordinator link, ``has_entity_name`` and
the device they belong to. The device is found by the IoTaWatt's MAC address,
and its page links to the IoTaWatt's own web page at the stored host.
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import CONF_HOST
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
        # Build the device info in one go, never by item or attribute
        # assignment: it is a plain dict before Home Assistant 2026.12 and a
        # dataclass from then on, and the two disagree on item access.
        # Leave sw_version out when unknown: an explicit None would clear the
        # firmware version another entity of the device has already set.
        info: dict[str, Any] = {
            "connections": {(dr.CONNECTION_NETWORK_MAC, mac)},
            "manufacturer": "IoTaWatt",
            "model": "IoTaWatt",
        }
        if sw_version is not None:
            info["sw_version"] = sw_version
        if (entry := coordinator.config_entry) is not None:
            info["configuration_url"] = f"http://{entry.data[CONF_HOST]}"
        self._attr_device_info = dr.DeviceInfo(**info)
