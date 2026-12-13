"""Entity names: ours are translated, the device's own names are not (#76).

Quality-scale rule ``entity-translations``: every entity name the integration
fixes itself (diagnostics, restart button, status sensors) comes from
``translations/en.json`` through a ``translation_key``. Only the power, energy
and other channel sensors take the name the user gave the channel on the
IoTaWatt, so those cannot be translated and the rule is exempt for them.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .test_entity_base import _setup

COMPONENT = Path(__file__).parent.parent / "custom_components" / "iotawatt"
EN = json.loads((COMPONENT / "translations" / "en.json").read_text(encoding="utf-8"))
# Sensor kinds whose icon comes from a translation key but whose name is the
# device's own (see sensor.py).
UNIT_KEYS = {"frequency", "reactive_energy"}


async def test_every_name_we_fix_is_translated(
    hass: HomeAssistant, fake_recorded_iotawatt
) -> None:
    """Entities that are not channel sensors have a translated name."""
    entry = await _setup(hass, fake_recorded_iotawatt.host)
    channel_names = {s.getName() for s in entry.runtime_data.data["sensors"].values()}
    fixed = []
    for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if e.original_name in channel_names and e.translation_key in (
            None,
            *UNIT_KEYS,
        ):
            continue  # the user's own channel name
        fixed.append(e)
        assert e.translation_key, f"{e.entity_id} has a fixed name without a key"
        names = EN["entity"][e.domain]
        assert names[e.translation_key]["name"], e.entity_id
    assert len(fixed) > 10
    assert len(channel_names) > 10


def test_quality_scale_records_the_exemption() -> None:
    """The rule is exempt with a reason that names the device-set names."""
    rule = yaml.safe_load((COMPONENT / "quality_scale.yaml").read_text())["rules"][
        "entity-translations"
    ]
    assert rule["status"] == "exempt"
    assert "channel" in rule["comment"]
