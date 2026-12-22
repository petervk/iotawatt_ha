"""IoTaWatt DataUpdateCoordinator."""

import asyncio
from datetime import datetime, timedelta
import logging
from typing import TYPE_CHECKING, override

import httpx2
from iotawattpy.iotawatt import Iotawatt
from iotawattpy.sensor import Sensor

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import httpx_client
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .compat import api_options, filter_sensors
from .const import CONNECTION_ERRORS, DOMAIN
from .gentle import build_api
from .missing import MissingSensorTracker
from .unique_id import is_other_device
from .unit_change import stale_energy_keys

try:
    from homeassistant.helpers.update_coordinator import UpdateFailedUnreachable
except ImportError:  # Home Assistant 2026.11 does not have it yet.

    class UpdateFailedUnreachable(UpdateFailed):  # type: ignore[no-redef]
        """Stand-in so one raise works everywhere (plain UpdateFailed logging)."""


_LOGGER = logging.getLogger(__name__)

# Matches iotwatt data log interval
REQUEST_REFRESH_DEFAULT_COOLDOWN = 5

# Fork change: a failed request is tried once more before the poll fails
# (see docs/fixes.md). Seconds to wait before that second try.
RETRY_DELAY = 2

# Fork change: while the device keeps failing, wait longer between polls (see
# docs/fixes.md). The normal wait, the number of failed polls in a row before
# the wait grows, and the longest wait. These numbers are guesses.
NORMAL_INTERVAL = timedelta(seconds=30)
BACKOFF_AFTER = 3
MAX_INTERVAL = timedelta(seconds=120)


def _is_unauthorized(err: Exception) -> bool:
    """Return True if the IoTaWatt rejected the username or password."""
    return (
        isinstance(err, httpx2.HTTPStatusError)
        and err.response.status_code == httpx2.codes.UNAUTHORIZED
    )


if TYPE_CHECKING:
    from .device_status import DeviceStatusUpdater

type IotawattConfigEntry = ConfigEntry[IotawattUpdater]


class IotawattUpdater(DataUpdateCoordinator[dict[str, dict[str, Sensor]]]):
    """Class to manage fetching update data from the IoTaWatt Energy Device.

    Fork changes compared with Home Assistant core (details in docs/fixes.md):
    gentler polling (``gentle.py``), one retry per poll, longer waits while the
    device keeps failing, a password prompt (reauth) on rejected credentials,
    and holding sensors that briefly vanish (``missing.py``).
    """

    api: Iotawatt | None = None
    config_entry: IotawattConfigEntry
    # Fork addition: reads the device's own status (see device_status.py).
    device_status: DeviceStatusUpdater | None = None

    def __init__(self, hass: HomeAssistant, entry: IotawattConfigEntry) -> None:
        """Initialize IotaWattUpdater object."""
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=NORMAL_INTERVAL,
            request_refresh_debouncer=Debouncer(
                hass,
                _LOGGER,
                cooldown=REQUEST_REFRESH_DEFAULT_COOLDOWN,
                immediate=True,
            ),
        )

        self._last_run: datetime | None = None
        self._failures = 0
        self.missing = MissingSensorTracker()
        # Fork addition: energy sensors left over from a unit change.
        self.stale_energy: set[str] = set()

    @property
    def failed_polls(self) -> int:
        """Return how many polls in a row have failed, for diagnostics."""
        return self._failures

    def update_last_run(self, last_run: datetime) -> None:
        """Notify coordinator of a sensor last update time."""
        # We want to fetch the data from the iotawatt since HA was last shutdown.
        # We retrieve from the sensor last updated.
        # This method is called from each sensor upon their state being restored.
        if self._last_run is None or last_run > self._last_run:
            self._last_run = last_run

    def _expire_lists(self) -> None:
        """Make the gentler polling read the device's lists again."""
        if (expire := getattr(self.api, "expire_lists", None)) is not None:
            expire()

    @override
    async def _async_update_data(self) -> dict[str, dict[str, Sensor]]:
        """Fetch sensors, waiting longer between polls while they keep failing."""
        try:
            data = await self._async_poll()
        except UpdateFailed:
            self._failures += 1
            if self._failures >= BACKOFF_AFTER:
                # 3rd failure: 60 s, 4th: 120 s, then 120 s until one works.
                self.update_interval = min(
                    NORMAL_INTERVAL * 2 ** (self._failures - BACKOFF_AFTER + 1),
                    MAX_INTERVAL,
                )
            raise
        self._failures = 0
        self.update_interval = NORMAL_INTERVAL
        return data

    async def _async_poll(self) -> dict[str, dict[str, Sensor]]:
        """Fetch sensors from IoTaWatt device."""
        if self.api is None:
            # Fork change: gentler polling (see gentle.py and docs/fixes.md).
            # If the library adopts it, go back to calling Iotawatt directly.
            api = build_api(
                Iotawatt,
                self.config_entry.title,
                self.config_entry.data[CONF_HOST],
                httpx_client.get_async_client(self.hass),
                self.config_entry.data.get(CONF_USERNAME),
                self.config_entry.data.get(CONF_PASSWORD),
                integratedInterval="d",
                **api_options(),
            )
            try:
                is_authenticated = await api.connect()
            except CONNECTION_ERRORS as err:
                raise unreachable_error() from err

            if not is_authenticated:
                # Fork change: ask the user for the new password (see
                # docs/fixes.md). Core raises UpdateFailed and keeps failing.
                raise auth_error()

            # Fork change: another IoTaWatt may have taken over the address
            # (see docs/fixes.md). Stop before reading anything from it.
            if is_other_device(
                self.config_entry.unique_id, getattr(api, "_macAddress", None)
            ):
                raise UpdateFailed(
                    translation_domain=DOMAIN, translation_key="wrong_device"
                )

            # Fork change: connect() just read the MAC address, so tell the
            # library not to read it again at the first update (see
            # docs/fixes.md). An older library without the flag is unaffected.
            if hasattr(api, "_getMACFlag"):
                api._getMACFlag = True
            self.api = api

        try:
            await self.api.update(lastUpdate=self._last_run)
        except CONNECTION_ERRORS as err:
            _LOGGER.debug("IoTaWatt request failed, trying once more: %r", err)
            self._expire_lists()
            await asyncio.sleep(RETRY_DELAY)
            if _is_unauthorized(err):
                # Fork change: check the credentials again before asking the
                # user for a new password, so one stray rejection does not
                # interrupt polling.
                try:
                    is_authenticated = await self.api.connect()
                except CONNECTION_ERRORS as conn_err:
                    raise unreachable_error() from conn_err
                if not is_authenticated:
                    self.api = None
                    raise auth_error() from err
            try:
                await self.api.update(lastUpdate=self._last_run)
            except CONNECTION_ERRORS as retry_err:
                self._expire_lists()
                if _is_unauthorized(retry_err):
                    self.api = None
                    raise auth_error() from retry_err
                raise unreachable_error() from retry_err
        self._last_run = None
        data = filter_sensors(self.api.getSensors())
        # Fork change: see missing.py. Returns a copy that still contains
        # sensors the device left out of this answer, for a limited time.
        previous = self.data["sensors"] if self.data else {}
        # Fork change: see unit_change.py. Left out of both, so that
        # missing.py does not hold them as if the device had dropped them.
        self.stale_energy = stale_energy_keys(data["sensors"])
        live, previous = (
            {k: v for k, v in sensors.items() if k not in self.stale_energy}
            for sensors in (data["sensors"], previous)
        )
        return {**data, "sensors": self.missing.merge(previous, live)}


def auth_error() -> ConfigEntryAuthFailed:
    """Return the error for a rejected username or password.

    Fork change (see docs/fixes.md): shown on the integration page, so it is
    translated.
    """
    return ConfigEntryAuthFailed(
        translation_domain=DOMAIN, translation_key="auth_failed"
    )


def unreachable_error() -> UpdateFailedUnreachable:
    """Return the error for a device that does not answer.

    Fork change (see docs/fixes.md): from Home Assistant 2026.12 this logs the
    first failure at info level ("IoTaWatt is unavailable") instead of error,
    as the quality scale's log-when-unavailable rule asks.
    """
    return UpdateFailedUnreachable(
        translation_domain=DOMAIN, translation_key="update_unreachable"
    )
