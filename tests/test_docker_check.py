"""The judging step of the Docker HA check (tools/docker_ha_check.py)."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).parent.parent
SERIES = [("Voltage", "Volts"), ("circuit_2", "Watts"), ("output_16", "Watts")]


def _tool():
    spec = importlib.util.spec_from_file_location(
        "docker_ha_check", ROOT / "tools" / "docker_ha_check.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _state(entity_id: str, state: str, name: str) -> dict:
    return {
        "entity_id": entity_id,
        "state": state,
        "attributes": {"friendly_name": name},
    }


GOOD = [
    _state("sensor.iotawatt_voltage", "117.9", "IotaWatt Voltage"),
    _state("sensor.iotawatt_circuit_2", "1936.5", "IotaWatt circuit_2"),
    _state("sensor.iotawatt_circuit_2_wh", "7.5", "IotaWatt circuit_2 Wh"),
    _state("sensor.iotawatt_output_16", "0", "IotaWatt output_16"),
]


def test_good_states_have_no_problems() -> None:
    assert _tool().judge(GOOD, SERIES) == []


def test_a_missing_series_is_reported() -> None:
    states = [s for s in GOOD if "output_16" not in s["entity_id"]]
    problems = _tool().judge(states, SERIES)
    assert problems == ["no entity for 'output_16'"]


def test_voltage_without_an_entity_is_fine() -> None:
    """Voltage sensors are disabled by default, so they have no state."""
    assert _tool().judge(GOOD[1:], SERIES) == []


def test_unavailable_state_is_reported() -> None:
    states = [
        *GOOD[:1],
        _state("sensor.iotawatt_circuit_2", "unavailable", "IotaWatt circuit_2"),
        *GOOD[2:],
    ]
    problems = _tool().judge(states, SERIES)
    assert problems == ["sensor.iotawatt_circuit_2 is unavailable"]


def test_voltage_out_of_range_is_reported() -> None:
    states = [_state("sensor.iotawatt_voltage", "5000", "IotaWatt Voltage"), *GOOD[1:]]
    problems = _tool().judge(states, SERIES)
    assert problems == ["sensor.iotawatt_voltage is 5000.0 V, outside 80-280 V"]


def test_non_iotawatt_entities_are_ignored() -> None:
    other = _state("sensor.sun_next_dawn", "unavailable", "Sun Next dawn")
    assert _tool().judge([*GOOD, other], SERIES) == []
