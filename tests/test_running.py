"""Things that change while Home Assistant runs (issue #216, part A).

End to end against ``tests/fake_iotawatt``: midnight, an error reply to the
status read, and inputs or outputs added, renamed or removed on the device.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
    do_adhoc_statistics,
    statistics_during_period,
)

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.missing import MISSING_POLLS_BEFORE_REMOVAL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .fake_iotawatt import FakeIotawatt, Fault
from .fake_iotawatt.device import Series

MAC = "AABBCCDDEEFF"  # the fake device's made-up address


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations():
    """Replace the conftest fixture of the same name.

    The recorder fixture must be created before ``hass``, so each test asks for
    ``fail_on_unexpected_log`` and ``enable_custom_integrations`` itself.
    """


@pytest.fixture(autouse=True)
def no_delays():
    """Do not wait between requests or before the retry."""
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        yield


@pytest.fixture
def setup_in(fail_on_unexpected_log, hass: HomeAssistant, enable_custom_integrations):
    """Return a function that sets the integration up against the fake."""

    async def _setup(device: FakeIotawatt) -> MockConfigEntry:
        entry = MockConfigEntry(domain=DOMAIN, data={"host": device.host}, title="t")
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    return _setup


async def _poll(hass: HomeAssistant, entry: MockConfigEntry, times: int = 1) -> None:
    for _ in range(times):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done(wait_background_tasks=True)


def _entity_id(hass: HomeAssistant, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)


def _state(hass: HomeAssistant, unique_id: str) -> str:
    return hass.states.get(_entity_id(hass, unique_id)).state


# -- midnight -------------------------------------------------------------------

ENERGY = f"{MAC}-input-1-WattHours"  # heat_pump's energy since midnight


async def test_midnight_moves_the_reset_time_in_the_same_update(
    setup_in, hass: HomeAssistant, fake_iotawatt, freezer
) -> None:
    """The energy value starts again and ``last_reset`` moves to the new day."""
    freezer.move_to("2026-10-20 23:59:30+00:00")
    fake_iotawatt.series[1].wh = 7000.0
    entry = await setup_in(fake_iotawatt)
    before = hass.states.get(_entity_id(hass, ENERGY))
    assert before.state == "7000"
    assert before.attributes["last_reset"] == "2026-10-20T00:00:00"

    freezer.move_to("2026-10-21 00:00:30+00:00")
    fake_iotawatt.series[1].wh = 3.0
    await _poll(hass, entry)

    after = hass.states.get(_entity_id(hass, ENERGY))
    assert after.state == "3"
    assert after.attributes["last_reset"] == "2026-10-21T00:00:00"


async def test_hourly_statistics_have_no_jump_across_midnight(
    recorder_mock, setup_in, hass: HomeAssistant, fake_iotawatt, freezer
) -> None:
    """Each hour counts the energy used in it, with no jump or negative step."""
    freezer.move_to("2026-10-20 23:00:00+00:00")
    fake_iotawatt.series[1].wh = 6900.0
    entry = await setup_in(fake_iotawatt)
    entity_id = _entity_id(hass, ENERGY)

    for time, wh in (
        ("2026-10-20 23:30:00+00:00", 6950.0),
        ("2026-10-20 23:59:30+00:00", 7000.0),
        ("2026-10-21 00:00:30+00:00", 3.0),
        ("2026-10-21 00:30:00+00:00", 40.0),
    ):
        freezer.move_to(time)
        fake_iotawatt.series[1].wh = wh
        await _poll(hass, entry)

    start = dt_util.parse_datetime("2026-10-20 23:00:00+00:00")
    assert start is not None
    freezer.move_to("2026-10-21 01:00:00+00:00")
    # Home Assistant makes an hour's row when it compiles its last five minutes.
    for window in range(24):
        do_adhoc_statistics(hass, start=start + timedelta(minutes=5 * window))
    await async_wait_recording_done(hass)

    stats = statistics_during_period(
        hass, start, None, {entity_id}, "hour", None, {"sum"}
    )[entity_id]

    # 100 Wh before midnight; after it 40 Wh, counted from zero.
    assert [round(row["sum"], 3) for row in stats] == [100.0, 140.0]


# -- an error reply to the status read --------------------------------------------


@pytest.mark.parametrize("fault", [Fault.SERVER_ERROR, Fault.ERROR_REPLY])
@pytest.mark.expect_log("Error fetching t status data")
async def test_an_error_reply_to_the_status_read_fails_it_and_recovers(
    setup_in, hass: HomeAssistant, fake_iotawatt, fault: str
) -> None:
    """HTTP 500 is a failure, whatever the body; the next good read recovers."""
    entry = await setup_in(fake_iotawatt)
    status = entry.runtime_data.device_status
    signal = next(
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.translation_key == "wifi_signal"
    )
    assert hass.states.get(signal).state == "-60"

    fake_iotawatt.inject(fault, "device_status")
    await status.async_refresh()
    await hass.async_block_till_done()

    assert not status.last_update_success
    assert hass.states.get(signal).state == "unavailable"

    await status.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get(signal).state == "-60"


# -- inputs and outputs changed on the device ----------------------------------

# The two lists are read again after this long (gentle.LIST_REFRESH).
LATER = timedelta(seconds=601)


@pytest.mark.parametrize(
    ("added", "power", "energy"),
    [
        (
            Series("dryer", "Watts", 300.0, channel=3, wh=2.0),
            f"{MAC}-input-3-Watts",
            f"{MAC}-input-3-WattHours",
        ),
        (
            Series("garage", "Watts", 300.0, wh=2.0),
            f"{MAC}_Output_garage",
            f"{MAC}_Output_garage.wh",
        ),
    ],
    ids=["input", "output"],
)
async def test_an_added_series_appears_without_a_restart(
    setup_in, hass: HomeAssistant, fake_iotawatt, freezer, added, power, energy
) -> None:
    """A new input or output gets its sensors once the lists are read again."""
    entry = await setup_in(fake_iotawatt)

    fake_iotawatt.series.append(added)
    freezer.tick(LATER)
    await _poll(hass, entry, times=2)  # created once two updates agree

    assert _state(hass, power) == "300"
    assert _state(hass, energy) == "2"


async def test_a_renamed_input_keeps_its_entities_under_the_new_name(
    setup_in, hass: HomeAssistant, fake_iotawatt
) -> None:
    """An input is known by its channel, so its entities and history stay."""
    entry = await setup_in(fake_iotawatt)
    ids = (f"{MAC}-input-1-Watts", ENERGY)
    before = [_entity_id(hass, unique_id) for unique_id in ids]

    fake_iotawatt.series[1].name = "boiler"
    fake_iotawatt.series[1].value = 900.0
    await _poll(hass, entry)  # the old name is refused; fresh lists are read

    assert [_entity_id(hass, unique_id) for unique_id in ids] == before
    power, energy = (hass.states.get(entity_id) for entity_id in before)
    assert power.state == "900"
    assert power.attributes["friendly_name"].endswith("boiler")
    assert energy.attributes["friendly_name"].endswith("boiler.wh")


@pytest.mark.expect_log(
    r"IoTaWatt sensor output_total\S* \(total(\.wh)?\) (is|was) missing"
)
async def test_a_renamed_output_is_a_new_sensor(
    setup_in, hass: HomeAssistant, fake_iotawatt
) -> None:
    """An output is known by its name: the old sensors go, new ones appear."""
    entry = await setup_in(fake_iotawatt)
    old = f"{MAC}_Output_total"
    new = f"{MAC}_Output_house"

    fake_iotawatt.series[3].name = "house"
    await _poll(hass, entry, times=2)

    assert _state(hass, new) == "450"
    assert _state(hass, old) == "unavailable"

    await _poll(hass, entry, times=MISSING_POLLS_BEFORE_REMOVAL)

    assert _entity_id(hass, old) is None
    assert _entity_id(hass, f"{old}.wh") is None
    assert _state(hass, new) == "450"


@pytest.mark.parametrize(
    ("index", "power"),
    [
        pytest.param(
            2,
            f"{MAC}-input-2-Watts",
            marks=pytest.mark.expect_log(r"\(solar(\.wh)?\) (is|was) missing"),
        ),
        pytest.param(
            3,
            f"{MAC}_Output_total",
            marks=pytest.mark.expect_log(r"\(total(\.wh)?\) (is|was) missing"),
        ),
    ],
    ids=["input", "output"],
)
async def test_a_removed_series_goes_after_the_hold(
    setup_in, hass: HomeAssistant, fake_iotawatt, index: int, power: str
) -> None:
    """Unavailable first, deleted after enough polls; the others carry on."""
    entry = await setup_in(fake_iotawatt)

    del fake_iotawatt.series[index]
    await _poll(hass, entry)

    assert _state(hass, power) == "unavailable"
    assert _state(hass, f"{MAC}-input-1-Watts") == "850"

    await _poll(hass, entry, times=MISSING_POLLS_BEFORE_REMOVAL - 1)

    assert _entity_id(hass, power) is None
    assert _state(hass, f"{MAC}-input-1-Watts") == "850"
