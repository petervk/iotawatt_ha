"""Device status of the IoTaWatt itself: uptime, Wi-Fi, memory, datalog.

Fork addition (see docs/fixes.md, "Device diagnostic sensors"). The library
only reads the Wi-Fi status once, at setup, to learn the MAC address. This
module asks the device one small question every ``STATUS_INTERVAL``, separate
from the 30-second power poll, and feeds the diagnostic sensors.

The request asks for every ``/status`` part of the firmware except ``inputs``
and ``outputs`` (the library already reads those every 30 seconds): ``stats``,
``wifi``, ``datalogs``, ``uploaders``, ``device`` and ``passwords``. The
answer is still small JSON, much less than the inputs and outputs request that
runs every update.

While the power poll fails no status is asked for. When it works again the
status is read once, without waiting for the next interval, but no sooner than
``RECOVERY_MIN_GAP`` after the previous read.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import time
from typing import Any, override

from homeassistant.const import MAX_LENGTH_STATE_STATE
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CONNECTION_ERRORS, DOMAIN
from .coordinator import IotawattConfigEntry, IotawattUpdater, unreachable_error
from .limits import (
    MAX_FREE_MEMORY,
    MAX_HZ,
    MAX_LOG_INTERVAL,
    MAX_LOG_SIZE,
    MAX_RSSI,
    MAX_RUN_SECONDS,
    MAX_SAMPLE_RATE,
    MAX_STATUS_AHEAD,
    MAX_TIMEZONE_MINUTES,
    MAX_WIFI_CHANNEL,
    MIN_HZ,
    MIN_RSSI,
    MIN_STATUS_TIME,
    MIN_WIFI_CHANNEL,
    within,
)

_LOGGER = logging.getLogger(__name__)

# Seconds between two status reads. A guess: slow enough to be a negligible load.
STATUS_INTERVAL = timedelta(minutes=5)

# Shortest time between a status read and the extra one after the power poll
# recovers, so a flapping device is not asked at every recovery. A guess.
RECOVERY_MIN_GAP = timedelta(minutes=2)

STATUS_PATH = (
    "/status?stats=yes&wifi=yes&datalogs=yes&uploaders=yes&device=yes&passwords=yes"
)


@dataclass(frozen=True)
class DataLog:
    """One of the device's data logs (Current, History or an integration)."""

    id: str
    first: int | None = None  # epoch seconds of the oldest record
    last: int | None = None  # epoch seconds of the newest record
    size: int | None = None  # bytes on the SD card
    interval: int | None = None  # seconds between records


@dataclass(frozen=True)
class Uploader:
    """One configured uploader (Emoncms, Influx, PVOutput)."""

    id: str
    status: str | None = None  # "running" or "stopped"
    last_post: int | None = None  # epoch seconds of the last successful post
    message: str | None = None  # the uploader's last error text


@dataclass(frozen=True)
class DeviceStatus:
    """What the IoTaWatt said about itself. A missing value is None."""

    mac: str | None = None
    current_time: int | None = None  # epoch seconds, device clock
    firmware: str | None = None
    start_time: int | None = None  # epoch seconds, device clock
    run_seconds: int | None = None
    free_memory: int | None = None  # bytes
    frequency: float | None = None
    low_battery: bool | None = None  # clock backup battery
    rssi: int | None = None  # dBm
    datalog_delay: int | None = None  # seconds the one-minute log is behind
    ssid: str | None = None  # Wi-Fi network name
    ip_address: str | None = None
    wifi_channel: int | None = None
    wifi_connected: int | None = None  # epoch seconds, device clock: link came up
    cycle_rate: float | None = None  # the device's own "cyclerate" statistic
    channel_rate: float | None = None  # the device's own "chanrate" statistic
    datalogs: tuple[DataLog, ...] = ()
    uploaders: tuple[Uploader, ...] = ()
    update_class: str | None = None  # firmware update channel (NONE, MAJOR, ...)
    timezone_offset: float | None = None  # hours from UTC, as set on the device
    dst_allowed: bool | None = None
    admin_password_set: bool | None = None
    user_password_set: bool | None = None
    local_access: bool | None = None  # local network may skip the password

    def datalog(self, log_id: str) -> DataLog | None:
        """Return the data log with this id, if the device reported it."""
        return next((log for log in self.datalogs if log.id == log_id), None)


def _number(value: Any) -> float | None:
    """Return value as a number, or None if it is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


def _ranged(value: Any, low: float, high: float) -> float | None:
    """Return value if it is a number within the limits, else None."""
    return within(_number(value), low, high)


def _whole(value: Any, low: float, high: float) -> int | None:
    """Return value as a whole number if it is within the limits, else None."""
    number = _ranged(value, low, high)
    return None if number is None else int(number)


def _epoch(value: Any) -> int | None:
    """Return value as epoch seconds, or None if it is not a plausible time."""
    latest = (dt_util.utcnow() + MAX_STATUS_AHEAD).timestamp()
    return _whole(value, MIN_STATUS_TIME, latest)


def _bool(value: Any) -> bool | None:
    """Return value if it is a real boolean, else None."""
    return value if isinstance(value, bool) else None


def _text(value: Any) -> str | None:
    """Return value if it is a non-empty string, else None."""
    return value if isinstance(value, str) and value else None


def _state_text(value: Any) -> str | None:
    """Return value if it is a text short enough to be a state, else None."""
    text = _text(value)
    return text if text and len(text) <= MAX_LENGTH_STATE_STATE else None


def _parse_datalogs(logs: Any) -> tuple[DataLog, ...]:
    """Read the ``datalogs`` list; entries that are not objects are skipped."""
    if not isinstance(logs, list):
        return ()
    return tuple(
        DataLog(
            id=log["id"],
            first=_epoch(log.get("firstkey")),
            last=_epoch(log.get("lastkey")),
            size=_whole(log.get("size"), 0, MAX_LOG_SIZE),
            interval=_whole(log.get("interval"), 0, MAX_LOG_INTERVAL),
        )
        for log in logs
        if isinstance(log, dict) and _text(log.get("id"))
    )


def _parse_uploaders(uploaders: Any) -> tuple[Uploader, ...]:
    """Read the ``uploaders`` list; entries that are not objects are skipped."""
    if not isinstance(uploaders, list):
        return ()
    return tuple(
        Uploader(
            id=item["id"],
            status=(
                item["status"] if item.get("status") in ("running", "stopped") else None
            ),
            last_post=_epoch(item.get("lastpost")),
            message=_text(item.get("message")),
        )
        for item in uploaders
        if isinstance(item, dict) and _text(item.get("id"))
    )


def parse_status(payload: Any) -> DeviceStatus:
    """Turn the device's answer into a DeviceStatus; unknown parts stay None."""
    if not isinstance(payload, dict):
        raise ValueError("IoTaWatt status answer is not an object")
    stats = payload.get("stats")
    wifi = payload.get("wifi")
    logs = payload.get("datalogs")
    stats = stats if isinstance(stats, dict) else {}
    wifi = wifi if isinstance(wifi, dict) else {}

    mac = wifi.get("mac")
    firmware = stats.get("version")
    low_battery = stats.get("lowbat")
    now = _epoch(stats.get("currenttime"))

    datalogs = _parse_datalogs(logs)
    delay = None
    history = next((log for log in datalogs if log.id == "History"), None)
    if history is not None and history.last is not None and now is not None:
        # Both times are within limits, so the delay is too.
        delay = max(0, now - history.last)

    device = payload.get("device")
    device = device if isinstance(device, dict) else {}
    passwords = payload.get("passwords")
    passwords = passwords if isinstance(passwords, dict) else {}
    timediff = _ranged(
        device.get("timediff"), -MAX_TIMEZONE_MINUTES, MAX_TIMEZONE_MINUTES
    )

    return DeviceStatus(
        mac=mac.replace(":", "").upper() if isinstance(mac, str) else None,
        current_time=now,
        firmware=_state_text(firmware),
        start_time=_epoch(stats.get("starttime")),
        run_seconds=_whole(stats.get("runseconds"), 0, MAX_RUN_SECONDS),
        free_memory=_whole(stats.get("stack"), 0, MAX_FREE_MEMORY),
        frequency=_ranged(stats.get("frequency"), MIN_HZ, MAX_HZ),
        low_battery=low_battery if isinstance(low_battery, bool) else None,
        rssi=_whole(wifi.get("RSSI"), MIN_RSSI, MAX_RSSI),
        datalog_delay=delay,
        ssid=_state_text(wifi.get("SSID")),
        ip_address=_state_text(wifi.get("IP")),
        wifi_channel=_whole(wifi.get("channel"), MIN_WIFI_CHANNEL, MAX_WIFI_CHANNEL),
        wifi_connected=_epoch(wifi.get("connecttime")),
        cycle_rate=_ranged(stats.get("cyclerate"), 0, MAX_SAMPLE_RATE),
        channel_rate=_ranged(stats.get("chanrate"), 0, MAX_SAMPLE_RATE),
        datalogs=datalogs,
        uploaders=_parse_uploaders(payload.get("uploaders")),
        update_class=_state_text(device.get("update")),
        timezone_offset=timediff / 60 if timediff is not None else None,
        dst_allowed=_bool(device.get("allowdst")),
        admin_password_set=_bool(passwords.get("admin")),
        user_password_set=_bool(passwords.get("user")),
        local_access=_bool(passwords.get("localAccess")),
    )


class DeviceStatusUpdater(DataUpdateCoordinator[DeviceStatus | None]):
    """Reads the IoTaWatt's own status every few minutes."""

    config_entry: IotawattConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: IotawattConfigEntry,
        power: IotawattUpdater,
    ) -> None:
        """Initialize, sharing the connection of the power coordinator."""
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            config_entry=entry,
            name=f"{entry.title} status",
            update_interval=STATUS_INTERVAL,
        )
        self._power = power
        self._power_ok = power.last_update_success
        self._last_read: float | None = None  # monotonic time of the last request
        self._cancel_recovery: CALLBACK_TYPE | None = None
        entry.async_on_unload(power.async_add_listener(self._async_power_polled))
        entry.async_on_unload(self._async_cancel_recovery)

    @callback
    def _async_power_polled(self) -> None:
        """Arrange one status read when the power poll recovers from a failure."""
        was_ok, self._power_ok = self._power_ok, self._power.last_update_success
        if not self._power_ok:
            self._async_cancel_recovery()
            return
        if was_ok:
            return
        wait = 0.0
        if self._last_read is not None:
            since = time.monotonic() - self._last_read
            wait = RECOVERY_MIN_GAP.total_seconds() - since
        if wait > 0:
            self._cancel_recovery = async_call_later(
                self.hass, wait, self._async_read_after_recovery
            )
        else:
            self.config_entry.async_create_background_task(
                self.hass, self.async_refresh(), f"{self.name} after recovery"
            )

    @callback
    def _async_cancel_recovery(self) -> None:
        """Drop the extra read that is waiting, if there is one."""
        if self._cancel_recovery is not None:
            self._cancel_recovery()
            self._cancel_recovery = None

    async def _async_read_after_recovery(self, _now: datetime) -> None:
        """Do the extra read; the next regular one is timed from it."""
        self._cancel_recovery = None
        await self.async_refresh()

    @override
    async def _async_update_data(self) -> DeviceStatus | None:
        """Ask the device for its status, unless it is struggling already."""
        api = self._power.api
        connection = getattr(api, "_connection", None)
        if api is None or connection is None:
            # An old or different library: no status sensors.
            return None
        if not self._power.last_update_success:
            # Do not add requests while the device is failing to answer.
            raise unreachable_error()
        # This read also serves as the one that was waiting after a recovery.
        self._async_cancel_recovery()
        self._last_read = time.monotonic()
        try:
            response = await connection.get(
                f"http://{api._ip}{STATUS_PATH}",
                api._username,
                api._password,
            )
            response.raise_for_status()
            status = parse_status(response.json())
        except (*CONNECTION_ERRORS, ValueError) as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="status_failed",
                translation_placeholders={"error": repr(err)},
            ) from err
        self._async_set_firmware(status.firmware)
        return status

    @callback
    def _async_set_firmware(self, firmware: str | None) -> None:
        """Show a new firmware version on the device page.

        The entities only set it when they are added, and the IoTaWatt can update
        itself. An unknown version leaves the one shown. Before the entities
        exist there is no device yet, and they set the version themselves.
        """
        if firmware is None:
            return
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(
            registry, self.config_entry.entry_id
        ):
            registry.async_update_device(device.id, sw_version=firmware)
