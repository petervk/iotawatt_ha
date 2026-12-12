"""Tests for the quality_scale.yaml file that tracks the quality-scale rules."""

from pathlib import Path

import yaml

QUALITY_SCALE_FILE = (
    Path(__file__).parent.parent
    / "custom_components"
    / "iotawatt"
    / "quality_scale.yaml"
)
STATUSES = {"done", "todo", "exempt"}


def _rules() -> dict:
    assert QUALITY_SCALE_FILE.exists(), "quality_scale.yaml is missing"
    return yaml.safe_load(QUALITY_SCALE_FILE.read_text())["rules"]


def test_file_lists_rules_with_a_valid_status() -> None:
    """The file has a rules section and every rule is done, todo or exempt."""
    rules = _rules()
    assert rules
    for name, rule in rules.items():
        status = rule if isinstance(rule, str) else rule["status"]
        assert status in STATUSES, f"{name} has status {status!r}"
