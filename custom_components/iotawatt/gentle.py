"""Poll the IoTaWatt more gently and refuse garbled answers.

THIS IS A STOPGAP. These changes belong in the ha-iotawattpy library and have
been suggested there (see docs/fixes.md, "Gentler polling"). If the library
makes the same changes, delete this module and the call to ``build_api`` in
coordinator.py, and use the library as it is.

The library asks the IoTaWatt four or five things on every 30-second update.
Two of them are lists that only change when the owner edits the device's
configuration: the status of inputs and outputs (``/status?inputs&outputs``,
used here only for channel numbers and output names) and the list of series
(``/query?show=series``). The IoTaWatt is an ESP8266 with little memory, and
on one unstable device a third of its decoded crashes happened while it was
answering that status request. This module:

* re-reads the two lists every ``LIST_REFRESH`` instead of every update, and
  sooner after a failed update, a refused query, or a list that just changed
  (so a one-off incomplete list is checked again at the next update instead of
  being kept for ten minutes). Changed means a channel, name or unit; the
  live readings in the status answer do not count;
* leaves at least ``REQUEST_GAP`` seconds between two requests to the device;
* checks that the two lists have the expected shape, and that there is a
  series for every input. Anything else would fail with an unexpected error,
  which skips the retry and the longer waits;
* checks that every row of a query answer has exactly one value per series
  asked for. A short or long row would otherwise put values on the wrong
  sensors, or fail with an unexpected error. Such an answer, or an error
  message in place of rows, makes the update fail like a dropped connection
  (and the coordinator tries once more);
* treats a Wi-Fi status of the wrong shape, and a name that cannot be put in a
  query address, the same way.

THE TWO NUMBERS BELOW ARE GUESSES. They were not measured on a device.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
import logging
import math
import time
from typing import TYPE_CHECKING, Any

import httpx2

_LOGGER = logging.getLogger(__name__)

# How long the two lists are reused before they are read again.
LIST_REFRESH = 600.0  # seconds
# Smallest pause between the end of one request and the start of the next.
REQUEST_GAP = 0.2  # seconds

# Library methods this module relies on. An older or different library that
# lacks any of them is used unchanged.
_REQUIRED = (
    "_getInputsandOutputs",
    "_getQueryShowSeries",
    "_getQuerySelectSeriesCurrent",
    "_getQuerySelectSeriesIntegrate",
)


class GarbledAnswerError(httpx2.DecodingError):
    """The IoTaWatt answered, but not with what was asked for."""


def check_rows(values: Any, columns: int, url: str) -> None:
    """Raise GarbledAnswerError unless ``values`` is a list of full rows.

    An empty list is accepted: the library already treats it as "no new
    data" and keeps the previous values.
    """
    if isinstance(values, dict) and "error" in values:
        raise GarbledAnswerError(f"IoTaWatt refused the query: {values['error']}")
    if not isinstance(values, list):
        raise GarbledAnswerError(f"IoTaWatt query answer is not a list of rows: {url}")
    for row in values:
        if not isinstance(row, list) or len(row) != columns:
            size = len(row) if isinstance(row, list) else "no"
            raise GarbledAnswerError(
                f"IoTaWatt query row has {size} values, expected {columns}"
            )


def _check_list(answer: Any, key: str, texts: tuple[str, ...]) -> list[Any]:
    """Return ``answer[key]``, a list of objects that have the ``texts`` strings."""
    entries = answer.get(key) if isinstance(answer, dict) else None
    if not isinstance(entries, list) or not all(
        isinstance(entry, dict) and all(isinstance(entry.get(t), str) for t in texts)
        for entry in entries
    ):
        raise GarbledAnswerError(f"IoTaWatt answer has no usable list of {key}")
    return entries


def check_io(answer: Any) -> tuple[Any, ...]:
    """Raise GarbledAnswerError unless the inputs and outputs can be read.

    Returns what the answer lists: the input channels and the outputs' names
    and units. The rest of the answer is live readings, which differ on
    almost every read.
    """
    inputs = _check_list(answer, "inputs", ())
    outputs = _check_list(answer, "outputs", ("name", "units"))
    return (
        [entry.get("channel") for entry in inputs],
        [(entry["name"], entry["units"]) for entry in outputs],
    )


def check_series(answer: Any, inputs: int) -> tuple[Any, ...]:
    """Raise GarbledAnswerError unless there is a series for every input.

    Returns the series' names and units.
    """
    series = _check_list(answer, "series", ("name", "unit"))
    if len(series) < inputs:
        raise GarbledAnswerError(
            f"IoTaWatt lists {len(series)} series for {inputs} inputs"
        )
    return tuple((entry["name"], entry["unit"]) for entry in series)


class _ListCache:
    """One device answer that rarely changes, reused for a while."""

    def __init__(self) -> None:
        self.response: Any = None
        self.listed: tuple[Any, ...] | None = None
        self.read_at = -math.inf

    def fresh(self, now: float) -> bool:
        """Return True if the stored answer is recent enough to reuse."""
        return self.response is not None and now - self.read_at < LIST_REFRESH

    def store(self, response: Any, listed: tuple[Any, ...], now: float) -> None:
        """Keep a new answer; if it lists something else, read it again soon."""
        if self.listed is not None and listed != self.listed:
            # Changed since last time: use it, but read it again at the next
            # update, so a one-off incomplete answer is not kept.
            _LOGGER.debug("IoTaWatt list changed; reading it again next update")
            self.read_at = -math.inf
        else:
            self.read_at = now
        self.response = response
        self.listed = listed

    def expire(self) -> None:
        """Make the next request read the list from the device again."""
        self.read_at = -math.inf


if TYPE_CHECKING:
    from iotawattpy.iotawatt import Iotawatt as _Base
else:
    _Base = object


class GentleMixin(_Base):
    """Added in front of the library's Iotawatt class by ``build_api``."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Set up the list caches and pace every request the library makes."""
        super().__init__(*args, **kwargs)
        self._gentle_io = _ListCache()
        self._gentle_series = _ListCache()
        self._gentle_last_request = 0.0
        self._gentle_lock = asyncio.Lock()
        connection = getattr(self, "_connection", None)
        if connection is None:
            return
        # The library sends every request through ``connection.get``; wrapping
        # it here spaces them out without touching the library's code.
        original_get = connection.get

        async def paced_get(*get_args: Any, **get_kwargs: Any) -> Any:
            async with self._gentle_lock:
                wait = REQUEST_GAP - (time.monotonic() - self._gentle_last_request)
                if wait > 0:
                    await asyncio.sleep(wait)
                try:
                    return await original_get(*get_args, **get_kwargs)
                except httpx2.InvalidURL as err:
                    # A garbled name from the device ends up in the address.
                    raise GarbledAnswerError(
                        f"IoTaWatt sent a name that cannot be queried: {err}"
                    ) from err
                finally:
                    self._gentle_last_request = time.monotonic()

        connection.get = paced_get

    async def connect(self) -> bool:
        """Connect; a Wi-Fi status of the wrong shape is a garbled answer."""
        try:
            return await super().connect()
        except (AttributeError, TypeError) as err:
            raise GarbledAnswerError("IoTaWatt Wi-Fi status could not be read") from err

    def expire_lists(self) -> None:
        """Read both lists again at the next update (call after a failure)."""
        self._gentle_io.expire()
        self._gentle_series.expire()

    async def _gentle_cached(
        self,
        cache: _ListCache,
        fetch: Callable[[], Awaitable[Any]],
        check: Callable[[Any], tuple[Any, ...]],
    ) -> Any:
        """Return the cached answer if fresh, otherwise ask the device."""
        now = time.monotonic()
        if cache.fresh(now):
            return cache.response
        response = await fetch()
        # An answer that fails the check is not kept.
        cache.store(response, check(response.json()), now)
        if not cache.fresh(now):
            # It changed: the other list probably did too. Read both again.
            self.expire_lists()
        return response

    # The next four methods override the library's methods of the same name
    # (hence the library's camelCase). Each calls ``super()`` for the real work.
    async def _getInputsandOutputs(self) -> Any:
        """Read the input and output list, at most once per ``LIST_REFRESH``."""
        return await self._gentle_cached(
            self._gentle_io, super()._getInputsandOutputs, check_io
        )

    async def _getQueryShowSeries(self) -> Any:
        """Read the list of series, at most once per ``LIST_REFRESH``."""
        # The library reads the inputs first, and takes each input's name from
        # the series in the same position.
        io = self._gentle_io.response
        inputs = len(io.json()["inputs"]) if io else 0
        check = partial(check_series, inputs=inputs)
        response = await self._gentle_cached(
            self._gentle_series, super()._getQueryShowSeries, check
        )
        # A stored list is checked against the inputs just read, too.
        check(response.json())
        return response

    async def _getQuerySelectSeriesCurrent(
        self, sensor_names: list[str], timespan: int
    ) -> Any:
        """Query current values and refuse an answer with wrong-length rows."""
        response = await super()._getQuerySelectSeriesCurrent(sensor_names, timespan)
        self._gentle_check(response, len(sensor_names))
        return response

    async def _getQuerySelectSeriesIntegrate(
        self, sensor_names: list[str], *args: Any, **kwargs: Any
    ) -> Any:
        """Query energy totals and refuse an answer with wrong-length rows."""
        response = await super()._getQuerySelectSeriesIntegrate(
            sensor_names, *args, **kwargs
        )
        if response is not None:
            # These queries start with a time column.
            self._gentle_check(response, len(sensor_names) + 1)
        return response

    @staticmethod
    def _gentle_check(response: Any, columns: int) -> None:
        """Raise GarbledAnswerError if the answer's rows do not fit the query."""
        # After any failure the coordinator calls expire_lists, so a renamed
        # or removed series (which makes the device refuse the query) is
        # noticed at the next try.
        check_rows(response.json(), columns, str(response.url))


def build_api(api_class: type, *args: Any, **kwargs: Any) -> Any:
    """Create the library's device object, with the gentler polling added.

    Falls back to the plain class when the loaded library does not have the
    methods this module relies on (for example the old kuralabs library).
    """
    if all(hasattr(api_class, name) for name in _REQUIRED):
        gentle_class = type(f"Gentle{api_class.__name__}", (GentleMixin, api_class), {})
        return gentle_class(*args, **kwargs)
    _LOGGER.debug("IoTaWatt library lacks the expected methods; polling as before")
    return api_class(*args, **kwargs)
