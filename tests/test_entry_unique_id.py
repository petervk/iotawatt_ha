"""Tests for giving entries made before the unique ID change one (#83)."""

from typing import Any
from unittest.mock import patch

from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

# The second entry for one device is refused on purpose (#207).
_REFUSED = pytest.mark.expect_log(
    r'Error setting up entry twin\.local for iotawatt: "twin\.local" is the same'
)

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


def _issues(hass: HomeAssistant) -> list[ir.IssueEntry]:
    """The integration's open repair issues."""
    registry = ir.async_get(hass)
    return [i for i in registry.issues.values() if i.domain == DOMAIN]


def _entities(hass: HomeAssistant, entry: MockConfigEntry) -> list[er.RegistryEntry]:
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


async def _two_old_entries(
    hass: HomeAssistant,
) -> tuple[MockConfigEntry, MockConfigEntry]:
    """Set up two old entries for one device; return the loaded and the refused."""
    first = _old_entry(hass, "old.local")
    second = _old_entry(hass, "twin.local")
    # Setting up the domain loads every entry of it.
    await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    by_id = sorted((first, second), key=lambda e: str(e.unique_id))
    return by_id[0], by_id[1]


@_REFUSED
async def test_second_old_entry_for_one_device_is_stopped_with_a_repair(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """The second entry does not run; a repair notice names both (#207)."""
    loaded, refused = await _two_old_entries(hass)

    assert loaded.state is ConfigEntryState.LOADED
    assert loaded.unique_id == "AABBCCDDEE01"
    assert refused.state is ConfigEntryState.SETUP_ERROR
    assert refused.unique_id is None
    assert _entities(hass, loaded)
    assert _entities(hass, refused) == []
    assert "does not generate unique IDs" not in caplog.text

    (issue,) = _issues(hass)
    assert issue.translation_key == "duplicate_entry"
    assert issue.translation_placeholders == {
        "duplicate": refused.title,
        "other": loaded.title,
    }


@_REFUSED
@pytest.mark.parametrize("remove_loaded", [True, False])
async def test_removing_either_duplicate_clears_the_repair(
    hass: HomeAssistant, remove_loaded: bool
) -> None:
    """Whichever entry is removed, the other one runs and the notice goes."""
    loaded, refused = await _two_old_entries(hass)
    removed, kept = (loaded, refused) if remove_loaded else (refused, loaded)

    await hass.config_entries.async_remove(removed.entry_id)
    await hass.async_block_till_done()

    assert _issues(hass) == []
    assert kept.state is ConfigEntryState.LOADED
    assert kept.unique_id == "AABBCCDDEE01"
    assert _entities(hass, kept)


async def test_old_entry_loads_when_the_other_is_disabled(hass: HomeAssistant) -> None:
    """A disabled entry does not stop the other one."""
    MockConfigEntry(
        domain=DOMAIN,
        data={"host": "old.local"},
        unique_id="AABBCCDDEE01",
        disabled_by=ConfigEntryDisabler.USER,
    ).add_to_hass(hass)
    entry = _old_entry(hass, "twin.local")

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert _issues(hass) == []


async def test_old_entry_loads_beside_an_ignored_one(hass: HomeAssistant) -> None:
    """An ignored discovery card holds the MAC but is not a second entry."""
    MockConfigEntry(
        domain=DOMAIN, data={}, unique_id="AABBCCDDEE01", source=SOURCE_IGNORE
    ).add_to_hass(hass)
    entry = _old_entry(hass, "twin.local")

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert _issues(hass) == []
