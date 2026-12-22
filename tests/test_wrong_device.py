"""A different IoTaWatt at the stored address is refused (issue #191).

The real library runs against ``tests/fake_iotawatt``, whose MAC address is
AA:BB:CC:DD:EE:FF.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

DEVICE_MAC = "AABBCCDDEEFF"
OTHER_MAC = "112233445566"


@pytest.fixture(autouse=True)
def no_waiting():
    """Skip the pauses between requests."""
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        yield


async def _setup(
    hass: HomeAssistant, host: str, unique_id: str | None, **data: str
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=unique_id, data={"host": host, **data}, title="t"
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _entities(hass: HomeAssistant, entry: MockConfigEntry) -> list[er.RegistryEntry]:
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


@pytest.mark.expect_log
async def test_setup_refuses_another_device(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """Nothing is created or renamed for a different device; setup retries."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=OTHER_MAC,
        data={"host": fake_iotawatt.host},
        title="t",
    )
    entry.add_to_hass(hass)
    # An output ID in another fork's format, which setup would rewrite.
    old = er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, f"{DEVICE_MAC}-output-total", config_entry=entry
    )

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "wrong_device"
    assert [(e.entity_id, e.unique_id) for e in _entities(hass, entry)] == [
        (old.entity_id, f"{DEVICE_MAC}-output-total")
    ]
    # Only the request that reads the MAC address.
    assert fake_iotawatt.paths == ["/status?wifi=yes"]


@pytest.mark.expect_log
async def test_setup_recovers_when_the_address_is_corrected(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """A retry against the right address loads the entry."""
    entry = await _setup(hass, fake_iotawatt.host, OTHER_MAC)
    assert entry.state is ConfigEntryState.SETUP_RETRY

    # As if the address now led to the entry's own device.
    fake_iotawatt.mac = "11:22:33:44:55:66"
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.parametrize("unique_id", [None, "aabbccddeeff"])
async def test_setup_loads_without_or_with_lower_case_unique_id(
    hass: HomeAssistant, fake_iotawatt, unique_id: str | None
) -> None:
    """Old entries have no unique ID; case does not matter."""
    entry = await _setup(hass, fake_iotawatt.host, unique_id)

    assert entry.state is ConfigEntryState.LOADED


async def test_setup_loads_a_device_that_reports_no_mac(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """Without a MAC address there is nothing to compare."""
    fake_iotawatt.mac = ""

    entry = await _setup(hass, fake_iotawatt.host, OTHER_MAC)

    assert entry.state is ConfigEntryState.LOADED


@pytest.mark.expect_log
@pytest.mark.parametrize(
    ("unique_id", "reason"),
    [
        (OTHER_MAC, "wrong_device"),
        ("aabbccddeeff", "reauth_successful"),
        (None, "reauth_successful"),
    ],
)
async def test_reauth_only_accepts_the_entry_s_own_device(
    hass: HomeAssistant, fake_iotawatt, unique_id: str | None, reason: str
) -> None:
    """A right password for another device is not saved."""
    fake_iotawatt.users = {"user": "secret"}
    entry = await _setup(
        hass, fake_iotawatt.host, unique_id, username="user", password="wrong"
    )
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"username": "user", "password": "secret"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason
    saved = "wrong" if reason == "wrong_device" else "secret"
    assert entry.data["password"] == saved
