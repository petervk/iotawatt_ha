"""The iotawatt integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .compat import async_check_library
from .coordinator import IotawattConfigEntry, IotawattUpdater
from .device_status import DeviceStatusUpdater
from .duplicate import async_check_duplicate, async_entry_removed
from .migrate import async_migrate_unique_ids, async_set_entry_unique_id
from .reactive_energy import async_restore_reactive_energy_statistics
from .retired import async_remove_retired_entities

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: IotawattConfigEntry) -> None:
    """Set up iotawatt from a config entry."""
    async_check_library(hass)
    coordinator = IotawattUpdater(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    mac = getattr(coordinator.api, "_macAddress", None)
    # Fork addition: a second entry for the same device stops here.
    async_check_duplicate(hass, entry, mac)
    entry.runtime_data = coordinator
    # Fork addition: the device's own status. A failure here never stops setup;
    # the status entities appear once a read succeeds.
    coordinator.device_status = DeviceStatusUpdater(hass, entry, coordinator)
    await coordinator.device_status.async_refresh()
    # Fork addition: entries made before the setup flow set a unique ID get one.
    async_set_entry_unique_id(hass, entry, mac)
    async_migrate_unique_ids(hass, entry, coordinator.data["sensors"])
    async_remove_retired_entities(hass, entry)
    # Fork addition: keep the history of reactive energy sensors (unit varh -> VARh).
    await async_restore_reactive_energy_statistics(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


async def async_unload_entry(hass: HomeAssistant, entry: IotawattConfigEntry) -> None:
    """Unload a config entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: IotawattConfigEntry) -> None:
    """Tidy up after an entry is removed."""
    async_entry_removed(hass, entry)
