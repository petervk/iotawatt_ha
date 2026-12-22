"""Tests for giving entries made before the unique ID change one (#83)."""

from typing import Any
from unittest.mock import patch

from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

# Fake addresses: host name -> the MAC address that device reports ("" = none).
DEVICES = {"old.local": "AABBCCDDEE01", "twin.local": "AABBCCDDEE01", "none.local": ""}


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
        mac = DEVICES[self._ip] or "AABBCCDDEE99"
        return {
            "sensors": {
                "input_1": Sensor(
                    "1", "heat_pump", None, "Input", "Watts", 1.0, None, mac
                )
            }
        }


@pytest.fixture(autouse=True)
def fake_library():
    """Use the fake in the coordinator."""
    with patch("custom_components.iotawatt.coordinator.Iotawatt", FakeIotawatt):
        yield


def _old_entry(hass: HomeAssistant, host: str) -> MockConfigEntry:
    """An entry as made before the unique ID change: none set."""
    entry = MockConfigEntry(domain=DOMAIN, data={"host": host}, title=host)
    entry.add_to_hass(hass)
    return entry


async def test_old_entry_gets_the_device_mac_as_unique_id(hass: HomeAssistant) -> None:
    """An entry without a unique ID loads and is given the device's MAC."""
    entry = _old_entry(hass, "old.local")
    assert entry.unique_id is None

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == "AABBCCDDEE01"


async def test_entry_keeps_an_existing_unique_id(hass: HomeAssistant) -> None:
    """An entry that already has a unique ID is left alone."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={"host": "old.local"}, unique_id="AABBCCDDEE01"
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == "AABBCCDDEE01"


async def test_device_without_mac_still_loads(hass: HomeAssistant) -> None:
    """If the device reports no MAC, the entry loads and stays without one."""
    entry = _old_entry(hass, "none.local")

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id is None


# The "unique IDs" errors are the bug in issue #207: take those two patterns out
# when it is fixed.
@pytest.mark.expect_log(
    r"Not setting the unique ID of twin\.local",
    r"does not generate unique IDs\. ID \S+-status-connectivity already exists",
    r"does not generate unique IDs\. ID \S+-input-1-Watts already exists",
)
async def test_two_old_entries_for_one_device_both_load(hass: HomeAssistant) -> None:
    """Only one entry can hold the MAC; the other still loads, without one."""
    first = _old_entry(hass, "old.local")
    second = _old_entry(hass, "twin.local")

    # Setting up the domain loads every entry of it.
    await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()

    assert first.state is ConfigEntryState.LOADED
    assert second.state is ConfigEntryState.LOADED
    assert sorted(str(e.unique_id) for e in (first, second)) == [
        "AABBCCDDEE01",
        "None",
    ]
