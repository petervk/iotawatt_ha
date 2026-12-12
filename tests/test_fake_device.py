"""End-to-end tests: the real integration and library against a fake IoTaWatt.

Unlike the other tests, nothing here replaces the library: its HTTP requests
and parsing run against ``tests/fake_iotawatt`` (issue #107).
"""

from __future__ import annotations

from unittest.mock import patch

import httpx2
from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import coordinator, gentle
from custom_components.iotawatt.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .fake_iotawatt import Fault


async def _setup(hass: HomeAssistant, host: str, **data: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: host, **data}, title="t")
    entry.add_to_hass(hass)
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def _states(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    registry = er.async_get(hass)
    return {
        e.original_name or e.entity_id: hass.states.get(e.entity_id).state
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if hass.states.get(e.entity_id) is not None
    }


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Poll the device now, the way the 30-second timer does."""
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()


async def test_setup_reads_the_fake_device(hass: HomeAssistant, fake_iotawatt) -> None:
    """The integration sets up against the fake and shows its readings."""
    entry = await _setup(hass, fake_iotawatt.host)

    assert entry.state is ConfigEntryState.LOADED
    states = _states(hass, entry)
    assert states["heat_pump"] == "850.0"
    assert states["solar"] == "-400.0"
    assert states["total"] == "450.0"
    assert states["heat_pump.wh"] == "7.0"
    assert fake_iotawatt.paths[2:4] == [
        "/status?inputs=yes&outputs=yes",
        "/query?show=series",
    ]
    assert (
        "/query?select=[Voltage.volts,heat_pump.watts,solar.watts,total.watts]"
        "&begin=s-30s&end=s&group=30s"
    ) in fake_iotawatt.paths


async def test_a_new_reading_arrives_on_the_next_poll(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """A changed value on the device shows up after the next update."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.series[1].value = 1200.0
    await _refresh(hass, entry)

    assert _states(hass, entry)["heat_pump"] == "1200.0"


async def test_passwords_use_digest_authentication(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """With a user password set, the right login works."""
    fake_iotawatt.users = {"user": "secret"}

    entry = await _setup(hass, fake_iotawatt.host, username="user", password="secret")

    assert entry.state is ConfigEntryState.LOADED
    assert _states(hass, entry)["heat_pump"] == "850.0"


async def test_a_wrong_password_asks_for_a_new_one(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """A rejected login starts the password prompt (reauth)."""
    fake_iotawatt.users = {"user": "secret"}

    entry = await _setup(hass, fake_iotawatt.host, username="user", password="wrong")

    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_the_restart_button_needs_the_admin_login(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """The restart button sends /command?restart, and only an admin may."""
    fake_iotawatt.users = {"user": "usersecret"}
    fake_iotawatt.admins = {"admin": "adminsecret"}
    entry = await _setup(
        hass, fake_iotawatt.host, username="admin", password="adminsecret"
    )
    registry = er.async_get(hass)
    (button,) = [
        e
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.domain == "button"
    ]
    registry.async_update_entity(button.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        "button", "press", {"entity_id": button.entity_id}, blocking=True
    )

    assert fake_iotawatt.restarts == 1


async def test_one_short_row_is_retried(hass: HomeAssistant, fake_iotawatt) -> None:
    """A query row with a value missing is refused, and the retry succeeds."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.inject(Fault.SHORT_ROW, "query")
    fake_iotawatt.series[1].value = 900.0
    await _refresh(hass, entry)

    assert entry.runtime_data.last_update_success
    assert _states(hass, entry)["heat_pump"] == "900.0"


async def test_short_rows_make_sensors_unavailable_until_they_stop(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """Wrong-length rows are never misread; sensors recover with good answers."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.inject(Fault.SHORT_ROW, "query", times=10)
    fake_iotawatt.series[1].value = 900.0
    await _refresh(hass, entry)

    assert not entry.runtime_data.last_update_success
    assert _states(hass, entry)["heat_pump"] == "unavailable"

    fake_iotawatt.clear_faults()
    await _refresh(hass, entry)

    assert _states(hass, entry)["heat_pump"] == "900.0"


async def test_a_long_row_is_refused(hass: HomeAssistant, fake_iotawatt) -> None:
    """A row with an extra value is refused too."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.inject(Fault.LONG_ROW, "query", times=10)
    await _refresh(hass, entry)

    assert not entry.runtime_data.last_update_success


async def test_the_negative_glitch_is_not_shown(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """The -1e17 garbage the device sometimes sends never becomes a reading."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.inject(Fault.GLITCH, "query", times=10)
    await _refresh(hass, entry)

    states = _states(hass, entry)
    assert states["heat_pump"] == "unknown"
    assert states["solar"] == "unknown"


async def test_a_dropped_connection_is_retried(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """The Wi-Fi dropping in the middle of an answer costs one retry."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.inject(Fault.DROP, "query")
    await _refresh(hass, entry)

    assert entry.runtime_data.last_update_success
    assert _states(hass, entry)["heat_pump"] == "850.0"


async def test_a_cut_off_status_answer_is_retried(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """Half a JSON answer is an error, and the retry succeeds."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.inject(Fault.TRUNCATED, "io")
    await _refresh(hass, entry)

    assert entry.runtime_data.last_update_success


async def test_a_server_error_fails_the_update_and_recovers(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """HTTP 500 makes sensors unavailable; the next good answer restores them."""
    entry = await _setup(hass, fake_iotawatt.host)

    fake_iotawatt.inject(Fault.SERVER_ERROR, "any", times=10)
    await _refresh(hass, entry)
    assert _states(hass, entry)["heat_pump"] == "unavailable"

    fake_iotawatt.clear_faults()
    await _refresh(hass, entry)
    assert _states(hass, entry)["heat_pump"] == "850.0"


async def test_a_device_that_does_not_answer_times_out(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """A device that goes quiet fails the update instead of hanging it."""
    entry = await _setup(hass, fake_iotawatt.host)
    entry.runtime_data.api._connection._websession.timeout = httpx2.Timeout(0.2)

    fake_iotawatt.inject(Fault.TIMEOUT, "query", times=10)
    await _refresh(hass, entry)

    assert not entry.runtime_data.last_update_success


async def test_an_incomplete_answer_keeps_the_entities(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """One answer with the lists cut short does not delete any entity."""
    entry = await _setup(hass, fake_iotawatt.host)
    registry = er.async_get(hass)
    before = {
        e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }

    fake_iotawatt.inject(Fault.INCOMPLETE, "io")
    fake_iotawatt.inject(Fault.INCOMPLETE, "series")
    entry.runtime_data.api.expire_lists()
    await _refresh(hass, entry)
    fake_iotawatt.clear_faults()
    await _refresh(hass, entry)

    after = {
        e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert before <= after
    assert _states(hass, entry)["solar"] == "-400.0"


async def test_a_series_that_vanished_is_rejected_by_the_device(
    hass: HomeAssistant, fake_iotawatt
) -> None:
    """A removed series makes the device answer 400; fresh lists fix it."""
    entry = await _setup(hass, fake_iotawatt.host)

    del fake_iotawatt.series[2]  # "solar" is removed on the device
    await _refresh(hass, entry)

    assert entry.runtime_data.last_update_success
    assert fake_iotawatt.count("series") == 2  # the list was read again
    assert _states(hass, entry)["heat_pump"] == "850.0"
