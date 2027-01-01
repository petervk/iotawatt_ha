"""Tests for asking for a new password when the IoTaWatt rejects the old one."""

from typing import Any
from unittest.mock import patch

import httpx2
from iotawattpy.sensor import Sensor
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from .log_check import EXPECT_UNREACHABLE

MAC = "AABBCCDDEEFF"
HOST = "iotawatt.local"


def _unauthorized() -> httpx2.HTTPStatusError:
    request = httpx2.Request("GET", f"http://{HOST}/query")
    return httpx2.HTTPStatusError(
        "401", request=request, response=httpx2.Response(401, request=request)
    )


class _Device:
    """Stands in for the IoTaWatt; ``password`` is the one it accepts."""

    def __init__(self) -> None:
        self.password = "old"
        self.reject_next_updates = 0
        self.connects = 0
        self.sensors = {
            "input_3": Sensor(
                "3", "heat_pump", None, "Input", "Watts", 100.0, None, MAC
            ),
        }

    def api(self) -> type:
        device = self

        class FakeApi:
            def __init__(self, name, host, client, username, password, **kw: Any):
                self.password = password

            async def connect(self) -> bool:
                device.connects += 1
                return self.password == device.password

            async def update(self, lastUpdate=None) -> None:
                if self.password != device.password:
                    raise _unauthorized()
                if device.reject_next_updates:
                    device.reject_next_updates -= 1
                    raise _unauthorized()

            def getSensors(self) -> dict[str, Any]:
                return {"sensors": device.sensors}

        return FakeApi


@pytest.fixture(autouse=True)
def no_retry_delay():
    """Do not wait between the two tries in tests."""
    with patch("custom_components.iotawatt.coordinator.RETRY_DELAY", 0):
        yield


@pytest.fixture
def device():
    """Patch the library in the coordinator and the config flow."""
    device = _Device()
    api = device.api()
    with (
        patch("custom_components.iotawatt.coordinator.Iotawatt", api),
        patch("custom_components.iotawatt.config_flow.Iotawatt", api),
    ):
        yield device


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=HOST,
        data={"host": HOST, "username": "admin", "password": "old"},
    )
    entry.add_to_hass(hass)
    return entry


def _reauth_flows(hass: HomeAssistant) -> list[dict[str, Any]]:
    return [
        flow
        for flow in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if flow["context"]["source"] == SOURCE_REAUTH
    ]


async def _poll(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


@pytest.mark.expect_log(r"Authentication failed while fetching iotawatt\.local data")
async def test_password_changed_while_running_asks_for_it(
    hass: HomeAssistant, device: _Device
) -> None:
    """A rejected password during polling starts the re-authentication flow."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert not _reauth_flows(hass)

    device.password = "new"
    await _poll(hass, entry)

    assert not entry.runtime_data.last_update_success
    assert len(_reauth_flows(hass)) == 1


@EXPECT_UNREACHABLE
async def test_rejected_readings_with_a_working_login_do_not_ask(
    hass: HomeAssistant, device: _Device
) -> None:
    """As in core: no prompt while the stored login itself is still accepted."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    device.reject_next_updates = 2
    await _poll(hass, entry)
    assert not entry.runtime_data.last_update_success
    assert not _reauth_flows(hass)

    await _poll(hass, entry)
    assert entry.runtime_data.last_update_success


async def test_one_stray_rejection_does_not_ask(
    hass: HomeAssistant, device: _Device
) -> None:
    """If the second try works, polling carries on without another login."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    device.reject_next_updates = 1
    connects_before = device.connects
    await _poll(hass, entry)

    assert device.connects == connects_before
    assert entry.runtime_data.last_update_success
    assert not _reauth_flows(hass)


@pytest.mark.expect_log("for iotawatt integration could not authenticate")
async def test_password_changed_before_startup_asks_for_it(
    hass: HomeAssistant, device: _Device
) -> None:
    """A rejected password at startup also starts the flow."""
    device.password = "new"
    entry = _entry(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(_reauth_flows(hass)) == 1


@pytest.mark.expect_log("for iotawatt integration could not authenticate")
async def test_rejected_password_at_startup_is_explained(
    hass: HomeAssistant, device: _Device
) -> None:
    """The integration page shows a translated reason for the failed setup."""
    device.password = "new"
    entry = _entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.error_reason_translation_key == "auth_failed"
    assert entry.reason == "The IoTaWatt rejected the username or password"


@pytest.mark.expect_log(r"Authentication failed while fetching iotawatt\.local data")
async def test_rejected_password_while_running_is_translated(
    hass: HomeAssistant, device: _Device
) -> None:
    """A poll that gives up on the password uses the translated error."""
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    device.password = "new"
    await _poll(hass, entry)

    error = entry.runtime_data.last_exception
    assert error.translation_key == "auth_failed"
    assert str(error) == "The IoTaWatt rejected the username or password"


@pytest.mark.expect_log("for iotawatt integration could not authenticate")
async def test_reauth_flow_saves_the_new_password(
    hass: HomeAssistant, device: _Device
) -> None:
    """A wrong password is refused; the right one is saved and reloads."""
    device.password = "new"
    entry = _entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flow = _reauth_flows(hass)[0]

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"username": "admin", "password": "wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"username": "admin", "password": "new"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == {"host": HOST, "username": "admin", "password": "new"}
    assert entry.state is ConfigEntryState.LOADED
