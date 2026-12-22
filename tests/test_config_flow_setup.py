"""Setup-flow tests against the fake IoTaWatt (issue #125).

The real library talks HTTP to ``tests/fake_iotawatt``; only the unknown-error
case replaces the library, because the fake has no way to crash it.
"""

from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_USER, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .fake_iotawatt import Fault

MAC = "AA:BB:CC:DD:EE:FF"  # the fake device's made-up address


async def _start(hass: HomeAssistant, host: str):
    """Open the setup flow and submit the host."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"host": host}
        )
        await hass.async_block_till_done()
    return result


async def _login(hass: HomeAssistant, flow_id: str, password: str):
    """Submit the password step."""
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        result = await hass.config_entries.flow.async_configure(
            flow_id, {"username": "admin", "password": password}
        )
        await hass.async_block_till_done()
    return result


async def test_successful_setup(hass: HomeAssistant, fake_iotawatt) -> None:
    """A reachable device without a password creates a working entry."""
    result = await _start(hass, fake_iotawatt.host)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == fake_iotawatt.host
    assert result["data"] == {"host": fake_iotawatt.host}
    entry = result["result"]
    assert entry.unique_id == MAC.replace(":", "")
    assert entry.state is ConfigEntryState.LOADED


async def test_unreachable_device_shows_cannot_connect(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """If the device does not answer, the form returns with cannot_connect."""
    fake_iotawatt.inject(Fault.DROP, times=5)

    result = await _start(hass, fake_iotawatt.host)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "cannot_connect"}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_wrong_password_then_recovery(hass: HomeAssistant, fake_iotawatt) -> None:
    """A password-protected device asks for it; a wrong one retries, a right one works."""
    fake_iotawatt.users = {"admin": "right"}

    result = await _start(hass, fake_iotawatt.host)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "auth"

    result = await _login(hass, result["flow_id"], "wrong")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "auth"
    assert result["errors"] == {"base": "invalid_auth"}
    assert hass.config_entries.async_entries(DOMAIN) == []

    result = await _login(hass, result["flow_id"], "right")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        "host": fake_iotawatt.host,
        "username": "admin",
        "password": "right",
    }
    assert result["result"].state is ConfigEntryState.LOADED


async def test_already_configured_device_aborts(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """A device that already has an entry cannot be added again."""
    MockConfigEntry(
        domain=DOMAIN, unique_id=MAC.replace(":", ""), data={"host": "old.local"}
    ).add_to_hass(hass)

    result = await _start(hass, fake_iotawatt.host)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


@pytest.mark.expect_log("^Unexpected exception$")
async def test_unexpected_error_shows_unknown(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """An unexpected library failure shows the unknown error and creates nothing."""
    with patch(
        "custom_components.iotawatt.config_flow.Iotawatt.connect",
        side_effect=RuntimeError("boom"),
    ):
        result = await _start(hass, fake_iotawatt.host)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "unknown"}
    assert hass.config_entries.async_entries(DOMAIN) == []
