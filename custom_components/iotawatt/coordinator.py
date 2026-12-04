"""IoTaWatt DataUpdateCoordinator."""

import asyncio
from datetime import datetime, timedelta
import logging
from typing import override

from iotawattpy.iotawatt import Iotawatt
from iotawattpy.sensor import Sensor

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import httpx_client
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .compat import api_options, filter_sensors
from .const import CONNECTION_ERRORS
from .missing import MissingSensorTracker

_LOGGER = logging.getLogger(__name__)

# Matches iotwatt data log interval
REQUEST_REFRESH_DEFAULT_COOLDOWN = 5

# Fork change: a failed request is tried once more before the poll fails
# (see docs/fixes.md). Seconds to wait before that second try.
RETRY_DELAY = 2

type IotawattConfigEntry = ConfigEntry[IotawattUpdater]


class IotawattUpdater(DataUpdateCoordinator[dict[str, dict[str, Sensor]]]):
    """Class to manage fetching update data from the IoTaWatt Energy Device."""

    api: Iotawatt | None = None
    config_entry: IotawattConfigEntry

    def __init__(self, hass: HomeAssistant, entry: IotawattConfigEntry) -> None:
        """Initialize IotaWattUpdater object."""
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=timedelta(seconds=30),
            request_refresh_debouncer=Debouncer(
                hass,
                _LOGGER,
                cooldown=REQUEST_REFRESH_DEFAULT_COOLDOWN,
                immediate=True,
            ),
        )

        self._last_run: datetime | None = None
        self.missing = MissingSensorTracker()

    def update_last_run(self, last_run: datetime) -> None:
        """Notify coordinator of a sensor last update time."""
        # We want to fetch the data from the iotawatt since HA was last shutdown.
        # We retrieve from the sensor last updated.
        # This method is called from each sensor upon their state being restored.
        if self._last_run is None or last_run > self._last_run:
            self._last_run = last_run

    @override
    async def _async_update_data(self) -> dict[str, dict[str, Sensor]]:
        """Fetch sensors from IoTaWatt device."""
        if self.api is None:
            api = Iotawatt(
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
                raise UpdateFailed("Connection failed") from err

            if not is_authenticated:
                raise UpdateFailed("Authentication error")

            self.api = api

        try:
            await self.api.update(lastUpdate=self._last_run)
        except CONNECTION_ERRORS as err:
            _LOGGER.debug("IoTaWatt request failed, trying once more: %r", err)
            await asyncio.sleep(RETRY_DELAY)
            try:
                await self.api.update(lastUpdate=self._last_run)
            except CONNECTION_ERRORS as retry_err:
                raise UpdateFailed("Connection failed") from retry_err
        self._last_run = None
        data = filter_sensors(self.api.getSensors())
        # Fork change: see missing.py. Returns a copy that still contains
        # sensors the device left out of this answer, for a limited time.
        previous = self.data["sensors"] if self.data else {}
        return {**data, "sensors": self.missing.merge(previous, data["sensors"])}
