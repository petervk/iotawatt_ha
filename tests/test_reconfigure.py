"""Tests for changing the host, username and password of an existing entry (#71)."""

from typing import Any
from unittest.mock import patch

import httpx2
from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_IGNORE, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo

MAC = "AA:BB:CC:DD:EE:FF"
OTHER_MAC = "11:22:33:44:55:66"
OLD_HOST = "iotawatt.local"
NEW_HOST = "iotawatt-new.local"
OFFLINE_HOST = "offline.local"


class _Network:
    """Fake hosts: host name -> (MAC it reports, password it accepts or None)."""

    def __init__(self) -> None:
        self.devices: dict[str, tuple[str, str | None]] = {
            OLD_HOST: (MAC, "old"),
            NEW_HOST: (MAC, "old"),
        }

    def api(self) -> type:
        network = self

        class FakeApi:
            def __init__(self, name, host, client, username, password, **kw: Any):
                self.host = host
                self.password = password
                self._macAddress = ""

            async def connect(self) -> bool:
                if self.host not in network.devices:
                    raise httpx2.ConnectError("no route")
                mac, password = network.devices[self.host]
                self._macAddress = mac.replace(":", "")
                return password is None or self.password == password

            async def update(self, lastUpdate=None) -> None:
                return

            def getSensors(self) -> dict[str, Any]:
                return {
                    "sensors": {
                        "input_3": Sensor(
                            "3",
                            "heat_pump",
                            None,
                            "Input",
                            "Watts",
                            1.0,
                            None,
                            network.devices[self.host][0].replace(":", ""),
                        )
                    }
                }

        return FakeApi


@pytest.fixture
def network():
    """Patch the library in the coordinator and the config flow."""
    network = _Network()
    api = network.api()
    with (
        patch("custom_components.iotawatt.coordinator.Iotawatt", api),
        patch("custom_components.iotawatt.config_flow.Iotawatt", api),
    ):
        yield network


async def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=OLD_HOST,
        unique_id=MAC.replace(":", ""),
        data={"host": OLD_HOST, "username": "admin", "password": "old"},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _start(hass: HomeAssistant, entry: MockConfigEntry):
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    return result


async def test_new_host_is_saved_and_reloads(
    hass: HomeAssistant, network: _Network
) -> None:
    """The same device at a new address keeps the entry and its credentials."""
    entry = await _entry(hass)
    result = await _start(hass, entry)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": NEW_HOST}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {"host": NEW_HOST, "username": "admin", "password": "old"}
    assert entry.title == NEW_HOST
    assert entry.unique_id == "AABBCCDDEEFF"
    assert entry.state is ConfigEntryState.LOADED


async def test_unreachable_host_shows_error_and_changes_nothing(
    hass: HomeAssistant, network: _Network
) -> None:
    """A host that does not answer is refused."""
    entry = await _entry(hass)
    result = await _start(hass, entry)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": OFFLINE_HOST}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    assert entry.data["host"] == OLD_HOST


async def test_different_device_aborts(hass: HomeAssistant, network: _Network) -> None:
    """A host that answers with another device's MAC is refused."""
    network.devices["other.local"] = (OTHER_MAC, "old")
    entry = await _entry(hass)
    result = await _start(hass, entry)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "other.local"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert entry.data["host"] == OLD_HOST
    assert entry.unique_id == "AABBCCDDEEFF"


async def test_different_device_that_is_also_discovered_aborts(
    hass: HomeAssistant, network: _Network
) -> None:
    """A waiting discovery card for the other device does not change the answer."""
    network.devices["other.local"] = (OTHER_MAC, None)
    entry = await _entry(hass)
    discovered = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_DHCP},
        data=DhcpServiceInfo(
            ip="other.local",
            hostname="iotawatt",
            macaddress=OTHER_MAC.replace(":", "").lower(),
        ),
    )
    assert discovered["type"] is FlowResultType.FORM
    result = await _start(hass, entry)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "other.local"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert entry.data["host"] == OLD_HOST


async def test_password_changed_on_device_asks_for_login(
    hass: HomeAssistant, network: _Network
) -> None:
    """If the stored login no longer works, the flow asks for a new one."""
    entry = await _entry(hass)
    network.devices[NEW_HOST] = (MAC, "new")
    result = await _start(hass, entry)

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": NEW_HOST}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure_auth"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "admin", "password": "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data["host"] == OLD_HOST

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "boss", "password": "new"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {"host": NEW_HOST, "username": "boss", "password": "new"}
    assert entry.state is ConfigEntryState.LOADED


async def test_login_step_still_checks_the_device_identity(
    hass: HomeAssistant, network: _Network
) -> None:
    """A different device that asks for a login is refused after the login too."""
    network.devices["other.local"] = (OTHER_MAC, "secret")
    entry = await _entry(hass)
    result = await _start(hass, entry)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "other.local"}
    )
    assert result["step_id"] == "reconfigure_auth"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "admin", "password": "secret"}
    )

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert entry.data["host"] == OLD_HOST


async def _old_entry(hass: HomeAssistant, network: _Network) -> MockConfigEntry:
    """An entry made before unique IDs, whose device has since moved."""
    del network.devices[OLD_HOST]
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=OLD_HOST,
        data={"host": OLD_HOST, "username": "admin", "password": "old"},
    )
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.unique_id is None
    return entry


def _register_sensor(hass: HomeAssistant, entry: MockConfigEntry, mac: str) -> None:
    """A sensor left in the registry from when the entry last worked."""
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{mac.replace(':', '')}-input-3-Watts",
        config_entry=entry,
    )


async def _reconfigure(hass: HomeAssistant, entry: MockConfigEntry, host: str):
    result = await _start(hass, entry)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": host}
    )
    await hass.async_block_till_done()
    return result


@pytest.mark.parametrize("has_sensor", [True, False])
async def test_entry_without_unique_id_can_be_reconfigured(
    hass: HomeAssistant, network: _Network, has_sensor: bool
) -> None:
    """An old entry is given the MAC of the device at the new address."""
    entry = await _old_entry(hass, network)
    if has_sensor:
        _register_sensor(hass, entry, MAC)

    result = await _reconfigure(hass, entry, NEW_HOST)

    assert result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == NEW_HOST
    assert entry.unique_id == "AABBCCDDEEFF"
    assert entry.state is ConfigEntryState.LOADED


async def test_entry_without_unique_id_refuses_a_different_device(
    hass: HomeAssistant, network: _Network
) -> None:
    """The registry's sensors tell which device an old entry belongs to."""
    network.devices["other.local"] = (OTHER_MAC, "old")
    entry = await _old_entry(hass, network)
    _register_sensor(hass, entry, MAC)

    result = await _reconfigure(hass, entry, "other.local")

    assert result["reason"] == "wrong_device"
    assert entry.data["host"] == OLD_HOST
    assert entry.unique_id is None


async def test_entry_without_unique_id_refuses_a_device_already_set_up(
    hass: HomeAssistant, network: _Network
) -> None:
    """Two entries never get the same device."""
    entry = await _old_entry(hass, network)
    MockConfigEntry(
        domain=DOMAIN, unique_id="AABBCCDDEEFF", data={"host": NEW_HOST}
    ).add_to_hass(hass)

    result = await _reconfigure(hass, entry, NEW_HOST)

    assert result["reason"] == "used_by_other_entry"
    assert entry.data["host"] == OLD_HOST
    assert entry.unique_id is None


@pytest.mark.expect_log(r"Not setting the unique ID of iotawatt-new\.local")
async def test_ignored_discovery_does_not_block_an_old_entry(
    hass: HomeAssistant, network: _Network
) -> None:
    """An ignored card for this device leaves the address free to change."""
    entry = await _old_entry(hass, network)
    MockConfigEntry(
        domain=DOMAIN, unique_id="AABBCCDDEEFF", source=SOURCE_IGNORE, data={}
    ).add_to_hass(hass)

    result = await _reconfigure(hass, entry, NEW_HOST)

    assert result["reason"] == "reconfigure_successful"
    assert entry.data["host"] == NEW_HOST
    assert entry.unique_id is None
