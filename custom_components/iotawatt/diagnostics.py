"""Diagnostics support for IoTaWatt.

Fork addition, adapted from No-Signal/ha-iotawatt
(https://github.com/No-Signal/ha-iotawatt, custom_components/iotawatt/diagnostics.py,
Apache License 2.0). Changes: the device settings from the status page (the
ones that rarely change and so have no entity), sensors listed by name so the
MAC address in their IDs is not included, and fork-specific state (held missing
sensors, library check) added.
"""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .compat import library_supports_option
from .coordinator import IotawattConfigEntry

TO_REDACT = {CONF_HOST, CONF_USERNAME, CONF_PASSWORD}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: IotawattConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    sensors = coordinator.data["sensors"] if coordinator.data else {}
    status = coordinator.device_status.data if coordinator.device_status else None
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "update_interval_seconds": (
                coordinator.update_interval.total_seconds()
                if coordinator.update_interval
                else None
            ),
        },
        # Settings that rarely change: here instead of in entities (no address,
        # network name or MAC address).
        "device_settings": (
            {
                "update_channel": status.update_class,
                "timezone_offset_hours": status.timezone_offset,
                "daylight_saving_allowed": status.dst_allowed,
                "admin_password_set": status.admin_password_set,
                "user_password_set": status.user_password_set,
                "local_access_without_password": status.local_access,
            }
            if status
            else None
        ),
        "library_up_to_date": library_supports_option(),
        "sensors": [
            {
                "name": sensor.getName(),
                "type": sensor.getType(),
                "channel": sensor.getChannel(),
                "unit": sensor.getUnit(),
                "value": sensor.getValue(),
                "begin": sensor.getBegin(),
                "held_while_missing": coordinator.missing.is_missing(key),
            }
            for key, sensor in sensors.items()
        ],
    }
