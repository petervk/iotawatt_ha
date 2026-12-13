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
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import logging
from typing import Any, override

from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import CONNECTION_ERRORS
from .coordinator import IotawattConfigEntry, IotawattUpdater

_LOGGER = logging.getLogger(__name__)

# Seconds between two status reads. A guess: slow enough to be a negligible load.
STATUS_INTERVAL = timedelta(minutes=5)

STATUS_PATH = (
    "/status?stats=yes&wifi=yes&datalogs=yes&uploaders=yes&device=yes&passwords=yes"
)

# A device clock before this is not set yet (the IoTaWatt reports a time near
# 1970 until it has found the time on the network).
MIN_PLAUSIBLE_EPOCH = 1_577_836_800  # 2020-01-01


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


def _epoch(value: Any) -> int | None:
    """Return value as epoch seconds, or None if it is not a plausible time."""
    number = _number(value)
    return int(number) if number is not None and number >= MIN_PLAUSIBLE_EPOCH else None


def _size(value: Any) -> int | None:
    """Return value as a whole number that is not negative, else None."""
    number = _number(value)
    return int(number) if number is not None and number >= 0 else None


def _bool(value: Any) -> bool | None:
    """Return value if it is a real boolean, else None."""
    return value if isinstance(value, bool) else None


def _text(value: Any) -> str | None:
    """Return value if it is a non-empty string, else None."""
    return value if isinstance(value, str) and value else None


def _parse_datalogs(logs: Any) -> tuple[DataLog, ...]:
    """Read the ``datalogs`` list; entries that are not objects are skipped."""
    if not isinstance(logs, list):
        return ()
    return tuple(
        DataLog(
            id=log["id"],
            first=_epoch(log.get("firstkey")),
            last=_epoch(log.get("lastkey")),
            size=_size(log.get("size")),
            interval=_size(log.get("interval")),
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
    start = _number(stats.get("starttime"))
    now = _number(stats.get("currenttime"))
    run = _number(stats.get("runseconds"))
    heap = _number(stats.get("stack"))
    frequency = _number(stats.get("frequency"))
    low_battery = stats.get("lowbat")
    rssi = _number(wifi.get("RSSI"))
    ssid = wifi.get("SSID")
    ip_address = wifi.get("IP")
    channel = _number(wifi.get("channel"))
    connected = _number(wifi.get("connecttime"))

    datalogs = _parse_datalogs(logs)
    delay = None
    history = next((log for log in datalogs if log.id == "History"), None)
    if history is not None and history.last is not None and now is not None:
        delay = max(0, int(now - history.last))

    device = payload.get("device")
    device = device if isinstance(device, dict) else {}
    passwords = payload.get("passwords")
    passwords = passwords if isinstance(passwords, dict) else {}
    timediff = _number(device.get("timediff"))

    return DeviceStatus(
        mac=mac.replace(":", "").upper() if isinstance(mac, str) else None,
        current_time=(
            int(now) if now is not None and now >= MIN_PLAUSIBLE_EPOCH else None
        ),
        firmware=firmware if isinstance(firmware, str) else None,
        start_time=(
            int(start) if start is not None and start >= MIN_PLAUSIBLE_EPOCH else None
        ),
        run_seconds=int(run) if run is not None and run >= 0 else None,
        free_memory=int(heap) if heap is not None and heap >= 0 else None,
        frequency=frequency,
        low_battery=low_battery if isinstance(low_battery, bool) else None,
        rssi=int(rssi) if rssi is not None and rssi < 0 else None,
        datalog_delay=delay,
        ssid=ssid if isinstance(ssid, str) and ssid else None,
        ip_address=ip_address if isinstance(ip_address, str) and ip_address else None,
        wifi_channel=int(channel) if channel is not None and channel > 0 else None,
        wifi_connected=(
            int(connected)
            if connected is not None and connected >= MIN_PLAUSIBLE_EPOCH
            else None
        ),
        cycle_rate=_number(stats.get("cyclerate")),
        channel_rate=_number(stats.get("chanrate")),
        datalogs=datalogs,
        uploaders=_parse_uploaders(payload.get("uploaders")),
        update_class=_text(device.get("update")),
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
            raise UpdateFailed("Skipped while the power readings are failing")
        try:
            response = await connection.get(
                f"http://{api._ip}{STATUS_PATH}",
                api._username,
                api._password,
            )
            response.raise_for_status()
            return parse_status(response.json())
        except (*CONNECTION_ERRORS, ValueError) as err:
            raise UpdateFailed(f"Status request failed: {err!r}") from err
