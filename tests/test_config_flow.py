"""Tests for adding an IoTaWatt through the setup flow."""

from typing import Any
from unittest.mock import patch

from iotawattpy.sensor import Sensor
import pytest

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

# Fake addresses: host name -> the MAC address that device reports.
DEVICES = {"first.local": "AABBCCDDEE01", "second.local": "AABBCCDDEE02"}


class FakeIotawatt:
    """Stands in for the library; the device's MAC depends on the host."""

    def __init__(self, name, host, client, username, password, **kw: Any) -> None:
        self._ip = host
        self._macAddress = ""

    async def connect(self) -> bool:
        self._macAddress = DEVICES[self._ip]
        return True

    async def update(self, lastUpdate=None) -> None:
        return

    def getSensors(self) -> dict[str, Any]:
        mac = DEVICES[self._ip]
        return {
            "sensors": {
                "input_1": Sensor(
                    "1", "heat_pump", None, "Input", "Watts", 1.0, None, mac
                )
            }
        }


@pytest.fixture(autouse=True)
def fake_library():
    """Use the fake in the coordinator and the config flow."""
    with (
        patch("custom_components.iotawatt.coordinator.Iotawatt", FakeIotawatt),
        patch("custom_components.iotawatt.config_flow.Iotawatt", FakeIotawatt),
    ):
        yield


async def _add(hass: HomeAssistant, host: str) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": host}
    )
    await hass.async_block_till_done()
    return result


async def test_new_entry_uses_the_device_mac_as_unique_id(hass: HomeAssistant) -> None:
    """The entry's unique ID is the MAC address the device reports."""
    result = await _add(hass, "first.local")

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "AABBCCDDEE01"


async def test_same_device_cannot_be_added_twice(hass: HomeAssistant) -> None:
    """Adding a device that is already set up aborts, even under another host."""
    await _add(hass, "first.local")
    DEVICES["first-again.local"] = "AABBCCDDEE01"
    try:
        result = await _add(hass, "first-again.local")
    finally:
        del DEVICES["first-again.local"]

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_two_different_devices_are_both_added(hass: HomeAssistant) -> None:
    """Two devices with different MAC addresses each get an entry."""
    first = await _add(hass, "first.local")
    second = await _add(hass, "second.local")

    assert first["type"] is FlowResultType.CREATE_ENTRY
    assert second["type"] is FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2
