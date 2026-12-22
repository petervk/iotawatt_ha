"""Tests for the diagnostics download."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import patch

import httpx2
from iotawattpy.sensor import Sensor
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.diagnostics import async_get_config_entry_diagnostics
from homeassistant.core import HomeAssistant

from .log_check import EXPECT_UNREACHABLE

MAC = "AABBCCDDEEFF"


class FakeApi:
    """Stands in for the library."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.sensors = {
            "input_3": Sensor(
                "3", "heat_pump", None, "Input", "Watts", 100.0, None, MAC
            ),
        }

    async def connect(self) -> bool:
        return True

    async def update(self, lastUpdate=None) -> None:
        return None

    def getSensors(self) -> dict[str, Any]:
        return {"sensors": self.sensors}


async def test_diagnostics_redacts_and_lists_sensors(hass: HomeAssistant) -> None:
    """Host and credentials are redacted; the MAC address is not included."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"host": "192.168.1.50", "username": "admin", "password": "secret"},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", FakeApi):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["entry"]["data"] == {
        "host": "**REDACTED**",
        "username": "**REDACTED**",
        "password": "**REDACTED**",
    }
    assert result["coordinator"]["last_update_success"] is True
    assert result["sensors"] == [
        {
            "name": "heat_pump",
            "type": "Input",
            "channel": "3",
            "unit": "Watts",
            "value": 100.0,
            "begin": None,
            "held_while_missing": False,
        }
    ]
    text = repr(result)
    for secret in ("192.168.1.50", "admin", "secret", MAC):
        assert secret not in text


async def test_diagnostics_include_device_settings(hass: HomeAssistant) -> None:
    """Settings that rarely change are in the file, not in entities."""
    from tests.test_device_status import (
        FULL,
        MAC as STATUS_MAC,
        _api,
        _Connection,
        _Response,
    )

    connection = _Connection()
    connection.answer = _Response(FULL)
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iota.test"})
    entry.add_to_hass(hass)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(connection)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["device_settings"] == {
        "update_channel": "MINOR",
        "timezone_offset_hours": -5,
        "daylight_saving_allowed": True,
        "admin_password_set": True,
        "user_password_set": False,
        "local_access_without_password": True,
    }
    text = repr(result)
    for private in ("192.0.2.5", "ssid", STATUS_MAC):
        assert private not in text


async def test_diagnostics_without_status_have_no_settings(
    hass: HomeAssistant,
) -> None:
    """No status answer gives an empty settings section, not an error."""
    entry = MockConfigEntry(domain=DOMAIN, data={"host": "iota.test"})
    entry.add_to_hass(hass)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", FakeApi):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["device_settings"] is None


@EXPECT_UNREACHABLE
async def test_diagnostics_show_device_health_and_errors(
    hass: HomeAssistant, freezer
) -> None:
    """Device health, failed polls and errors are in the file, addresses are not."""
    from tests.test_device_status import GOOD, MAC as STATUS_MAC, NOW, _api, _Connection

    connection = _Connection()
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"host": "iota.test", "username": "admin", "password": "hunter22"},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.iotawatt.coordinator.Iotawatt", _api(connection)):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["device"] == {
        "firmware": "02_08_03",
        "last_restart": datetime.fromtimestamp(NOW - 1_805_282, UTC).isoformat(),
        "free_memory_bytes": 23848,
        "wifi_signal_dbm": GOOD["wifi"]["RSSI"],
        "datalog_delay_seconds": 19,
    }
    assert result["status_read"] == {"last_update_success": True, "last_error": None}
    assert result["coordinator"]["failed_polls_in_a_row"] == 0
    assert result["coordinator"]["last_error"] is None

    # An error text with the address and password in it, as a library may give.
    connection.power_fails = True
    connection.error = httpx2.ConnectError("http://admin:hunter22@iota.test/status")
    coordinator = entry.runtime_data
    with patch("custom_components.iotawatt.coordinator.RETRY_DELAY", 0):
        for _ in range(2):
            await coordinator.async_refresh()
    await coordinator.device_status.async_refresh()

    result = await async_get_config_entry_diagnostics(hass, entry)

    assert result["coordinator"]["failed_polls_in_a_row"] == 2
    assert result["coordinator"]["last_error"] == {
        "type": "UpdateFailedUnreachable",
        "reason": "update_unreachable",
        "cause": "ConnectTimeout",
    }
    assert result["status_read"] == {
        "last_update_success": False,
        "last_error": {
            "type": "UpdateFailedUnreachable",
            "reason": "update_unreachable",
        },
    }
    # The last good readings stay in the file.
    assert result["device"]["firmware"] == "02_08_03"
    text = repr(result)
    for private in ("iota.test", "hunter22", "admin:", "192.0.2.5", "ssid", STATUS_MAC):
        assert private not in text
