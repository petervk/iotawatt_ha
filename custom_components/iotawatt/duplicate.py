"""Stop a second entry for an IoTaWatt that already has one (fork addition).

Entries made before the setup flow set a unique ID could point at the same
device twice. Unique IDs contain the MAC address, so Home Assistant refused the
second entry's entities while it still polled the device every 30 seconds. Now
it is not set up, and a repair notice names both entries (docs/fixes.md).
Nothing is deleted: the user removes one of the two.

Delete this module once no install can still have two such entries.
"""

from homeassistant.config_entries import SOURCE_IGNORE, ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN

_KEY = "duplicate_entry"


def _issue_id(entry_id: str) -> str:
    return f"{_KEY}_{entry_id}"


@callback
def async_check_duplicate(
    hass: HomeAssistant, entry: ConfigEntry, mac: str | None
) -> None:
    """Stop setup if the entry has no unique ID and another one owns its device.

    An ignored or disabled entry does not run, so it does not count.
    """
    other = None
    if entry.unique_id is None and mac:
        other = next(
            (
                found
                for found in hass.config_entries.async_entries(DOMAIN)
                if found.unique_id == mac.upper()
                and found.source != SOURCE_IGNORE
                and not found.disabled_by
            ),
            None,
        )
    if other is None:
        ir.async_delete_issue(hass, DOMAIN, _issue_id(entry.entry_id))
        return
    placeholders = {"duplicate": entry.title, "other": other.title}
    ir.async_create_issue(
        hass,
        DOMAIN,
        _issue_id(entry.entry_id),
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=_KEY,
        translation_placeholders=placeholders,
    )
    raise ConfigEntryError(
        translation_domain=DOMAIN,
        translation_key=_KEY,
        translation_placeholders=placeholders,
    )


@callback
def async_entry_removed(hass: HomeAssistant, removed: ConfigEntry) -> None:
    """Clear the notices and start the entries that were stopped."""
    ir.async_delete_issue(hass, DOMAIN, _issue_id(removed.entry_id))
    issues = ir.async_get(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        if issues.async_get_issue(DOMAIN, _issue_id(entry.entry_id)):
            # If it is still a duplicate, setup raises the notice again.
            ir.async_delete_issue(hass, DOMAIN, _issue_id(entry.entry_id))
            hass.config_entries.async_schedule_reload(entry.entry_id)
