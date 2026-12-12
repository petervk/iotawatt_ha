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
<<<<<<< HEAD


def _rules() -> dict:
=======
AGENTS_FILE = Path(__file__).parent.parent / "AGENTS.md"

# Every rule of the Home Assistant quality scale (Bronze, Silver, Gold, Platinum).
ALL_RULES = {
    "action-exceptions",
    "action-setup",
    "appropriate-polling",
    "async-dependency",
    "brands",
    "common-modules",
    "config-entry-unloading",
    "config-flow",
    "config-flow-test-coverage",
    "dependency-transparency",
    "devices",
    "diagnostics",
    "discovery",
    "discovery-update-info",
    "docs-actions",
    "docs-configuration-parameters",
    "docs-data-update",
    "docs-examples",
    "docs-high-level-description",
    "docs-installation-instructions",
    "docs-installation-parameters",
    "docs-known-limitations",
    "docs-removal-instructions",
    "docs-supported-devices",
    "docs-supported-functions",
    "docs-troubleshooting",
    "docs-use-cases",
    "dynamic-devices",
    "entity-category",
    "entity-device-class",
    "entity-disabled-by-default",
    "entity-event-setup",
    "entity-translations",
    "entity-unavailable",
    "entity-unique-id",
    "exception-translations",
    "has-entity-name",
    "icon-translations",
    "inject-websession",
    "integration-owner",
    "log-when-unavailable",
    "parallel-updates",
    "reauthentication-flow",
    "reconfiguration-flow",
    "repair-issues",
    "runtime-data",
    "stale-devices",
    "strict-typing",
    "test-before-configure",
    "test-before-setup",
    "test-coverage",
    "unique-config-entry",
}

# Rules already met. A rule may only leave this list on purpose, in a PR that
# says why; it must never drop out of the file by accident.
MET_RULES = {
    "action-exceptions",
    "appropriate-polling",
    "async-dependency",
    "config-entry-unloading",
    "config-flow",
    "devices",
    "diagnostics",
    "docs-data-update",
    "docs-examples",
    "docs-high-level-description",
    "docs-installation-instructions",
    "docs-installation-parameters",
    "docs-known-limitations",
    "docs-removal-instructions",
    "docs-supported-devices",
    "docs-supported-functions",
    "docs-troubleshooting",
    "docs-use-cases",
    "entity-category",
    "entity-device-class",
    "entity-disabled-by-default",
    "entity-unavailable",
    "entity-unique-id",
    "inject-websession",
    "integration-owner",
    "log-when-unavailable",
    "reauthentication-flow",
    "repair-issues",
    "runtime-data",
    "test-before-configure",
    "test-before-setup",
}


def _rules() -> dict[str, str | dict[str, str]]:
>>>>>>> origin/main
    assert QUALITY_SCALE_FILE.exists(), "quality_scale.yaml is missing"
    return yaml.safe_load(QUALITY_SCALE_FILE.read_text())["rules"]


def test_file_lists_rules_with_a_valid_status() -> None:
    """The file has a rules section and every rule is done, todo or exempt."""
    rules = _rules()
    assert rules
    for name, rule in rules.items():
        status = rule if isinstance(rule, str) else rule["status"]
        assert status in STATUSES, f"{name} has status {status!r}"
<<<<<<< HEAD
=======


def _status(rule: str | dict[str, str]) -> str:
    return rule if isinstance(rule, str) else rule["status"]


def test_every_quality_scale_rule_is_listed() -> None:
    """No rule is missing from the file and no unknown rule is in it."""
    assert set(_rules()) == ALL_RULES


def test_every_exempt_rule_has_a_reason() -> None:
    """An exempt rule explains why it does not apply."""
    for name, rule in _rules().items():
        if _status(rule) == "exempt":
            assert isinstance(rule, dict), f"{name} is exempt without a reason"
            assert rule.get("comment", "").strip(), f"{name} has an empty reason"


def test_met_rules_stay_done() -> None:
    """A rule that was met is still marked done."""
    rules = _rules()
    for name in MET_RULES:
        assert _status(rules[name]) == "done", f"{name} is no longer done"


def test_agents_file_says_to_update_the_quality_scale_file() -> None:
    """The coding-agent notes tell agents to keep quality_scale.yaml current."""
    assert "quality_scale.yaml" in AGENTS_FILE.read_text()
>>>>>>> origin/main
