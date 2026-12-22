"""Tests for the device status diagnostic sensors."""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx2
from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.device_status import (
    STATUS_INTERVAL,
    STATUS_PATH,
    parse_status,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from .log_check import EXPECT_UNREACHABLE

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

    # Line frequency is off until the user turns it on.
    registry = er.async_get(hass)
    entry = registry.async_get(
        registry.async_get_entity_id("sensor", DOMAIN, f"{MAC}-status-line_frequency")
    )
    assert entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION

    # Same device as the power sensors, with the firmware version.
    device = dr.async_get(hass).async_get(registry.async_get(entity_id).device_id)
    assert device.sw_version == "02_08_03"
    power = registry.async_get(hass.states.get("sensor.mock_title_heat_pump").entity_id)
    assert power.device_id == device.id


@EXPECT_UNREACHABLE
async def test_status_is_read_every_five_minutes(hass: HomeAssistant, freezer) -> None:
    """One small request per interval, and none while the power poll fails."""
    connection = _Connection()
    await _setup(hass, connection)
    assert len(connection.urls) == 1

    freezer.tick(STATUS_INTERVAL)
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


@pytest.mark.expect_log("Status request failed: ConnectTimeout")
async def test_failed_status_read_is_translated(hass: HomeAssistant) -> None:
    """A failed status read gives a translated error that keeps the cause."""
    connection = _Connection()
    connection.error = httpx2.ConnectTimeout("timed out")
    entry = await _setup(hass, connection)

    error = entry.runtime_data.device_status.last_exception
    assert error.translation_key == "status_failed"
    assert str(error) == "Status request failed: ConnectTimeout('timed out')"


@pytest.mark.expect_log("Status request failed: ConnectTimeout")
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

    # The channel is an attribute of the network, not a sensor of its own.
    assert hass.states.get(ssid).attributes["channel"] == 11
    assert (
        registry.async_get_entity_id("sensor", DOMAIN, f"{MAC}-status-wifi_channel")
        is None
    )


@EXPECT_UNREACHABLE
async def test_connection_sensor_follows_the_power_poll(
    hass: HomeAssistant, freezer
) -> None:
    """On while polls succeed; off (not unavailable) while the device is unreachable."""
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


@pytest.mark.expect_log("Status request failed: ConnectTimeout")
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


# A device with two uploaders, one integration log and every status part.
FULL = {
    **GOOD,
    "datalogs": [
        *GOOD["datalogs"],
        {
            "id": "kWh_total",
            "firstkey": NOW - 86_400,
            "lastkey": NOW - 30,
            "size": 4096,
            "interval": 60,
        },
    ],
    "uploaders": [
        {"id": "emoncms", "status": "running", "lastpost": NOW - 60},
        {
            "id": "influxdb",
            "status": "stopped",
            "lastpost": 0,
            "message": "Last sent query failed. HTTPcode 500",
        },
    ],
    "device": {
        "name": "iotawatt",
        "timediff": -300,
        "allowdst": True,
        "update": "MINOR",
    },
    "passwords": {"admin": True, "user": False, "localAccess": True},
}
FULL["datalogs"][0].update(size=2_000_000)
FULL["datalogs"][1].update(size=8_000_000, firstkey=NOW - 100_000)


def test_parse_every_status_part() -> None:
    """Every part the firmware offers is read, with literal expected values."""
    status = parse_status(FULL)

    assert status.cycle_rate == 643.5
    assert status.channel_rate == 39.7
    assert status.update_class == "MINOR"
    assert status.timezone_offset == -5
    assert status.dst_allowed is True
    assert status.admin_password_set is True
    assert status.user_password_set is False
    assert status.local_access is True
    assert [u.id for u in status.uploaders] == ["emoncms", "influxdb"]
    assert status.uploaders[0].status == "running"
    assert status.uploaders[0].last_post == NOW - 60
    assert status.uploaders[1].last_post is None  # 0 means never
    assert status.uploaders[1].message == "Last sent query failed. HTTPcode 500"
    assert [log.id for log in status.datalogs] == ["Current", "History", "kWh_total"]
    assert status.datalog("kWh_total").size == 4096
    assert status.datalog("Current").size == 2_000_000


def test_parse_new_parts_nonsense() -> None:
    """Wrong types in the new parts give unknown values, never an error."""
    status = parse_status(
        {
            "stats": {"cyclerate": "fast", "chanrate": True},
            "uploaders": [
                "x",
                {"id": "", "status": "running"},
                {
                    "id": "pvoutput",
                    "status": "weird",
                    "lastpost": "never",
                    "message": 5,
                },
            ],
            "datalogs": [None, {"id": "Current", "size": -1, "lastkey": "x"}],
            "device": {"timediff": "north", "allowdst": "yes", "update": 3},
            "passwords": {"admin": 1, "user": None, "localAccess": "true"},
        }
    )

    assert status.cycle_rate is None
    assert status.channel_rate is None
    assert status.uploaders == (type(status.uploaders[0])(id="pvoutput"),)
    assert status.datalog("Current").size is None
    assert status.datalog("Current").last is None
    assert status.update_class is None
    assert status.timezone_offset is None
    assert status.dst_allowed is None
    assert status.admin_password_set is None
    assert status.user_password_set is None
    assert status.local_access is None


def test_status_path_asks_for_every_part_except_inputs_and_outputs() -> None:
    """The one request covers all of the firmware's parts that are not read already."""
    options = set(STATUS_PATH.split("?")[1].split("&"))
    assert options == {
        "stats=yes",
        "wifi=yes",
        "datalogs=yes",
        "uploaders=yes",
        "device=yes",
        "passwords=yes",
    }


# Entities of 2.8.0 to 2.9.x that no longer exist (attributes or diagnostics file).
RETIRED = [
    ("sensor", "uptime"),
    ("sensor", "wifi_channel"),
    ("sensor", "current_datalog_delay"),
    ("sensor", "current_datalog_size"),
    ("sensor", "history_datalog_start"),
    ("sensor", "channel_rate"),
    ("sensor", "update_channel"),
    ("sensor", "timezone_offset"),
    ("sensor", "uploader_emoncms_message"),
    ("sensor", "uploader_influxdb_message"),
    ("sensor", "datalog_kWh_total_size"),
    ("binary_sensor", "daylight_saving"),
    ("binary_sensor", "admin_password_set"),
    ("binary_sensor", "user_password_set"),
    ("binary_sensor", "local_access"),
]


async def test_new_sensors_exist_and_are_off_by_default(hass: HomeAssistant) -> None:
    """The extra sensors are created disabled and report once enabled."""
    connection = _Connection()
    connection.answer = _Response(FULL)
    await _setup(hass, connection)
    registry = er.async_get(hass)

    unique_ids = {
        "sensor": [
            "history_datalog_size",
            "cycle_rate",
            "uploader_emoncms_status",
            "uploader_emoncms_last_post",
            "uploader_influxdb_status",
            "uploader_influxdb_last_post",
        ],
        "binary_sensor": [],
    }
    for domain, keys in unique_ids.items():
        for key in keys:
            entity_id = registry.async_get_entity_id(
                domain, DOMAIN, f"{MAC}-status-{key}"
            )
            assert entity_id, key
            entry = registry.async_get(entity_id)
            assert entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION, key
            assert entry.entity_category == "diagnostic", key

    # What was folded into attributes or the diagnostics file has no entity.
    for domain, key in RETIRED:
        assert (
            registry.async_get_entity_id(domain, DOMAIN, f"{MAC}-status-{key}") is None
        ), key


async def test_new_sensor_values(hass: HomeAssistant) -> None:
    """Once enabled, the new sensors show what the device reported."""
    connection = _Connection()
    connection.answer = _Response(FULL)
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iota.test"})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    # Pre-enable the entities, as a user would in the settings.
    for domain, key in (
        ("sensor", "history_datalog_size"),
        ("sensor", "cycle_rate"),
        ("sensor", "uploader_emoncms_status"),
        ("sensor", "uploader_emoncms_last_post"),
        ("sensor", "uploader_influxdb_status"),
        ("sensor", "uploader_influxdb_last_post"),
    ):
        registry.async_get_or_create(
            domain, DOMAIN, f"{MAC}-status-{key}", config_entry=entry
        )
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(connection)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    def state(domain: str, key: str) -> str:
        entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{MAC}-status-{key}")
        return hass.states.get(entity_id).state

    assert float(state("sensor", "history_datalog_size")) == pytest.approx(8_000_000)
    assert state("sensor", "cycle_rate") == "643.5"
    assert state("sensor", "uploader_emoncms_status") == "running"
    assert (
        state("sensor", "uploader_emoncms_last_post")
        == datetime.fromtimestamp(NOW - 60, UTC).isoformat()
    )
    assert state("sensor", "uploader_influxdb_status") == "stopped"
    assert state("sensor", "uploader_influxdb_last_post") == "unknown"

    def attributes(domain: str, key: str) -> dict[str, Any]:
        entity_id = registry.async_get_entity_id(domain, DOMAIN, f"{MAC}-status-{key}")
        return hass.states.get(entity_id).attributes

    # Slowly changing details are attributes of the sensor they belong to.
    log = attributes("sensor", "history_datalog_size")
    assert log["current_log_size"] == 2_000_000
    assert (
        log["oldest_record"] == datetime.fromtimestamp(NOW - 100_000, UTC).isoformat()
    )
    assert log["other_logs"] == {"kWh_total": 4096}
    assert attributes("sensor", "cycle_rate")["channel_rate"] == 39.7
    assert (
        attributes("sensor", "uploader_influxdb_status")["message"]
        == "Last sent query failed. HTTPcode 500"
    )
    assert "message" not in attributes("sensor", "uploader_emoncms_status")

    # The name tells which uploader a sensor belongs to.
    entity_id = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{MAC}-status-uploader_influxdb_status"
    )
    assert "influxdb" in hass.states.get(entity_id).name.lower()


async def test_retired_entities_are_removed_on_start(hass: HomeAssistant) -> None:
    """Entities of 2.8.0 to 2.9.x that were folded away are deleted, nothing else."""
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iota.test"})
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    kept = [
        ("sensor", f"{MAC}-status-last_restart"),
        ("sensor", f"{MAC}-status-history_datalog_size"),
        ("sensor", f"{MAC}-status-uploader_emoncms_status"),
        ("sensor", f"{MAC}-status-uploader_emoncms_last_post"),
        ("sensor", f"{MAC}-input-3-Watts"),
        ("binary_sensor", f"{MAC}-status-clock_battery_low"),
    ]
    for domain, key in RETIRED:
        registry.async_get_or_create(
            domain, DOMAIN, f"{MAC}-status-{key}", config_entry=entry
        )
    for domain, unique_id in kept:
        registry.async_get_or_create(domain, DOMAIN, unique_id, config_entry=entry)

    connection = _Connection()
    connection.answer = _Response(FULL)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(connection)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    for domain, key in RETIRED:
        assert (
            registry.async_get_entity_id(domain, DOMAIN, f"{MAC}-status-{key}") is None
        ), key
    for domain, unique_id in kept:
        assert registry.async_get_entity_id(domain, DOMAIN, unique_id), unique_id


async def test_uploader_added_after_the_first_answer(
    hass: HomeAssistant, freezer
) -> None:
    """An uploader that shows up in a later answer gets its sensors then."""
    connection = _Connection()
    await _setup(hass, connection)
    registry = er.async_get(hass)
    unique_id = f"{MAC}-status-uploader_emoncms_status"
    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) is None

    connection.answer = _Response(FULL)
    freezer.tick(STATUS_INTERVAL)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) is not None


async def _restart_entity(hass: HomeAssistant) -> str:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("button", DOMAIN, f"{MAC}-command-restart")
    assert entity_id
    return entity_id


async def test_restart_button_is_off_by_default(hass: HomeAssistant) -> None:
    """The restart button is created disabled, as a configuration entity."""
    await _setup(hass, _Connection())
    registry = er.async_get(hass)
    entry = registry.async_get(await _restart_entity(hass))

    assert entry.disabled_by == er.RegistryEntryDisabler.INTEGRATION
    assert entry.entity_category == "config"
    assert entry.original_device_class == "restart"


async def _setup_with_enabled_button(hass: HomeAssistant, connection) -> str:
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iota.test"})
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "button", DOMAIN, f"{MAC}-command-restart", config_entry=entry
    )
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(connection)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return await _restart_entity(hass)


async def test_pressing_restart_sends_the_restart_command(
    hass: HomeAssistant,
) -> None:
    """Pressing the button sends exactly one /command?restart request."""
    connection = _Connection()
    entity_id = await _setup_with_enabled_button(hass, connection)
    connection.urls.clear()

    await hass.services.async_call(
        "button", "press", {"entity_id": entity_id}, blocking=True
    )

    assert connection.urls == ["http://iota.test/command?restart"]


_EN = json.loads(
    (
        Path(__file__).parent.parent / "custom_components/iotawatt/translations/en.json"
    ).read_text(encoding="utf-8")
)
_EXCEPTION_TEXTS = {k: v["message"] for k, v in _EN.get("exceptions", {}).items()}


async def test_restart_refused_without_admin_password(hass: HomeAssistant) -> None:
    """A refused restart shows a clear error and nothing else happens."""
    connection = _Connection()
    entity_id = await _setup_with_enabled_button(hass, connection)
    connection.answer = _Response({}, status=401)

    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    assert err.value.translation_domain == "iotawatt"
    assert err.value.translation_key == "restart_needs_admin"
    assert "admin password" in _EXCEPTION_TEXTS["restart_needs_admin"]


async def test_restart_unreachable_device(hass: HomeAssistant) -> None:
    """An unreachable device gives an error, not a crash."""
    connection = _Connection()
    entity_id = await _setup_with_enabled_button(hass, connection)
    connection.error = httpx2.ConnectTimeout("timed out")

    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    assert err.value.translation_domain == "iotawatt"
    assert err.value.translation_key == "restart_unreachable"
    assert err.value.translation_placeholders == {
        "error": "ConnectTimeout('timed out')"
    }


async def test_restart_needs_a_library_that_can_send_it(hass: HomeAssistant) -> None:
    """With a library that offers no way to send commands, the error says so."""
    entity_id = await _setup_with_enabled_button(hass, None)

    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    assert err.value.translation_domain == "iotawatt"
    assert err.value.translation_key == "restart_unsupported"


async def test_restart_refused_for_another_reason(hass: HomeAssistant) -> None:
    """Any other refusal (here a server error) is shown with its reason."""
    connection = _Connection()
    entity_id = await _setup_with_enabled_button(hass, connection)
    connection.answer = _Response({}, status=500)

    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )

    assert err.value.translation_domain == "iotawatt"
    assert err.value.translation_key == "restart_refused"
    assert "bad" in err.value.translation_placeholders["error"]


def test_every_exception_text_is_in_the_english_file() -> None:
    """Every translated error has a text, and the texts name their fields."""
    assert sorted(_EXCEPTION_TEXTS) == [
        "auth_failed",
        "duplicate_entry",
        "restart_needs_admin",
        "restart_refused",
        "restart_unreachable",
        "restart_unsupported",
        "status_failed",
        "update_unreachable",
        "wrong_device",
    ]
    assert "{error}" in _EXCEPTION_TEXTS["restart_refused"]
    assert "{error}" in _EXCEPTION_TEXTS["restart_unreachable"]
    assert "{error}" in _EXCEPTION_TEXTS["status_failed"]


def test_an_uploader_missing_from_the_answer_has_no_value() -> None:
    """If an uploader is not in the latest answer, its sensors have no value."""
    from custom_components.iotawatt.diagnostic_entities import uploader_descriptions

    status = parse_status(GOOD)
    assert not status.uploaders

    assert [d.value(status) for d in uploader_descriptions("emoncms")] == [None, None]


def test_status_entities_are_skipped_without_a_status_reader() -> None:
    """With no status reader on the entry, no entities are added."""
    from types import SimpleNamespace

    from custom_components.iotawatt.diagnostic_entities import async_add_status_entities

    added: list[Any] = []
    entry = SimpleNamespace(runtime_data=SimpleNamespace(device_status=None))

    async_add_status_entities(entry, added.append, sensors=True)

    assert added == []


# What an unstable device could send: far too big, far too small, not finite.
GARBAGE_NUMBERS = [9.7e18, 1e17, -1e17, float("inf"), float("nan")]

NUMERIC_FIELDS = (
    "current_time",
    "start_time",
    "run_seconds",
    "free_memory",
    "frequency",
    "rssi",
    "datalog_delay",
    "wifi_channel",
    "wifi_connected",
    "cycle_rate",
    "channel_rate",
    "timezone_offset",
)


def _filled(value: float) -> dict[str, Any]:
    """Return a status answer with the same value in every numeric place."""
    stats = ("starttime", "currenttime", "runseconds", "stack", "frequency")
    return {
        "stats": dict.fromkeys((*stats, "cyclerate", "chanrate"), value),
        "wifi": dict.fromkeys(("connecttime", "channel", "RSSI"), value)
        | {"mac": "AA:BB:CC:DD:EE:FF"},
        "datalogs": [
            {"id": "History"}
            | dict.fromkeys(("firstkey", "lastkey", "size", "interval"), value)
        ],
        "uploaders": [{"id": "emoncms", "lastpost": value}],
        "device": {"timediff": value},
    }


@pytest.mark.parametrize("value", GARBAGE_NUMBERS)
def test_parse_rejects_impossible_numbers(value: float) -> None:
    """Every numeric value has limits on both sides."""
    status = parse_status(_filled(value))

    assert {name: getattr(status, name) for name in NUMERIC_FIELDS} == dict.fromkeys(
        NUMERIC_FIELDS
    )
    history = status.datalog("History")
    assert (history.first, history.last, history.size, history.interval) == (
        None,
        None,
        None,
        None,
    )
    assert status.uploaders[0].last_post is None


# (part, key in the answer, DeviceStatus field, lowest and highest value kept,
# the values just outside). The numbers are the guesses in docs/fixes.md.
LIMITS = [
    ("stats", "runseconds", "run_seconds", 0, 315_360_000, -1, 315_360_001),
    ("stats", "stack", "free_memory", 0, 1_000_000, -1, 1_000_001),
    ("stats", "frequency", "frequency", 0, 100, -0.1, 100.1),
    ("stats", "cyclerate", "cycle_rate", 0, 100_000, -1, 100_001),
    ("stats", "chanrate", "channel_rate", 0, 100_000, -1, 100_001),
    ("wifi", "RSSI", "rssi", -150, -1, -151, 0),
    ("wifi", "channel", "wifi_channel", 1, 200, 0, 201),
]


@pytest.mark.parametrize(
    ("part", "key", "field", "low", "high", "under", "over"), LIMITS
)
def test_parse_status_limits(part, key, field, low, high, under, over) -> None:
    """A value at a limit is kept; one just outside it is not."""
    parsed = [
        getattr(parse_status({part: {key: value}}), field)
        for value in (low, high, under, over)
    ]

    assert parsed == [low, high, None, None]


@pytest.mark.parametrize(("minutes", "hours"), [(-840, -14), (840, 14)])
def test_parse_time_zone_limits(minutes: int, hours: int) -> None:
    """Time zones end 14 hours from UTC."""
    over = minutes + (1 if minutes > 0 else -1)

    assert parse_status({"device": {"timediff": minutes}}).timezone_offset == hours
    assert parse_status({"device": {"timediff": over}}).timezone_offset is None


def test_parse_datalog_limits() -> None:
    """Log sizes and record intervals have an upper limit."""
    log = {"id": "History", "size": 1_000_000_000_000, "interval": 86_400}
    over = {"id": "History", "size": 1_000_000_000_001, "interval": 86_401}

    kept = parse_status({"datalogs": [log]}).datalog("History")
    rejected = parse_status({"datalogs": [over]}).datalog("History")

    assert (kept.size, kept.interval) == (1_000_000_000_000, 86_400)
    assert (rejected.size, rejected.interval) == (None, None)


def test_parse_rejects_times_in_the_future(freezer) -> None:
    """A time more than a day ahead of Home Assistant's clock is not believed."""
    freezer.move_to("2026-12-09T12:00:00+00:00")
    day_ahead = 1_796_904_000  # 2026-12-10T12:00:00+00:00

    assert parse_status({"stats": {"starttime": day_ahead}}).start_time == day_ahead
    assert parse_status({"stats": {"starttime": day_ahead + 1}}).start_time is None


async def test_garbage_status_at_startup_creates_every_entity(
    hass: HomeAssistant,
) -> None:
    """Impossible numbers show as unknown, and no entity is missing."""
    connection = _Connection()
    connection.answer = _Response(_filled(9.7e18))
    await _setup(hass, connection)

    for key in (
        "last_restart",
        "wifi_connected_since",
        "wifi_signal",
        "free_memory",
        "datalog_delay",
    ):
        _, entity_id = _state(hass, "sensor", key)
        assert hass.states.get(entity_id).state == "unknown", key


async def test_garbage_time_after_startup_shows_unknown(
    hass: HomeAssistant, freezer
) -> None:
    """A later impossible time replaces the old value with unknown."""
    connection = _Connection()
    await _setup(hass, connection)
    _, restart = _state(hass, "sensor", "last_restart")
    assert hass.states.get(restart).state != "unknown"

    connection.answer = _Response({**GOOD, "stats": {"starttime": 9.7e18}})
    freezer.tick(STATUS_INTERVAL)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert hass.states.get(restart).state == "unknown"


async def _next_read(hass: HomeAssistant, freezer) -> None:
    freezer.tick(STATUS_INTERVAL)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)


def _device(hass: HomeAssistant, entry: MockConfigEntry) -> dr.DeviceEntry:
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return device


@pytest.mark.parametrize("unknown", [None, "", 9])
async def test_firmware_version_follows_the_status(
    hass: HomeAssistant, freezer, unknown: Any
) -> None:
    """A firmware update shows on the device page; an unknown one changes nothing."""
    connection = _Connection()
    entry = await _setup(hass, connection)
    assert _device(hass, entry).sw_version == "02_08_03"

    newer = {**GOOD, "stats": {**GOOD["stats"], "version": "02_09_00"}}
    connection.answer = _Response(newer)
    await _next_read(hass, freezer)
    assert _device(hass, entry).sw_version == "02_09_00"

    stats = {**GOOD["stats"], "version": unknown}
    connection.answer = _Response({**GOOD, "stats": stats})
    await _next_read(hass, freezer)
    assert _device(hass, entry).sw_version == "02_09_00"


async def test_device_page_links_to_the_iotawatt(hass: HomeAssistant) -> None:
    """The Visit link is the stored address, and follows it after a reload."""
    connection = _Connection()
    entry = await _setup(hass, connection)
    assert _device(hass, entry).configuration_url == "http://iota.test"

    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(connection)):
        hass.config_entries.async_update_entry(entry, data={"host": "192.0.2.7"})
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert _device(hass, entry).configuration_url == "http://192.0.2.7"
