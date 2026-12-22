"""Tests for the gentler polling (lists reused, requests paced, rows checked)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
import time
from typing import Any
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import httpx2
from iotawattpy.iotawatt import Iotawatt
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import gentle
from custom_components.iotawatt.const import CONNECTION_ERRORS, DOMAIN
from custom_components.iotawatt.gentle import GarbledAnswerError, build_api
from homeassistant.core import HomeAssistant

from .fake_iotawatt import FakeIotawatt

IO = {
    "inputs": [{"channel": 0}, {"channel": 1}],
    "outputs": [{"name": "solar", "units": "Watts"}],
}
SERIES = {
    "series": [
        {"name": "Voltage", "unit": "Volts"},
        {"name": "heat_pump", "unit": "Watts"},
        {"name": "solar", "unit": "Watts"},
    ]
}


class FakeDevice:
    """Answers like an IoTaWatt; counts and times every request."""

    def __init__(self) -> None:
        self.io = IO
        self.series = SERIES
        self.calls: list[str] = []
        self.times: list[float] = []
        self.garble_next = 0  # extra values added to the rows of the next query
        self.error_next = False  # the next query answers with an error message

    def count(self, kind: str) -> int:
        return self.calls.count(kind)

    async def get(self, url: str, auth: Any = None) -> httpx2.Response:
        self.times.append(time.monotonic())
        parts = urlsplit(url)
        params = parse_qs(parts.query)
        request = httpx2.Request("GET", url)
        if parts.path == "/status" and "wifi" in params:
            kind, body = "wifi", {"wifi": {"mac": "AA:BB:CC:DD:EE:FF"}}
        elif parts.path == "/status":
            kind, body = "io", self.io
        elif params.get("show") == ["series"]:
            kind, body = "series", self.series
        else:
            kind = "query"
            names = params["select"][0].strip("[]").split(",")
            row: list[Any] = [
                "2026-12-07T00:00:00" if name == "time.iso" else 1.0 for name in names
            ]
            row += [2.0] * self.garble_next
            self.garble_next = 0
            body = [row]
            if self.error_next:
                self.error_next = False
                body = {"error": "Invalid series: heat_pump"}
        self.calls.append(kind)
        return httpx2.Response(200, json=body, request=request)


@pytest.fixture(autouse=True)
def no_waiting():
    """Keep the pause between requests short in tests."""
    with patch.object(gentle, "REQUEST_GAP", 0.0):
        yield


def _api(device: FakeDevice) -> Any:
    return build_api(Iotawatt, "test", "iotawatt.local", device, None, None, "d")


async def test_lists_are_read_once_and_reused() -> None:
    """Several updates read the lists once; the values every time."""
    device = FakeDevice()
    api = _api(device)

    for _ in range(3):
        await api.update()

    assert device.count("io") == 1
    assert device.count("series") == 1
    assert device.count("query") >= 3
    assert "output_solar" in api.getSensors()["sensors"]


async def test_lists_are_read_again_after_the_refresh_time() -> None:
    """Once LIST_REFRESH has passed, both lists are read again."""
    device = FakeDevice()
    api = _api(device)
    await api.update()

    with patch.object(gentle, "LIST_REFRESH", 0.0):
        await api.update()

    assert device.count("io") == 2
    assert device.count("series") == 2


async def test_a_changed_list_is_checked_again_next_update() -> None:
    """A list that changed is read again, so a one-off bad list is not kept."""
    device = FakeDevice()
    api = _api(device)
    await api.update()

    # The refresh time passes and the device answers with a shorter list once.
    device.io = {"inputs": [{"channel": 0}, {"channel": 1}], "outputs": []}
    device.series = {"series": SERIES["series"][:2]}
    with patch.object(gentle, "LIST_REFRESH", 0.0):
        await api.update()
    assert "output_solar" not in api.getSensors()["sensors"]

    # The device is back to normal; the next update reads the lists again at
    # once instead of keeping the short ones for ten minutes.
    device.io, device.series = IO, SERIES
    await api.update()
    assert device.count("io") == 3
    assert "output_solar" in api.getSensors()["sensors"]

    # Unchanged now, so it is reused again.
    await api.update()
    assert device.count("io") == 4  # this read found the list unchanged...
    await api.update()
    assert device.count("io") == 4  # ...so from here on it is reused


async def test_expire_lists_reads_them_again() -> None:
    """After a failed update the coordinator asks for fresh lists."""
    device = FakeDevice()
    api = _api(device)
    await api.update()

    api.expire_lists()
    await api.update()

    assert device.count("io") == 2
    assert device.count("series") == 2


@pytest.mark.parametrize("extra", [1, -1])
async def test_a_row_of_the_wrong_length_fails_the_update(extra: int) -> None:
    """Rows with a value too many or too few are refused, not misread."""
    device = FakeDevice()
    api = _api(device)
    await api.update()

    if extra > 0:
        device.garble_next = extra
    else:
        original = device.get

        async def short_row(url: str, auth: Any = None) -> httpx2.Response:
            response = await original(url, auth)
            if "select" in url:
                body = response.json()
                body[0] = body[0][:-1]
                return httpx2.Response(200, json=body, request=response.request)
            return response

        device.get = short_row  # type: ignore[method-assign]

    with pytest.raises(GarbledAnswerError) as err:
        await api.update()
    # The coordinator treats it like a dropped connection (and retries).
    assert isinstance(err.value, CONNECTION_ERRORS)


async def test_an_error_message_fails_the_update() -> None:
    """A query answered with an error message is refused."""
    device = FakeDevice()
    api = _api(device)
    await api.update()

    device.error_next = True
    with pytest.raises(GarbledAnswerError, match="Invalid series"):
        await api.update()


async def test_an_answer_that_is_not_rows_fails_the_update() -> None:
    """A query answered with something other than rows is refused."""
    device = FakeDevice()
    api = _api(device)
    await api.update()
    original = device.get

    async def not_rows(url: str, auth: Any = None) -> httpx2.Response:
        response = await original(url, auth)
        if "select" in url:
            return httpx2.Response(200, json="oops", request=response.request)
        return response

    device.get = not_rows  # type: ignore[method-assign]

    with pytest.raises(GarbledAnswerError, match="not a list of rows"):
        await api.update()


def test_a_library_object_without_a_connection_is_not_paced() -> None:
    """If the library keeps no ``_connection``, requests are simply not spaced."""

    class NoConnection(Iotawatt):
        def __init__(self) -> None:
            pass

    api = build_api(NoConnection)

    assert isinstance(api, gentle.GentleMixin)
    assert not hasattr(api, "_connection")


async def test_requests_are_spaced() -> None:
    """At least REQUEST_GAP seconds pass between two requests."""
    device = FakeDevice()
    with patch.object(gentle, "REQUEST_GAP", 0.05):
        api = _api(device)
        await asyncio.gather(api.update())
    gaps = [b - a for a, b in zip(device.times, device.times[1:], strict=False)]
    assert len(gaps) >= 3
    assert min(gaps) >= 0.045


def test_a_library_without_the_methods_is_used_unchanged() -> None:
    """An old or different library falls back to polling as before."""

    class OldApi:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

    assert type(build_api(OldApi)) is OldApi


@pytest.mark.expect_log(
    r"Ignoring impossible reset time .* from IoTaWatt sensor (heat_pump|solar)\.wh;"
)
async def test_coordinator_retries_a_garbled_answer_with_fresh_lists(
    hass: HomeAssistant,
) -> None:
    """End to end: a garbled answer is retried, and the lists are read again."""
    device = FakeDevice()
    with (
        patch(
            "custom_components.iotawatt.coordinator.httpx_client.get_async_client",
            return_value=device,
        ),
        patch("custom_components.iotawatt.coordinator.RETRY_DELAY", 0),
    ):
        entry = MockConfigEntry(domain=DOMAIN, data={"host": "iotawatt.local"})
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        coordinator = entry.runtime_data
        assert device.count("io") == 1

        await coordinator.async_refresh()
        assert device.count("io") == 1  # reused

        device.garble_next = 1
        await coordinator.async_refresh()
        await hass.async_block_till_done()

        assert coordinator.last_update_success
        assert device.count("io") == 2  # read again for the retry


# Short enough to have passed by the next update. Not zero, which would also
# make a list that was read a moment ago count as changed.
_JUST_PASSED = 1e-9


def _move_readings(device: FakeIotawatt, step: int) -> None:
    """Change the live readings in the status answer, as a real device does."""
    for series in device.series:
        series.value += step
        if series.status is None:
            continue  # an output, or a made-up input: built from ``value``
        key = "Vrms" if "Vrms" in series.status else "Watts"
        reading = series.status[key]
        series.status[key] = (
            f"{int(reading) + step:>2d}" if key == "Watts" else reading + step
        )


@pytest.fixture
async def moving_entry(
    hass: HomeAssistant, fake_recorded_iotawatt: FakeIotawatt
) -> AsyncGenerator[MockConfigEntry]:
    """The integration set up against the recorded device, with no request gap."""
    with patch.object(gentle, "REQUEST_GAP", 0):
        entry = MockConfigEntry(
            domain=DOMAIN, data={"host": fake_recorded_iotawatt.host}
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry


async def test_live_readings_do_not_count_as_a_changed_list(
    moving_entry: MockConfigEntry, fake_recorded_iotawatt: FakeIotawatt
) -> None:
    """The status answer carries readings; only its lists decide on a re-read."""
    device = fake_recorded_iotawatt
    coordinator = moving_entry.runtime_data

    # The refresh time passes, and the readings have moved since the first read.
    with patch.object(gentle, "LIST_REFRESH", _JUST_PASSED):
        _move_readings(device, 1)
        await coordinator.async_refresh()
    assert device.count("io") == 2

    # The lists are the same, so they are reused for another ten minutes.
    for step in (2, 3, 4):
        _move_readings(device, step)
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert device.count("io") == 2
    assert device.count("series") == 2


@pytest.mark.parametrize(("attribute", "new"), [("name", "Renamed"), ("unit", "Amps")])
# The old name is then missing for a while, which is logged.
@pytest.mark.expect_log("is missing from the device's answer")
async def test_a_changed_output_is_still_checked_again_next_update(
    moving_entry: MockConfigEntry,
    fake_recorded_iotawatt: FakeIotawatt,
    attribute: str,
    new: str,
) -> None:
    """A new output name or unit is read again at once, readings moving or not."""
    device = fake_recorded_iotawatt
    coordinator = moving_entry.runtime_data
    output = next(s for s in device.series if s.channel is None)
    setattr(output, attribute, new)

    with patch.object(gentle, "LIST_REFRESH", _JUST_PASSED):
        _move_readings(device, 1)
        await coordinator.async_refresh()
    assert device.count("io") == 2

    for step in (2, 3, 4):
        _move_readings(device, step)
        await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert device.count("io") == 3  # once more, then reused again
    assert device.count("series") == 3
