"""Device status of the IoTaWatt itself: uptime, Wi-Fi, memory, datalog.

Fork addition (see docs/fixes.md, "Device diagnostic sensors"). The library
only reads the Wi-Fi status once, at setup, to learn the MAC address. This
module asks the device one small question every ``STATUS_INTERVAL``, separate
from the 30-second power poll, and feeds the diagnostic sensors.

The request is ``/status?stats=yes&wifi=yes&datalogs=yes``. It sends the same
kind of small JSON as the library's own ``/status`` requests, but much less of
it than the inputs and outputs request that runs every update.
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

STATUS_PATH = "/status?stats=yes&wifi=yes&datalogs=yes"

# A device clock before this is not set yet (the IoTaWatt reports a time near
# 1970 until it has found the time on the network).
MIN_PLAUSIBLE_EPOCH = 1_577_836_800  # 2020-01-01


@dataclass(frozen=True)
class DeviceStatus:
    """What the IoTaWatt said about itself. A missing value is None."""

    mac: str | None = None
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


def _number(value: Any) -> float | None:
    """Return value as a number, or None if it is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return value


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

    delay = None
    if isinstance(logs, list) and now is not None:
        for log in logs:
            if isinstance(log, dict) and log.get("id") == "History":
                last = _number(log.get("lastkey"))
                if last is not None:
                    delay = max(0, int(now - last))

    return DeviceStatus(
        mac=mac.replace(":", "").upper() if isinstance(mac, str) else None,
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
        if connection is None:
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
