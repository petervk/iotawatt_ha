"""Diagnostics support for IoTaWatt.

Fork addition, adapted from No-Signal/ha-iotawatt
(https://github.com/No-Signal/ha-iotawatt, custom_components/iotawatt/diagnostics.py,
Apache License 2.0). Changes: the device settings from the status page (the
ones that rarely change and so have no entity), sensors listed by name so the
MAC address in their IDs is not included, and fork-specific state (device
health, failed polls, last errors, held missing sensors, library check) added.

Error messages are left out: they can contain the address or login. Only the
kind of error is listed.
"""

from datetime import UTC, datetime
from typing import Any

import httpx2

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .compat import library_supports_option
from .coordinator import IotawattConfigEntry
from .device_status import DeviceStatus

TO_REDACT = {CONF_HOST, CONF_USERNAME, CONF_PASSWORD}


def _error(err: BaseException | None) -> dict[str, Any] | None:
    """Describe an error without its message, which may hold private details."""
    if err is None:
        return None
    info: dict[str, Any] = {"type": type(err).__name__}
    if reason := getattr(err, "translation_key", None):
        info["reason"] = reason
    if cause := err.__cause__:
        info["cause"] = type(cause).__name__
        if isinstance(cause, httpx2.HTTPStatusError):
            info["http_status"] = cause.response.status_code
    return info


def _health(status: DeviceStatus) -> dict[str, Any]:
    """Return how the IoTaWatt itself was doing at the last status read."""
    return {
        "firmware": status.firmware,
        "last_restart": (
            datetime.fromtimestamp(status.start_time, UTC).isoformat()
            if status.start_time is not None
            else None
        ),
        "free_memory_bytes": status.free_memory,
        "wifi_signal_dbm": status.rssi,
        "datalog_delay_seconds": status.datalog_delay,
    }


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: IotawattConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator = entry.runtime_data
    sensors = coordinator.data["sensors"] if coordinator.data else {}
    updater = coordinator.device_status
    status = updater.data if updater else None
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
            "failed_polls_in_a_row": coordinator.failed_polls,
            # The last one since the integration started, even if it has passed.
            "last_error": _error(coordinator.last_exception),
        },
        "status_read": (
            {
                "last_update_success": updater.last_update_success,
                "last_error": _error(updater.last_exception),
            }
            if updater
            else None
        ),
        # From the last status read that worked.
        "device": _health(status) if status else None,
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
