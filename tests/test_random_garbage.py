"""Damage the device's answers at random and check the recovery (issue #217).

The real integration and library run against ``tests/fake_iotawatt``. Each
seed is one test, and the same seed always does the same thing.

For a longer run than CI does: ``IOTAWATT_FUZZ_SEEDS=2000 pytest -n 4
tests/test_random_garbage.py``. A failure prints the damaged answer.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
import math
import os
import random
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.sensor import IotaWattSensor
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .fake_iotawatt import FakeIotawatt
from .fake_iotawatt.damage import damage
from .fake_iotawatt.device import Series
from .log_check import EXPECT_UNREACHABLE

# What damaged answers are expected to log: rejected readings, failed status
# reads and, on Home Assistant 2026.11, an unreachable device.
_REJECTED = pytest.mark.expect_log(
    r"Ignoring impossible (Watts|WattHours|Amps|PF) reading .+ from IoTaWatt sensor",
    r"Ignoring impossible reset time .+ from IoTaWatt sensor",
    r"Status request failed: (JSONDecodeError|UnicodeDecodeError|ValueError)\(",
)

SEEDS = range(int(os.environ.get("IOTAWATT_FUZZ_SEEDS", "20")))
# Damaged answers in one test.
ROUNDS = 6
# Good updates within which every sensor has to be right again.
GOOD_UPDATES = 3

# The largest value a sensor may show, by its unit (docs/fixes.md). Power
# factor is shown as a percentage.
LIMITS = {
    "V": 1_200,
    "A": 10_000,
    "W": 10_400_000,
    "VA": 10_400_000,
    "var": 10_400_000,
    "VAR": 10_400_000,
    "Wh": 250_000_000,
    "VARh": 250_000_000,
    "Hz": 100,
    "%": 110,
}


@pytest.fixture(autouse=True)
def every_sensor_on():
    """Also check the sensors that are off by default, such as voltage."""
    with patch.object(
        IotaWattSensor, "entity_registry_enabled_default", property(lambda _: True)
    ):
        yield


@pytest.fixture(autouse=True)
def no_waiting():
    """Do not wait between requests or before the second try."""
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        yield


class Damager:
    """Damages the next answers of one kind, and remembers what it sent."""

    def __init__(self, rng: random.Random, device: FakeIotawatt) -> None:
        """Attach to the fake device."""
        self.rng = rng
        self.kind = ""
        self.skip = 0
        self.times = 0
        self.sent: list[str] = []
        device.mangle = self

    def arm(self, kind: str) -> None:
        """Damage one or two answers of ``kind``, the first or a later one."""
        self.kind = kind
        # An update makes two queries, and the second try asks again.
        self.skip = self.rng.choice((0, 0, 1)) if kind == "query" else 0
        self.times = self.rng.choice((1, 1, 2))

    def __call__(self, kind: str, body: bytes) -> bytes:
        """Return the body to send."""
        if kind != self.kind or not self.times:
            return body
        if self.skip:
            self.skip -= 1
            return body
        self.times -= 1
        damaged = damage(self.rng, body)
        self.sent.append(f"{kind}: {damaged[:2000]!r}")
        return damaged


async def _setup(hass: HomeAssistant, host: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: host}, title="t")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _update(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Poll the readings and the device status, as their timers would."""
    await entry.runtime_data.async_refresh()
    await entry.runtime_data.device_status.async_refresh()
    await hass.async_block_till_done()


def _states(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, State]:
    registry = er.async_get(hass)
    return {
        e.entity_id: state
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if (state := hass.states.get(e.entity_id)) is not None
    }


def _impossible(states: dict[str, State]) -> list[str]:
    """Return the states that no real device could have produced."""
    wrong = []
    for entity_id, state in states.items():
        unit = state.attributes.get("unit_of_measurement")
        if unit not in LIMITS or state.state in ("unknown", "unavailable"):
            continue
        try:
            number = float(state.state)
        except ValueError:
            wrong.append(f"{entity_id} = {state.state!r}")
            continue
        if not math.isfinite(number) or abs(number) > LIMITS[unit]:
            wrong.append(f"{entity_id} = {state.state!r}")
    return wrong


def _not_back(before: dict[str, State], after: dict[str, State]) -> list[str]:
    """Return the entities that do not show what they showed before."""
    wrong = []
    for entity_id, old in before.items():
        new = after.get(entity_id)
        if new is not None and new.state == old.state:
            continue
        if new is not None and old.attributes.get("device_class") == "timestamp":
            # The fake counts restart and connection times back from "now".
            try:
                apart = datetime.fromisoformat(new.state) - datetime.fromisoformat(
                    old.state
                )
            except ValueError:
                pass
            else:
                if abs(apart) < timedelta(minutes=1):
                    continue
        wrong.append(f"{entity_id}: {old.state!r} -> {new and new.state!r}")
    return wrong


# Home Assistant's one line for a read that failed, which is what should happen
# with a damaged answer. (The readings' line is only an error before Home
# Assistant 2026.12.)
EXPECTED_ERRORS = ("Error fetching t status data: ", "Error fetching t data: ")


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Return everything logged as an error, or as unexpected.

    Each comes with the exception that was logged with it, if any.
    """
    found = []
    for when in ("setup", "call"):
        for record in caplog.get_records(when):
            message = record.getMessage()
            if not (
                record.levelno >= logging.ERROR
                or "Unexpected error" in message
                or (record.levelno >= logging.WARNING and record.exc_info)
            ) or message.startswith(EXPECTED_ERRORS):
                continue
            if record.exc_info and (error := record.exc_info[1]):
                message = f"{message} [{type(error).__name__}: {error}]"
            found.append(message)
    return found


def known_bug(problem: str, damager: Damager) -> int | None:
    """Return the open issue that explains this problem, if one does.

    Keep these narrow, and delete the line when the issue is fixed
    (tests/test_garbage_bugs.py has each one as a fixed test).
    """
    if (
        "OverflowError: int too large" in problem
        or "ValueError: could not convert string to float" in problem
        or "it has the non-numeric value" in problem
        or problem.endswith(("= 'True'", "= 'False'"))
    ):
        return 225
    if (
        damager.kind == "wifi"
        and problem.startswith("Unexpected error fetching")
        and ("[TypeError" in problem or "[AttributeError" in problem)
    ):
        return 226
    if "InvalidURL" in problem:
        return 227
    # A unit from a failed update stays: power factor is no longer a percentage.
    if damager.kind == "io" and problem == "sensor.t_pf_out: '90.0' -> '0.9'":
        return 234
    if "is longer than 255" in problem:
        return 229
    return None


def _check(problems: list[str], damager: Damager) -> None:
    """Fail on a new problem; stop the test as expected on a known one."""
    bugs = {known_bug(problem, damager) for problem in problems}
    sent = "\n".join(damager.sent)
    assert None not in bugs, "\n".join([*problems, sent])
    if bugs:
        pytest.xfail(f"known bug: {', '.join(f'#{bug}' for bug in sorted(bugs))}")


def _device(seed: int) -> FakeIotawatt:
    """Odd seeds use the answers recorded from a real 14-circuit device."""
    if seed % 2:
        return FakeIotawatt.from_recording()
    fake = FakeIotawatt()
    # Units whose values are converted or limited differently.
    fake.series += [Series("pf_out", "PF", 0.9), Series("amps_out", "Amps", 4.0)]
    return fake


@pytest.fixture
async def device(socket_enabled, seed: int):
    """A fake IoTaWatt for this seed."""
    fake = _device(seed)
    await fake.start()
    yield fake
    await fake.stop()


@_REJECTED
@EXPECT_UNREACHABLE
@pytest.mark.parametrize("seed", SEEDS)
async def test_damaged_answers_while_running(
    hass: HomeAssistant,
    device: FakeIotawatt,
    caplog: pytest.LogCaptureFixture,
    seed: int,
) -> None:
    """Every sensor survives a damaged answer and is right again afterwards."""
    rng = random.Random(seed)
    damager = Damager(rng, device)
    entry = await _setup(hass, device.host)
    assert entry.state is ConfigEntryState.LOADED
    await _update(hass, entry)
    good = _states(hass, entry)

    for _ in range(ROUNDS):
        kind = rng.choice(("io", "series", "query", "query", "device_status"))
        if kind in ("io", "series"):
            entry.runtime_data.api.expire_lists()  # otherwise not asked for
        damager.arm(kind)
        await _update(hass, entry)

        states = _states(hass, entry)
        _check(_errors(caplog) + _impossible(states), damager)
        sent = "\n".join(damager.sent)
        assert good.keys() <= states.keys(), sent

        damager.times = 0
        for _ in range(GOOD_UPDATES):
            await _update(hass, entry)
            if entry.runtime_data.last_update_success and not _not_back(
                good, _states(hass, entry)
            ):
                break
        _check(_errors(caplog), damager)
        assert entry.runtime_data.last_update_success, sent
        _check(_not_back(good, _states(hass, entry)), damager)


@_REJECTED
@EXPECT_UNREACHABLE
@pytest.mark.parametrize("seed", SEEDS)
async def test_damaged_answers_during_setup(
    hass: HomeAssistant,
    device: FakeIotawatt,
    caplog: pytest.LogCaptureFixture,
    seed: int,
) -> None:
    """A damaged answer while starting up does not need a manual reload."""
    rng = random.Random(seed)
    damager = Damager(rng, device)
    damager.arm(rng.choice(("wifi", "io", "series", "query", "device_status")))

    entry = await _setup(hass, device.host)

    _check(_errors(caplog) + _impossible(_states(hass, entry)), damager)
    sent = "\n".join(damager.sent)
    assert entry.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY), sent

    damager.times = 0
    if entry.state is ConfigEntryState.SETUP_RETRY:
        # Home Assistant tries again by itself.
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=10))
        await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.state is ConfigEntryState.LOADED, sent
    entry.runtime_data.api.expire_lists()  # as happens after ten minutes
    for _ in range(GOOD_UPDATES):
        await _update(hass, entry)

    states = _states(hass, entry)
    _check(_errors(caplog) + _impossible(states), damager)
    shown = {
        (s.attributes.get("friendly_name"), s.state)
        for s in states.values()
        if "type" in s.attributes
    }
    for series in device.series:
        if series.unit == "Watts":
            assert any(
                str(name).endswith(series.name) and float(value) == series.value
                for name, value in shown
                if value not in ("unknown", "unavailable")
            ), f"{series.name} is missing or wrong\n{sent}"
