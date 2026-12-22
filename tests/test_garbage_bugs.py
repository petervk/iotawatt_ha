"""Damaged answers that the random test found the integration mishandles.

Each test is one damaged answer, sent to the real integration and library
running against ``tests/fake_iotawatt``. For a newly found bug, mark its test
``xfail(strict=True)`` with the issue number and add a matching line to
``known_bug`` in ``test_random_garbage.py``; the fix removes both.
"""

from __future__ import annotations

import json
import logging
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.sensor import IotaWattSensor
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .fake_iotawatt import FakeIotawatt
from .fake_iotawatt.device import Series
from .log_check import EXPECT_UNREACHABLE


@pytest.fixture(autouse=True)
def no_waiting():
    """Do not wait between requests or before the second try."""
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        yield


async def _setup(hass: HomeAssistant, host: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: host}, title="t")
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _answer(device: FakeIotawatt, kind: str, body: str) -> None:
    """Make every later request of ``kind`` get this body."""
    device.mangle = lambda asked, good: body.encode() if asked == kind else good


def _unexpected(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.ERROR and "Unexpected error" in r.getMessage()
    ]


@pytest.mark.expect_log("Ignoring impossible (\\w+ reading|reset time)")
@pytest.mark.parametrize("value", [True, False, "0.5"], ids=["true", "false", "text"])
async def test_a_reading_that_is_not_a_number_is_not_shown(
    hass: HomeAssistant, fake_iotawatt: FakeIotawatt, value: object
) -> None:
    """True, false or a text in place of a power reading is rejected."""
    entry = await _setup(hass, fake_iotawatt.host)

    _answer(fake_iotawatt, "query", json.dumps([[121.5, value, -400, 450]]))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("sensor.t_heat_pump").state == "unknown"


@pytest.mark.expect_log("Ignoring impossible (\\w+ reading|reset time)")
async def test_a_huge_whole_number_is_not_shown(
    hass: HomeAssistant, fake_iotawatt: FakeIotawatt
) -> None:
    """A whole number too large to be a float is rejected like other garbage."""
    entry = await _setup(hass, fake_iotawatt.host)

    _answer(fake_iotawatt, "query", json.dumps([[121.5, 10**400, -400, 450]]))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("sensor.t_heat_pump").state == "unknown"


@pytest.mark.parametrize(
    "body",
    ["null", '{"wifi":[]}', '{"wifi":{"mac":2}}'],
    ids=["null", "list", "number-mac"],
)
async def test_a_garbled_wifi_answer_is_not_an_unexpected_error(
    hass: HomeAssistant,
    fake_iotawatt: FakeIotawatt,
    caplog: pytest.LogCaptureFixture,
    body: str,
) -> None:
    """A Wi-Fi status that cannot be read counts as a failed connection."""
    _answer(fake_iotawatt, "wifi", body)

    await _setup(hass, fake_iotawatt.host)

    assert not _unexpected(caplog)


async def test_an_unprintable_series_name_is_not_an_unexpected_error(
    hass: HomeAssistant,
    fake_iotawatt: FakeIotawatt,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A control character in a name must not break the query address."""
    names = [("Voltage", "Volts"), ("heat\tpump", "Watts"), ("solar", "Watts")]
    series = [{"name": name, "unit": unit} for name, unit in names]
    _answer(fake_iotawatt, "series", json.dumps({"series": series}))

    await _setup(hass, fake_iotawatt.host)

    assert not _unexpected(caplog)


async def test_a_series_list_with_an_entry_missing_shows_no_power_as_voltage(
    hass: HomeAssistant, fake_recorded_iotawatt: FakeIotawatt
) -> None:
    """A list that lost one input must not move readings between sensors."""
    # The voltage sensor is off by default.
    with patch.object(
        IotaWattSensor, "entity_registry_enabled_default", property(lambda _: True)
    ):
        entry = await _setup(hass, fake_recorded_iotawatt.host)
    assert hass.states.get("sensor.t_voltage").state == "117.9"
    api = entry.runtime_data.api
    listed = (await api._getQueryShowSeries()).json()["series"]
    del listed[0]  # "Voltage": every input now gets the next one's name and unit
    _answer(fake_recorded_iotawatt, "series", json.dumps({"series": listed}))

    api.expire_lists()
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    # 1936.5 is circuit_2's power: it must not show as a voltage (#228).
    assert hass.states.get("sensor.t_voltage").state == "unavailable"

    fake_recorded_iotawatt.mangle = None
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    assert hass.states.get("sensor.t_voltage").state == "117.9"


async def test_a_very_long_network_name_is_not_an_error(
    hass: HomeAssistant,
    fake_iotawatt: FakeIotawatt,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Home Assistant refuses a state longer than 255 characters."""
    _answer(
        fake_iotawatt,
        "device_status",
        json.dumps({"wifi": {"mac": "AA:BB:CC:DD:EE:FF", "SSID": "x" * 300}}),
    )

    await _setup(hass, fake_iotawatt.host)

    assert not [r for r in caplog.records if "longer than 255" in r.getMessage()]


@EXPECT_UNREACHABLE
async def test_a_unit_from_a_failed_update_does_not_stick(
    hass: HomeAssistant, fake_iotawatt: FakeIotawatt
) -> None:
    """A bad unit in an update that fails must not change the sensor for good."""
    fake_iotawatt.series.append(Series("pf_out", "PF", 0.9))
    with patch.object(
        IotaWattSensor, "entity_registry_enabled_default", property(lambda _: True)
    ):
        entry = await _setup(hass, fake_iotawatt.host)
        # The first try gets a wrong unit, the second try half an answer.
        damages = [
            lambda body: body.replace(b'"units":"PF"', b'"units":"abc"'),
            lambda body: body[:20],
        ]
        fake_iotawatt.mangle = lambda kind, body: (
            damages.pop(0)(body) if kind == "io" and damages else body
        )

        entry.runtime_data.api.expire_lists()
        for _ in range(3):
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()

    assert hass.states.get("sensor.t_pf_out").state == "90.0"


@pytest.mark.parametrize(
    "body",
    ["null", '{"wifi":{"mac":2}}'],
    ids=["null", "number-mac"],
)
async def test_a_garbled_wifi_answer_in_the_setup_form_cannot_connect(
    hass: HomeAssistant, fake_iotawatt: FakeIotawatt, body: str
) -> None:
    """The form says it could not connect, not that something unknown failed."""
    _answer(fake_iotawatt, "wifi", body)

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_USER},
        data={CONF_HOST: fake_iotawatt.host},
    )

    assert result["errors"] == {"base": "cannot_connect"}
