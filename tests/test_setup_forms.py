"""Tests for small things on the setup and Reconfigure forms (#203, #205, #206)."""

import json
from pathlib import Path
from string import Formatter

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_DHCP, SOURCE_USER, SOURCE_ZEROCONF
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .test_discovery import DEVICES, HOST, MAC, dhcp, network, zeroconf  # noqa: F401

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components/iotawatt/translations/en.json"
)

# What people paste or type, with the device's host and port in place of {}.
PASTED = ["http://{}", "http://{}/", "{}/", " {} ", "HTTP://{}/", " http://{}/ \t"]
REFUSED = [
    ("https://{}", "https_not_supported"),
    ("HTTPS://{}/", "https_not_supported"),
    ("http://{}/status", "invalid_host"),
    ("{}/index.htm", "invalid_host"),
    ("ftp://{}", "invalid_host"),
    ("{}?x=1", "invalid_host"),
    ("admin@{}", "invalid_host"),
    ("   ", "invalid_host"),
]


async def _submit_setup(hass: HomeAssistant, host: str):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": host}
    )
    await hass.async_block_till_done()
    return result


async def _submit_reconfigure(hass: HomeAssistant, entry: MockConfigEntry, host: str):
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": host}
    )
    await hass.async_block_till_done()
    return result


def _entry(hass: HomeAssistant, host: str, title: str | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, title=title or host, data={"host": host}, unique_id=None
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize("typed", PASTED)
async def test_setup_accepts_a_pasted_address(hass: HomeAssistant, typed: str) -> None:
    """A copied web address is stored as the bare host, with its port."""
    DEVICES[f"{HOST}:8080"] = (MAC, None)

    result = await _submit_setup(hass, typed.format(f"{HOST}:8080"))

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"host": f"{HOST}:8080"}
    assert result["title"] == f"{HOST}:8080"


@pytest.mark.parametrize("typed", PASTED)
async def test_reconfigure_accepts_a_pasted_address(
    hass: HomeAssistant, typed: str
) -> None:
    """Reconfigure stores the bare host too."""
    DEVICES[HOST] = (MAC, None)
    entry = _entry(hass, "192.0.2.99")

    result = await _submit_reconfigure(hass, entry, typed.format(HOST))

    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {"host": HOST}


@pytest.mark.parametrize(("typed", "error"), REFUSED)
async def test_setup_says_what_is_wrong_with_an_address(
    hass: HomeAssistant, typed: str, error: str
) -> None:
    """https or a path is named as the problem, not "failed to connect"."""
    result = await _submit_setup(hass, typed.format(HOST))

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"host": error}
    assert error in json.loads(TRANSLATIONS.read_text())["config"]["error"]


@pytest.mark.parametrize(("typed", "error"), REFUSED)
async def test_reconfigure_says_what_is_wrong_with_an_address(
    hass: HomeAssistant, typed: str, error: str
) -> None:
    """The same message on Reconfigure, and nothing is changed."""
    entry = _entry(hass, "192.0.2.99")

    result = await _submit_reconfigure(hass, entry, typed.format(HOST))

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"host": error}
    assert entry.data == {"host": "192.0.2.99"}


@pytest.mark.parametrize(
    ("title", "expected"),
    [("My meter", "My meter"), ("192.0.2.10", "192.0.2.20")],
)
async def test_reconfigure_keeps_a_chosen_name(
    hass: HomeAssistant, title: str, expected: str
) -> None:
    """Only a title that is still the old host follows the new one."""
    DEVICES["192.0.2.20"] = (MAC, None)
    entry = _entry(hass, HOST, title)

    await _submit_reconfigure(hass, entry, "192.0.2.20")

    assert entry.data == {"host": "192.0.2.20"}
    assert entry.title == expected


def _card_title(hass: HomeAssistant, flow_id: str) -> str:
    """Fill in flow_title as Home Assistant's front end does."""
    template = json.loads(TRANSLATIONS.read_text())["config"].get("flow_title")
    assert template, "no flow_title, so every card just says IoTaWatt"
    flow = hass.config_entries.flow.async_get(flow_id)
    placeholders = flow["context"]["title_placeholders"]
    wanted = {name for _, name, _, _ in Formatter().parse(template) if name}
    assert wanted <= set(placeholders)
    return template.format(**placeholders)


@pytest.mark.parametrize(
    ("source", "info"), [(SOURCE_DHCP, dhcp), (SOURCE_ZEROCONF, zeroconf)]
)
@pytest.mark.parametrize("password", [None, "secret"])
async def test_discovery_card_names_the_device(
    hass: HomeAssistant, source, info, password: str | None
) -> None:
    """Two found devices can be told apart."""
    DEVICES[HOST] = (MAC, password)

    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": source}, data=info()
    )

    assert _card_title(hass, result["flow_id"]) == f"IoTaWatt ({HOST})"


async def test_password_request_card_uses_the_entry_name(
    hass: HomeAssistant,
) -> None:
    """Home Assistant titles this card too, and supplies only the entry's name."""
    entry = _entry(hass, HOST, "My meter")

    entry.async_start_reauth(hass)
    await hass.async_block_till_done()

    (flow,) = hass.config_entries.flow.async_progress()
    assert _card_title(hass, flow["flow_id"]) == "My meter"
