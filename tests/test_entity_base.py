"""The shared entity base class (issue #126) changes nothing users can see.

``snapshots/registry_recorded_device.json`` was written from the code *before*
``entity.py`` existed: every entity and device registry entry the integration
creates for the recorded 14-circuit device (``tests/fake_iotawatt/recordings``).
If a refactor changes a unique ID, entity ID, name, category, default or any
device detail, ``test_registry_is_unchanged`` fails. Do not regenerate the file
to make a refactor pass; it only changes when entities are meant to change
(then run this file with ``REWRITE_SNAPSHOT=1``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import patch

from pytest_homeassistant.common import MockConfigEntry

from custom_components.iotawatt import (
    button,
    coordinator,
    diagnostic_entities,
    gentle,
    sensor,
)
from custom_components.iotawatt.const import DOMAIN
from custom_components.iotawatt.entity import IotawattEntity
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

SNAPSHOT = Path(__file__).parent / "snapshots" / "registry_recorded_device.json"


async def _setup(hass: HomeAssistant, host: str) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_HOST: host}, title="t")
    entry.add_to_hass(hass)
    with (
        patch.object(gentle, "REQUEST_GAP", 0.0),
        patch.object(coordinator, "RETRY_DELAY", 0),
    ):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # The status entities appear after the first status answer, which can
        # arrive after setup returns: wait for it so the snapshot is complete.
        await entry.runtime_data.device_status.async_refresh()
        await hass.async_block_till_done()
    return entry


def _snapshot(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    rows = sorted(
        (
            {
                "domain": e.domain,
                "unique_id": e.unique_id,
                "entity_id": e.entity_id,
                "original_name": e.original_name,
                "translation_key": e.translation_key,
                "has_entity_name": e.has_entity_name,
                "entity_category": e.entity_category.value
                if e.entity_category
                else None,
                "disabled_by": e.disabled_by.value if e.disabled_by else None,
                "device_class": e.original_device_class,
                "unit": e.unit_of_measurement,
                "has_device": e.device_id is not None,
            }
            for e in er.async_entries_for_config_entry(entities, entry.entry_id)
        ),
        key=lambda r: (r["domain"], r["unique_id"]),
    )
    device_rows = [
        {
            "connections": sorted(list(c) for c in d.connections),
            "identifiers": sorted(list(i) for i in d.identifiers),
            "manufacturer": d.manufacturer,
            "model": d.model,
            "name": d.name,
            "sw_version": d.sw_version,
            # The fake device's port changes on every run.
            "configuration_url": d.configuration_url.replace(
                entry.data[CONF_HOST], "HOST"
            )
            if d.configuration_url
            else None,
        }
        for d in dr.async_entries_for_config_entry(devices, entry.entry_id)
    ]
    return {"entities": rows, "devices": device_rows}


async def test_registry_is_unchanged(
    hass: HomeAssistant, fake_recorded_iotawatt
) -> None:
    """Unique IDs, entity IDs, names and devices match the pre-refactor snapshot."""
    entry = await _setup(hass, fake_recorded_iotawatt.host)
    actual = _snapshot(hass, entry)
    if os.environ.get("REWRITE_SNAPSHOT"):
        SNAPSHOT.write_text(json.dumps(actual, indent=1) + "\n", encoding="utf-8")
    expected = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert len(expected["entities"]) > 30
    assert actual["devices"] == expected["devices"], json.dumps(actual["devices"])
    assert actual == expected


def test_every_entity_uses_the_shared_base() -> None:
    """All entity classes share ``IotawattEntity`` (quality scale: common-modules)."""
    for cls in (
        sensor.IotaWattSensor,
        button.RestartButton,
        diagnostic_entities.ConnectivityBinarySensor,
        diagnostic_entities.StatusSensor,
        diagnostic_entities.StatusBinarySensor,
    ):
        assert issubclass(cls, IotawattEntity), cls.__name__
