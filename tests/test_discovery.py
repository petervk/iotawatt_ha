"""Tests for finding an IoTaWatt on the network (DHCP name and mDNS) (#75, #91)."""

import json
from pathlib import Path
import socket
from typing import Any
from unittest.mock import patch

import httpx2
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.loader import async_get_dhcp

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
    assert manifest["dhcp"] == [{"hostname": "iotawatt*"}, {"registered_devices": True}]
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


async def test_renamed_device_gets_its_new_address(hass: HomeAssistant):
    """Home Assistant follows a set-up device by MAC address, whatever its name (#201)."""
    DEVICES[HOST] = DEVICES[NEW_HOST] = (MAC, None)
    entry = MockConfigEntry(domain=DOMAIN, data={"host": HOST}, unique_id=MAC)
    entry.add_to_hass(hass)

    # What Home Assistant asks of the manifest before it watches registered MACs.
    matchers = await async_get_dhcp(hass)
    assert {"domain": DOMAIN, "registered_devices": True} in matchers

    renamed = DhcpServiceInfo(
        ip=NEW_HOST, hostname="powermeter", macaddress=MAC.lower()
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=renamed
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data == {"host": NEW_HOST}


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


LOGIN = {"username": "admin", "password": "secret"}


def resolving(names: dict[str, str]):
    """Make the network resolve these host names, and no others."""

    def getaddrinfo(host, port, *args: Any, **kwargs: Any):
        if host not in names:
            raise socket.gaierror("unknown name")
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (names[host], 0))]

    return patch("socket.getaddrinfo", getaddrinfo)


@pytest.mark.parametrize(
    "configured",
    [HOST, f"{HOST}:80", "iotawatt.local", "IotaWatt.local.", "iotawatt.lan"],
)
@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
async def test_configured_device_with_password_is_not_offered_again(
    hass: HomeAssistant, source, info, configured
):
    """Seeing a configured device that wants a login shows no card."""
    DEVICES[HOST] = (MAC, "secret")
    MockConfigEntry(
        domain=DOMAIN, data={"host": configured, **LOGIN}, unique_id=MAC
    ).add_to_hass(hass)

    with resolving({"iotawatt.lan": HOST}):
        result = await _discover(hass, source, info)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize("configured", ["192.0.2.99", "gone.lan"])
async def test_other_device_with_password_is_still_offered(
    hass: HomeAssistant, configured
):
    """An entry at another address does not hide a found device."""
    DEVICES[HOST] = (MAC, "secret")
    MockConfigEntry(
        domain=DOMAIN, data={"host": configured}, unique_id="112233445566"
    ).add_to_hass(hass)

    with resolving({}):
        result = await _discover(hass, SOURCE_ZEROCONF, zeroconf)

    assert result["step_id"] == "discovery_confirm"


async def test_new_device_at_a_configured_address_is_offered_by_dhcp(
    hass: HomeAssistant,
):
    """DHCP carries the MAC, so a different device on a reused address shows."""
    DEVICES[HOST] = (MAC, "secret")
    MockConfigEntry(
        domain=DOMAIN, data={"host": HOST}, unique_id="112233445566"
    ).add_to_hass(hass)

    result = await _discover(hass, SOURCE_DHCP, dhcp)

    assert result["step_id"] == "discovery_confirm"


@pytest.mark.parametrize("first", [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)])
async def test_repeated_announcements_with_password_give_one_card(
    hass: HomeAssistant, first
):
    """Every further mDNS announcement is refused while a card is waiting."""
    DEVICES[HOST] = (MAC, "secret")
    await _discover(hass, *first)

    for _ in range(2):
        result = await _discover(hass, SOURCE_ZEROCONF, zeroconf)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_in_progress"

    assert len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 1


async def test_card_is_closed_when_the_device_is_added_by_name(hass: HomeAssistant):
    """Typing a name closes the mDNS card waiting at that name's address."""
    DEVICES[HOST] = (MAC, "secret")
    DEVICES["iotawatt.lan"] = (MAC, "secret")
    await _discover(hass, SOURCE_ZEROCONF, zeroconf)

    with resolving({"iotawatt.lan": HOST}):
        result = await _log_in(hass, await _add_by_hand(hass, "iotawatt.lan"))

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


@pytest.mark.expect_log("^Unexpected exception$")
@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
async def test_device_answering_with_an_unexpected_error_is_not_offered(
    hass: HomeAssistant, source, info
):
    """An answer the library cannot handle shows no card."""
    DEVICES[HOST] = (MAC, None)

    with patch.object(FakeApi, "connect", side_effect=ValueError("garbled")):
        result = await _discover(hass, source, info)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unknown"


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


async def _discover(hass: HomeAssistant, source, info):
    """Start a discovery flow, leaving its card waiting."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": source}, data=info()
    )


async def _add_by_hand(hass: HomeAssistant, host: str = HOST):
    """Add integration -> IoTaWatt, with the address typed in."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": host}
    )


async def _log_in(hass: HomeAssistant, result):
    """Fill in the login form of a flow."""
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"username": "admin", "password": "secret"}
    )


@pytest.mark.parametrize("password", [None, "secret"])
@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
async def test_offered_device_can_be_added_by_hand(
    hass: HomeAssistant, source, info, password
):
    """A waiting discovery card does not block adding the device, and goes away."""
    DEVICES[HOST] = (MAC, password)
    await _discover(hass, source, info)

    result = await _add_by_hand(hass)
    if password:
        assert result["step_id"] == "auth"
        result = await _log_in(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == MAC
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


@pytest.mark.parametrize("finished", [0, 1])
async def test_either_of_two_cards_can_be_finished(hass: HomeAssistant, finished):
    """With a card from mDNS then one from DHCP, finishing one removes both."""
    DEVICES[HOST] = (MAC, "secret")
    first = await _discover(hass, SOURCE_ZEROCONF, zeroconf)
    second = await _discover(hass, SOURCE_DHCP, dhcp)
    assert first["type"] is FlowResultType.FORM
    assert second["type"] is FlowResultType.FORM

    chosen = (first, second)[finished]["flow_id"]
    result = await hass.config_entries.flow.async_configure(chosen, {})
    result = await _log_in(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.config_entries.flow.async_progress_by_handler(DOMAIN) == []


async def test_card_for_another_device_stays(hass: HomeAssistant):
    """Adding one device leaves the card of a different one alone."""
    DEVICES[HOST] = (MAC, None)
    DEVICES[NEW_HOST] = ("112233445566", "secret")
    await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_ZEROCONF}, data=zeroconf(NEW_HOST)
    )

    result = await _add_by_hand(hass)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.flow.async_progress_by_handler(DOMAIN)) == 1


async def test_second_automatic_discovery_is_still_refused(hass: HomeAssistant):
    """Home Assistant seeing the device again does not add a second card."""
    DEVICES[HOST] = (MAC, None)
    await _discover(hass, SOURCE_DHCP, dhcp)

    for source, info in ((SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)):
        result = await _discover(hass, source, info)
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_in_progress"
