"""Tests for finding an IoTaWatt on the network (DHCP name and mDNS) (#75, #91)."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx2
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo

MANIFEST = Path(__file__).parent.parent / "custom_components/iotawatt/manifest.json"
MAC = "AABBCCDDEEFF"
HOST = "192.0.2.10"
NEW_HOST = "192.0.2.20"

# host -> (MAC the device reports, password it wants or None)
DEVICES: dict[str, tuple[str, str | None]] = {}


class FakeApi:
    """Stands in for the library: answers like the devices in DEVICES."""

    def __init__(self, name, host, client, username, password, **kw: Any):
        self.host = host
        self.password = password
        self._macAddress = ""

    async def connect(self) -> bool:
        if self.host not in DEVICES:
            raise httpx2.ConnectError("no route")
        mac, password = DEVICES[self.host]
        self._macAddress = mac
        return password is None or self.password == password

    async def update(self, lastUpdate=None) -> None:
        return

    def getSensors(self) -> dict[str, Any]:
        return {"sensors": {}}


@pytest.fixture(autouse=True)
def network():
    """Patch the library in the coordinator and the config flow."""
    DEVICES.clear()
    with (
        patch("custom_components.iotawatt.coordinator.Iotawatt", FakeApi),
        patch("custom_components.iotawatt.config_flow.Iotawatt", FakeApi),
    ):
        yield DEVICES
    DEVICES.clear()


def dhcp(ip: str = HOST) -> DhcpServiceInfo:
    """What Home Assistant hands over when a device named iotawatt asks DHCP."""
    return DhcpServiceInfo(ip=ip, hostname="iotawatt", macaddress=MAC.lower())


def zeroconf(ip: str = HOST) -> ZeroconfServiceInfo:
    """What Home Assistant hands over for the device's _http._tcp announcement."""
    return ZeroconfServiceInfo(
        ip_address=__import__("ipaddress").ip_address(ip),
        ip_addresses=[__import__("ipaddress").ip_address(ip)],
        port=80,
        hostname="iotawatt.local.",
        type="_http._tcp.local.",
        name="IotaWatt._http._tcp.local.",
        properties={},
    )


def test_manifest_lists_both_discovery_methods() -> None:
    """The manifest tells Home Assistant what to match."""
    manifest = json.loads(MANIFEST.read_text())
    assert manifest["dhcp"] == [{"hostname": "iotawatt*"}]
    assert manifest["zeroconf"] == [{"type": "_http._tcp.local.", "name": "iotawatt*"}]


@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
async def test_new_device_is_offered_and_added(hass: HomeAssistant, source, info):
    """A found device asks for a click, then is set up with its MAC as ID."""
    DEVICES[HOST] = (MAC, None)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": source}, data=info()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"
    assert result["description_placeholders"] == {"host": HOST}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == HOST
    assert result["data"] == {"host": HOST}
    assert result["result"].unique_id == MAC


@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
async def test_found_device_with_password_asks_for_login(
    hass: HomeAssistant, source, info
):
    """A device that wants a login asks for it after the click."""
    DEVICES[HOST] = (MAC, "secret")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": source}, data=info()
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "auth"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "admin", "password": "secret"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"host": HOST, "username": "admin", "password": "secret"}
    assert result["result"].unique_id == MAC


@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
async def test_known_device_at_new_address_updates_the_host(
    hass: HomeAssistant, source, info
):
    """A device that moved keeps its entry; only the host changes."""
    DEVICES[NEW_HOST] = (MAC, None)
    entry = MockConfigEntry(
        domain=DOMAIN, data={"host": HOST, "username": "u"}, unique_id=MAC
    )
    entry.add_to_hass(hass)
    with patch("custom_components.iotawatt.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": source}, data=info(NEW_HOST)
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == {"host": NEW_HOST, "username": "u"}


@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
async def test_known_device_at_same_address_changes_nothing(
    hass: HomeAssistant, source, info
):
    """Seeing a configured device again leaves its entry as it is."""
    DEVICES[HOST] = (MAC, None)
    entry = MockConfigEntry(domain=DOMAIN, data={"host": HOST}, unique_id=MAC)
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": source}, data=info()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == {"host": HOST}


@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
async def test_found_device_that_does_not_answer_is_not_offered(
    hass: HomeAssistant, source, info
):
    """A name that matches but is not reachable shows nothing."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": source}, data=info()
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_found_device_with_wrong_login_shows_the_error(hass: HomeAssistant):
    """A wrong password after discovery stays on the login form."""
    DEVICES[HOST] = (MAC, "secret")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "admin", "password": "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_zeroconf_device_with_password_already_set_up_updates_host(
    hass: HomeAssistant,
):
    """If the MAC is only known after login, a configured device is still found."""
    DEVICES[NEW_HOST] = (MAC, "secret")
    entry = MockConfigEntry(domain=DOMAIN, data={"host": HOST}, unique_id=MAC)
    entry.add_to_hass(hass)
    with patch("custom_components.iotawatt.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_ZEROCONF}, data=zeroconf(NEW_HOST)
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"username": "admin", "password": "secret"}
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["host"] == NEW_HOST


async def test_device_that_goes_away_before_the_click_is_not_added(
    hass: HomeAssistant,
):
    """If the device stops answering while the question is open, nothing is added."""
    DEVICES[HOST] = (MAC, None)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=dhcp()
    )
    DEVICES.clear()
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"
