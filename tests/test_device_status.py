"""Tests for the device status diagnostic sensors."""

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch

import httpx2
from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.device_status import (
    STATUS_INTERVAL,
    STATUS_PATH,
    parse_status,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

MAC = "AABBCCDDEEFF"
NOW = 1_796_837_959

# The shape of a real IoTaWatt 02_08_03 answer, with made-up values.
GOOD = {
    "stats": {
        "cyclerate": 643.5,
        "chanrate": 39.7,
        "starttime": NOW - 1_805_282,
        "currenttime": NOW,
        "runseconds": 1_805_282,
        "stack": 23848,
        "version": "02_08_03",
        "frequency": 59.98,
        "lowbat": False,
    },
    "wifi": {
        "connecttime": NOW - 7000,
        "SSID": "ssid",
        "IP": "192.0.2.5",
        "channel": 11,
        "RSSI": -72,
        "mac": "AA:BB:CC:DD:EE:FF",
    },
    "datalogs": [
        {"id": "Current", "firstkey": 1, "lastkey": NOW - 4, "size": 1, "interval": 5},
        {
            "id": "History",
            "firstkey": 1,
            "lastkey": NOW - 19,
            "size": 1,
            "interval": 60,
        },
    ],
}


class _Response:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    def raise_for_status(self) -> None:
        if self.status != 200:
            request = httpx2.Request("GET", "http://x")
            raise httpx2.HTTPStatusError(
                "bad", request=request, response=httpx2.Response(self.status)
            )

    def json(self) -> Any:
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _Connection:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.answer: Any = _Response(GOOD)
        self.error: Exception | None = None
        self.power_fails = False

    async def get(self, url: str, username: str | None, password: str | None) -> Any:
        self.urls.append(url)
        if self.error:
            raise self.error
        return self.answer


def _api(connection: _Connection | None) -> type:
    class FakeApi:
        _ip = "iota.test"
        _username = None
        _password = None

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            if connection is not None:
                self._connection = connection

        async def connect(self) -> bool:
            return True

        async def update(self, lastUpdate=None) -> None:
            if connection is not None and connection.power_fails:
                raise httpx2.ConnectTimeout("timed out")

        def getSensors(self) -> dict[str, Any]:
            return {
                "sensors": {
                    "input_3": Sensor(
                        "3", "heat_pump", None, "Input", "Watts", 100.0, None, MAC
                    )
                }
            }

    return FakeApi


@pytest.fixture(autouse=True)
def _no_retry_delay():
    """Do not wait between a failed request and its retry."""
    with patch("custom_components.iotawatt.coordinator.RETRY_DELAY", 0):
        yield


async def _setup(hass: HomeAssistant, connection: _Connection | None) -> Any:
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iota.test"})
    entry.add_to_hass(hass)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(connection)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def _state(hass: HomeAssistant, domain: str, key: str):
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{MAC}-status-{key}")
    assert entity_id, key
    return registry, entity_id


async def test_sensors_report_device_status(hass: HomeAssistant) -> None:
    """The status answer becomes diagnostic sensors on the IoTaWatt's device."""
    connection = _Connection()
    await _setup(hass, connection)

    assert connection.urls == [f"http://iota.test{STATUS_PATH}"]
    registry, entity_id = _state(hass, "sensor", "last_restart")
    assert (
        hass.states.get(entity_id).state
        == datetime.fromtimestamp(NOW - 1_805_282, UTC).isoformat()
    )
    assert registry.async_get(entity_id).entity_category == "diagnostic"

    _, wifi = _state(hass, "sensor", "wifi_signal")
    assert hass.states.get(wifi).state == "-72"
    _, memory = _state(hass, "sensor", "free_memory")
    assert float(hass.states.get(memory).state) == pytest.approx(23848)
    _, delay = _state(hass, "sensor", "datalog_delay")
    assert hass.states.get(delay).state == "19"
    _, battery = _state(hass, "binary_sensor", "clock_battery_low")
    assert hass.states.get(battery).state == "off"

    # Uptime and line frequency are off until the user turns them on.
    registry = er.async_get(hass)
    for key in ("uptime", "line_frequency"):
        entry = registry.async_get(
            registry.async_get_entity_id("sensor", DOMAIN, f"{MAC}-status-{key}")
        )
        assert entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION

    # Same device as the power sensors, with the firmware version.
    device = dr.async_get(hass).async_get(registry.async_get(entity_id).device_id)
    assert device.sw_version == "02_08_03"
    power = registry.async_get(hass.states.get("sensor.mock_title_heat_pump").entity_id)
    assert power.device_id == device.id


async def test_status_is_read_every_five_minutes(hass: HomeAssistant, freezer) -> None:
    """One small request per interval, and none while the power poll fails."""
    connection = _Connection()
    await _setup(hass, connection)
    assert len(connection.urls) == 1

    freezer.tick(STATUS_INTERVAL)
    from pytest_homeassistant.common import async_fire_time_changed

    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert len(connection.urls) == 2

    connection.power_fails = True
    # The power poll fails first; then the status read is skipped.
    for step in (timedelta(seconds=31), STATUS_INTERVAL):
        freezer.tick(step)
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
    assert len(connection.urls) == 2


async def test_failed_status_does_not_stop_setup(hass: HomeAssistant) -> None:
    """If the status read fails, power sensors still load; no status entities."""
    connection = _Connection()
    connection.error = httpx2.ConnectTimeout("timed out")
    entry = await _setup(hass, connection)

    assert entry.state.value == "loaded"
    registry = er.async_get(hass)
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{MAC}-status-wifi_signal")
        is None
    )
    assert hass.states.get("sensor.mock_title_heat_pump") is not None


async def test_library_without_connection_adds_no_status_sensors(
    hass: HomeAssistant,
) -> None:
    """An unsupported library gives only the power sensors."""
    entry = await _setup(hass, None)
    assert entry.state.value == "loaded"
    registry = er.async_get(hass)
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{MAC}-status-wifi_signal")
        is None
    )


def test_parse_ignores_nonsense() -> None:
    """Impossible or missing values become None instead of odd states."""
    status = parse_status(
        {
            "stats": {
                "starttime": 5,
                "currenttime": 6,
                "runseconds": -1,
                "stack": "x",
                "lowbat": "no",
            },
            "wifi": {"RSSI": 40, "mac": 7},
            "datalogs": "none",
        }
    )
    assert status.start_time is None
    assert status.run_seconds is None
    assert status.free_memory is None
    assert status.low_battery is None
    assert status.rssi is None
    assert status.mac is None
    assert status.datalog_delay is None
    with pytest.raises(ValueError, match="not an object"):
        parse_status([])


async def test_wifi_details_are_reported(hass: HomeAssistant) -> None:
    """Network name, IP address, channel and when the Wi-Fi link came up."""
    await _setup(hass, _Connection())

    _, since = _state(hass, "sensor", "wifi_connected_since")
    assert (
        hass.states.get(since).state
        == datetime.fromtimestamp(NOW - 7000, UTC).isoformat()
    )
    registry, ssid = _state(hass, "sensor", "wifi_ssid")
    assert hass.states.get(ssid).state == "ssid"
    assert registry.async_get(ssid).entity_category == "diagnostic"
    _, address = _state(hass, "sensor", "ip_address")
    assert hass.states.get(address).state == "192.0.2.5"

    # The channel is off until the user turns it on.
    channel = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{MAC}-status-wifi_channel"
    )
    assert (
        registry.async_get(channel).disabled_by == er.RegistryEntryDisabler.INTEGRATION
    )


async def test_connection_sensor_follows_the_power_poll(
    hass: HomeAssistant, freezer
) -> None:
    """On while polls succeed; off (not unavailable) while the device is unreachable."""
    from pytest_homeassistant.common import async_fire_time_changed

    connection = _Connection()
    await _setup(hass, connection)
    registry, entity_id = _state(hass, "binary_sensor", "connectivity")
    assert hass.states.get(entity_id).state == "on"
    entry = registry.async_get(entity_id)
    assert entry.entity_category == "diagnostic"
    assert entry.original_device_class == "connectivity"

    connection.power_fails = True
    freezer.tick(timedelta(seconds=31))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "off"

    connection.power_fails = False
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "on"


async def test_connection_sensor_exists_without_status(hass: HomeAssistant) -> None:
    """A failed status read still leaves the connection sensor."""
    connection = _Connection()
    connection.error = httpx2.ConnectTimeout("timed out")
    await _setup(hass, connection)
    _, entity_id = _state(hass, "binary_sensor", "connectivity")
    assert hass.states.get(entity_id).state == "on"


def test_parse_wifi_nonsense() -> None:
    """Odd Wi-Fi values become None."""
    status = parse_status(
        {"wifi": {"SSID": "", "IP": 5, "channel": 0, "connecttime": 100}}
    )
    assert status.ssid is None
    assert status.ip_address is None
    assert status.wifi_channel is None
    assert status.wifi_connected is None
