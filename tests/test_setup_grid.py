"""Every setup step in every situation, in one table (issue #216, part B).

The steps are Add integration, DHCP, mDNS, Reconfigure and the password request
(reauth). Each row says what is at the address the step points at, which entry
already exists, and whether a discovered card for the device is already
waiting. It checks what the user ends up seeing, the stored entries and the
cards left open. The expected values come from ``docs/fixes.md``.

The real library talks to ``tests/fake_iotawatt``. Its HTTP client is pointed
there, so the addresses in the flows can look like real ones (DHCP gives an
address without a port).

Left out, because they cannot happen:

* "another device" with no entry: any device is then simply a new one.
* Reconfigure and reauth with no entry: both start from an entry.
* Reauth for a device that moved: it only ever talks to the entry's address.
* A waiting card next to an entry at the same address with its unique ID: no
  card is offered for a device that is already set up.
* A waiting card next to a moved entry, unless the device had a login: without
  one, the announcement gives the entry its new address instead of a card. The
  card in those rows appeared while the device asked for its login.
* A waiting card next to an old entry at the same address: it should never be
  offered; the tests at the end cover an entry that takes its ID while a card
  waits.
* Reauth with a waiting card: a card only waits beside an entry that moved,
  which reauth does not apply to.
"""

from __future__ import annotations

from dataclasses import dataclass
from ipaddress import ip_address
from unittest.mock import patch

import httpx2
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.setup import async_setup_component

from .fake_iotawatt import FakeIotawatt

HERE = "192.0.2.10"  # the address the step points at
BEFORE = "192.0.2.20"  # where a moved device was
MAC = "AABBCCDDEEFF"
OTHER_MAC = "112233445566"
LOGIN = {"username": "admin", "password": "secret"}
SOURCES = {"user": SOURCE_USER, "dhcp": SOURCE_DHCP, "mdns": SOURCE_ZEROCONF}


class _Network(httpx2.AsyncBaseTransport):
    """Sends requests for an address to the fake that is there, if any."""

    def __init__(self) -> None:
        self.at: dict[str, FakeIotawatt] = {}
        self._real = httpx2.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        if (device := self.at.get(request.url.host)) is None:
            raise httpx2.ConnectError("no route to host", request=request)
        host, port = device.host.split(":")
        # A copy: the login code reuses the request, with its own address.
        forwarded = httpx2.Request(
            request.method,
            request.url.copy_with(host=host, port=int(port)),
            headers=request.headers,
            stream=request.stream,
            extensions=request.extensions,
        )
        response = await self._real.handle_async_request(forwarded)
        response.request = request
        return response


@pytest.fixture
async def network(socket_enabled):
    """A made-up network with two IoTaWatts, neither plugged in yet."""
    devices = [FakeIotawatt(), FakeIotawatt(mac="11:22:33:44:55:66")]
    for device in devices:
        await device.start()
    net = _Network()
    net.devices = devices
    async with httpx2.AsyncClient(transport=net) as client:
        with (
            patch(
                "homeassistant.helpers.httpx_client.get_async_client",
                return_value=client,
            ),
            patch.object(gentle, "REQUEST_GAP", 0.0),
            patch.object(coordinator, "RETRY_DELAY", 0),
        ):
            yield net
    for device in devices:
        await device.stop()


def _plug_in(network: _Network, device: str) -> None:
    """Put at HERE what the row says: open, login, gone or another device."""
    first, second = network.devices
    first.users = {"admin": "secret"} if device == "login" else {}
    network.at.pop(HERE, None)
    if device != "gone":
        network.at[HERE] = second if device == "other" else first


def _announcement(kind: str, mac: str) -> DhcpServiceInfo | ZeroconfServiceInfo:
    if kind == "dhcp":
        return DhcpServiceInfo(ip=HERE, hostname="iotawatt", macaddress=mac.lower())
    return ZeroconfServiceInfo(
        ip_address=ip_address(HERE),
        ip_addresses=[ip_address(HERE)],
        port=80,
        hostname="iotawatt.local.",
        type="_http._tcp.local.",
        name="IotaWatt._http._tcp.local.",
        properties={},
    )


async def _discover(hass: HomeAssistant, kind: str, mac: str = MAC):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCES[kind]}, data=_announcement(kind, mac)
    )
    await hass.async_block_till_done()
    return result


def _add_entry(hass: HomeAssistant, kind: str) -> MockConfigEntry | None:
    """Add the existing entry: none, same, moved or old (no unique ID)."""
    if kind == "none":
        return None
    host = BEFORE if kind == "moved" else HERE
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=host,
        data={"host": host},
        unique_id=None if kind == "old" else MAC,
    )
    entry.add_to_hass(hass)
    # An entry that has run has entities, which show whose it is.
    er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, f"{MAC}-input-1-Watts", config_entry=entry
    )
    return entry


async def _run(hass: HomeAssistant, step: str, device: str, entry) -> str:
    """Take the step and fill in every form once; return what was seen."""
    flows = hass.config_entries.flow
    if step == "reconfigure":
        result = await entry.start_reconfigure_flow(hass)
        result = await flows.async_configure(result["flow_id"], {"host": HERE})
    elif step == "reauth":
        result = await entry.start_reauth_flow(hass)
    elif step == "user":
        result = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await flows.async_configure(result["flow_id"], {"host": HERE})
    else:
        mac = OTHER_MAC if device == "other" else MAC
        result = await _discover(hass, step, mac)

    seen: list[str] = []
    filled: set[str] = set()
    while result["type"] is FlowResultType.FORM:
        form = result["step_id"]
        errors = (result.get("errors") or {}).get("base")
        seen.append(f"{form}({errors})" if errors else form)
        if form == "discovery_confirm":
            answer = {}
        elif form in ("auth", "reauth_confirm"):
            answer = LOGIN
        elif errors == "invalid_auth":  # Reconfigure asks on the same form
            answer = {"host": HERE, **LOGIN}
        else:
            break
        if form in filled and form != "reconfigure":
            break
        if str(answer) in filled:
            break
        filled |= {form, str(answer)}
        result = await flows.async_configure(result["flow_id"], answer)
        await hass.async_block_till_done()
    await hass.async_block_till_done()

    if result["type"] is FlowResultType.CREATE_ENTRY:
        seen.append("added")
    elif result["type"] is FlowResultType.ABORT:
        seen.append(result["reason"])
    return " > ".join(seen)


def _stored(hass: HomeAssistant) -> str:
    """Describe the entries: address, unique ID and login of each."""
    names = {HERE: "here", BEFORE: "before"}
    ids = {MAC: "id", OTHER_MAC: "other-id", None: "no-id"}
    return ", ".join(
        " ".join(
            [names[entry.data["host"]], ids[entry.unique_id]]
            + (["login"] if "password" in entry.data else [])
        )
        for entry in hass.config_entries.async_entries(DOMAIN)
    )


def _cards(hass: HomeAssistant) -> int:
    """Count the flows left open that were started by an announcement."""
    return sum(
        flow["context"]["source"] in (SOURCE_DHCP, SOURCE_ZEROCONF)
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    )


@dataclass(frozen=True)
class Row:
    """One situation and what should come of it."""

    step: str
    device: str  # open, login, gone, other
    entry: str  # none, same, moved, old
    card: bool  # is a discovered card for the device already waiting?
    seen: str  # the forms and the end, in order
    stored: str  # the entries afterwards
    cards: int = 0  # discovered cards left open
    log: str | None = None  # a message the situation is expected to log


NEW = "discovery_confirm > added"
NEW_LOGIN = "discovery_confirm > auth > added"
KNOWN = "already_configured"
# What the old entry logs when it starts beside the new one.
SECOND = "is the same IoTaWatt as"
REJECTED = "could not authenticate"

ROWS = [
    # -- Add integration ---------------------------------------------------
    Row("user", "open", "none", False, "added", "here id"),
    Row("user", "login", "none", False, "auth > added", "here id login"),
    Row("user", "gone", "none", False, "user(cannot_connect)", ""),
    Row("user", "open", "same", False, KNOWN, "here id"),
    Row("user", "login", "same", False, f"auth > {KNOWN}", "here id"),
    Row("user", "gone", "same", False, "user(cannot_connect)", "here id"),
    Row("user", "other", "same", False, "added", "here id, here other-id"),
    Row("user", "open", "moved", False, KNOWN, "before id"),
    Row("user", "login", "moved", False, f"auth > {KNOWN}", "before id"),
    Row("user", "gone", "moved", False, "user(cannot_connect)", "before id"),
    Row("user", "other", "moved", False, "added", "before id, here other-id"),
    # An old entry cannot be recognised here; the next start stops the second
    # one with a repair notice ("The same IoTaWatt can't be added twice").
    Row("user", "open", "old", False, "added", "here no-id, here id", log=SECOND),
    Row(
        "user",
        "login",
        "old",
        False,
        "auth > added",
        "here no-id, here id login",
        log=REJECTED,
    ),
    Row("user", "gone", "old", False, "user(cannot_connect)", "here no-id"),
    Row(
        "user", "other", "old", False, "added", "here no-id, here other-id", log=SECOND
    ),
    # A waiting card never stops someone adding the device, and is closed.
    Row("user", "open", "none", True, "added", "here id"),
    Row("user", "login", "none", True, "auth > added", "here id login"),
    Row("user", "gone", "none", True, "user(cannot_connect)", "", 1),
    Row("user", "login", "moved", True, f"auth > {KNOWN}", "before id", 1),
    # -- DHCP (carries the MAC address) ------------------------------------
    Row("dhcp", "open", "none", False, NEW, "here id"),
    Row("dhcp", "login", "none", False, NEW_LOGIN, "here id login"),
    Row("dhcp", "gone", "none", False, "cannot_connect", ""),
    Row("dhcp", "open", "same", False, KNOWN, "here id"),
    Row("dhcp", "login", "same", False, KNOWN, "here id"),
    Row("dhcp", "gone", "same", False, KNOWN, "here id"),
    Row("dhcp", "other", "same", False, NEW, "here id, here other-id"),
    Row("dhcp", "open", "moved", False, KNOWN, "here id"),
    Row("dhcp", "login", "moved", False, KNOWN, "here id"),
    Row("dhcp", "gone", "moved", False, KNOWN, "here id"),
    Row("dhcp", "other", "moved", False, NEW, "before id, here other-id"),
    Row("dhcp", "login", "old", False, KNOWN, "here no-id"),
    Row("dhcp", "gone", "old", False, "cannot_connect", "here no-id"),
    Row("dhcp", "other", "old", False, NEW, "here no-id, here other-id", log=SECOND),
    # The waiting card is from mDNS.
    Row("dhcp", "open", "none", True, "already_in_progress", "", 1),
    # With a login the mDNS card has no MAC address: two cards (documented).
    Row("dhcp", "login", "none", True, NEW_LOGIN, "here id login"),
    Row("dhcp", "gone", "none", True, "already_in_progress", "", 1),
    Row("dhcp", "login", "moved", True, KNOWN, "here id"),
    # -- mDNS (no MAC address; it is read from the device) -----------------
    Row("mdns", "open", "none", False, NEW, "here id"),
    Row("mdns", "login", "none", False, NEW_LOGIN, "here id login"),
    Row("mdns", "gone", "none", False, "cannot_connect", ""),
    Row("mdns", "open", "same", False, KNOWN, "here id"),
    Row("mdns", "login", "same", False, KNOWN, "here id"),
    Row("mdns", "gone", "same", False, "cannot_connect", "here id"),
    Row("mdns", "other", "same", False, NEW, "here id, here other-id"),
    Row("mdns", "open", "moved", False, KNOWN, "here id"),
    # With a login the device cannot be recognised until the login is given.
    Row(
        "mdns",
        "login",
        "moved",
        False,
        f"discovery_confirm > auth > {KNOWN}",
        "here id",
    ),
    Row("mdns", "gone", "moved", False, "cannot_connect", "before id"),
    Row("mdns", "other", "moved", False, NEW, "before id, here other-id"),
    Row("mdns", "login", "old", False, KNOWN, "here no-id"),
    Row("mdns", "gone", "old", False, "cannot_connect", "here no-id"),
    Row("mdns", "other", "old", False, NEW, "here no-id, here other-id", log=SECOND),
    # The waiting card is from DHCP (from mDNS for a moved device with a login).
    Row("mdns", "open", "none", True, "already_in_progress", "", 1),
    Row("mdns", "login", "none", True, "already_in_progress", "", 1),
    Row("mdns", "gone", "none", True, "cannot_connect", "", 1),
    Row("mdns", "login", "moved", True, "already_in_progress", "before id", 1),
    # -- Reconfigure -------------------------------------------------------
    *(
        row
        for entry, stored in (("same", "here"), ("moved", "before"), ("old", "here"))
        for unchanged in [f"{stored} {'no-id' if entry == 'old' else 'id'}"]
        for row in (
            Row(
                "reconfigure", "open", entry, False, "reconfigure_successful", "here id"
            ),
            Row(
                "reconfigure",
                "login",
                entry,
                False,
                "reconfigure(invalid_auth) > reconfigure_successful",
                "here id login",
            ),
            Row(
                "reconfigure",
                "gone",
                entry,
                False,
                "reconfigure(cannot_connect)",
                unchanged,
            ),
            Row("reconfigure", "other", entry, False, "wrong_device", unchanged),
        )
    ),
    # -- Password request --------------------------------------------------
    *(
        row
        for entry, unchanged in (("same", "here id"), ("old", "here no-id"))
        for row in (
            # A successful login reloads the entry, so an old one gets its ID.
            Row(
                "reauth",
                "open",
                entry,
                False,
                "reauth_confirm > reauth_successful",
                "here id login",
            ),
            Row(
                "reauth",
                "login",
                entry,
                False,
                "reauth_confirm > reauth_successful",
                "here id login",
            ),
            Row(
                "reauth",
                "gone",
                entry,
                False,
                "reauth_confirm > reauth_confirm(cannot_connect)",
                unchanged,
            ),
        )
    ),
    Row("reauth", "other", "same", False, "reauth_confirm > wrong_device", "here id"),
    # -- a waiting card beside a moved entry, and old entries -----------------
    Row("user", "open", "moved", True, "already_configured", "before id", 1),
    Row("user", "gone", "moved", True, "user(cannot_connect)", "before id", 1),
    Row("user", "other", "moved", True, "added", "before id, here other-id", 0),
    Row("dhcp", "open", "moved", True, KNOWN, "here id", 0),
    Row("dhcp", "gone", "moved", True, KNOWN, "here id", 0),
    Row("dhcp", "other", "moved", True, NEW, "before id, here other-id", 0),
    Row("mdns", "open", "moved", True, KNOWN, "here id", 0),
    Row("mdns", "gone", "moved", True, "cannot_connect", "before id", 1),
    Row("mdns", "other", "moved", True, NEW, "before id, here other-id", 0),
    Row(
        "reconfigure",
        "open",
        "moved",
        True,
        "reconfigure_successful",
        "here id",
        0,
    ),
    Row(
        "reconfigure",
        "login",
        "moved",
        True,
        "reconfigure(invalid_auth) > reconfigure_successful",
        "here id login",
        0,
    ),
    Row(
        "reconfigure",
        "gone",
        "moved",
        True,
        "reconfigure(cannot_connect)",
        "before id",
        1,
    ),
    Row("reconfigure", "other", "moved", True, "wrong_device", "before id", 1),
    Row(
        "dhcp",
        "open",
        "old",
        False,
        KNOWN,
        "here no-id",
        0,
        log=SECOND,
    ),
    Row(
        "mdns",
        "open",
        "old",
        False,
        KNOWN,
        "here no-id",
        0,
        log=SECOND,
    ),
    Row(
        "reauth",
        "other",
        "old",
        False,
        "reauth_confirm > wrong_device",
        "here no-id",
        0,
    ),
]


def _marks(row: Row) -> list[pytest.MarkDecorator]:
    return [pytest.mark.expect_log(row.log)] if row.log else []


@pytest.mark.parametrize(
    "row",
    [
        pytest.param(
            r,
            id=f"{r.step}-{r.device}-{r.entry}{'-card' if r.card else ''}",
            marks=_marks(r),
        )
        for r in ROWS
    ],
)
async def test_setup_situation(hass: HomeAssistant, network, row: Row) -> None:
    """The step ends as the table says, with those entries and cards."""
    if row.card:
        # The card appears while the device is there and answering. A moved or
        # new device with a login is announced over mDNS, unless mDNS is the
        # step under test.
        with_login = row.device == "login" or row.entry == "moved"
        _plug_in(network, "login" if with_login else "open")
        entry = _add_entry(hass, row.entry)
        kind = "dhcp" if row.step == "mdns" and row.entry == "none" else "mdns"
        card = await _discover(hass, kind)
        assert card["type"] is FlowResultType.FORM
    else:
        entry = _add_entry(hass, row.entry)
    _plug_in(network, row.device)

    seen = await _run(hass, row.step, row.device, entry)

    assert (seen, _stored(hass), _cards(hass)) == (row.seen, row.stored, row.cards)


async def test_a_card_never_replaces_an_entry(hass: HomeAssistant, network) -> None:
    """An old entry stays, even when a card was offered before it loaded."""
    _plug_in(network, "gone")
    entry = _add_entry(hass, "old")
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    _plug_in(network, "open")
    card = await _discover(hass, "dhcp")

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    if card["type"] is FlowResultType.FORM and _cards(hass):
        await hass.config_entries.flow.async_configure(card["flow_id"], {})
        await hass.async_block_till_done()

    assert hass.config_entries.async_get_entry(entry.entry_id) is not None


@pytest.mark.parametrize(
    "login",
    [False, pytest.param(True, marks=pytest.mark.expect_log(REJECTED))],
)
async def test_a_waiting_card_cannot_take_over_an_entry(
    hass: HomeAssistant, network, login: bool
) -> None:
    """A card is no use once an entry at another address turns out to be it."""
    _plug_in(network, "gone")
    entry = _add_entry(hass, "old")
    hass.config_entries.async_update_entry(entry, data={"host": BEFORE})
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    _plug_in(network, "login" if login else "open")
    card = await _discover(hass, "mdns")
    assert card["type"] is FlowResultType.FORM

    # The device is back at the old address, so the entry loads and takes its ID.
    network.devices[0].users = {}
    network.at[BEFORE] = network.devices[0]
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.unique_id == MAC

    flows = hass.config_entries.flow
    _plug_in(network, "login" if login else "open")
    result = await flows.async_configure(card["flow_id"], {})
    if login:
        result = await flows.async_configure(result["flow_id"], LOGIN)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert hass.config_entries.async_entries(DOMAIN) == [entry]
