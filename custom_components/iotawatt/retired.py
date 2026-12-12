"""Removes diagnostic entities that were folded away after version 2.9.x.

Fork-only module. Versions 2.8.0 to 2.9.x created some diagnostic entities
that overlapped or described settings that never change (uptime, the second
data log delay, the password flags and so on). From the next release their values are
attributes of other sensors or are in the diagnostics download. Home Assistant
would keep the old entries as "no longer provided" ones, so they are deleted
here, once per start. Only entities of this integration whose unique ID is one
of the retired ones are touched; power sensors and every diagnostic entity that
still exists are left alone.

Delete this module (and its call in ``__init__.py``) once nobody can still be
upgrading from 2.9.x or older.
"""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .coordinator import IotawattConfigEntry

# Keys (the part of the unique ID after ``-status-``) that no longer exist.
RETIRED_KEYS = frozenset(
    {
        "uptime",
        "wifi_channel",
        "current_datalog_delay",
        "current_datalog_size",
        "history_datalog_start",
        "channel_rate",
        "update_channel",
        "timezone_offset",
        "daylight_saving",
        "admin_password_set",
        "user_password_set",
        "local_access",
    }
)


def _is_retired(unique_id: str) -> bool:
    """Return True if the unique ID belongs to a retired status entity."""
    _, found, key = unique_id.partition("-status-")
    if not found:
        return False
    return (
        key in RETIRED_KEYS
        # one per uploader, and one per integration data log
        or (key.startswith("uploader_") and key.endswith("_message"))
        or (key.startswith("datalog_") and key.endswith("_size"))
    )


def async_remove_retired_entities(
    hass: HomeAssistant, entry: IotawattConfigEntry
) -> None:
    """Delete the retired entities of this config entry from the registry."""
    registry = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if _is_retired(entity.unique_id):
            registry.async_remove(entity.entity_id)
