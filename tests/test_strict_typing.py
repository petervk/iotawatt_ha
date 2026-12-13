"""Guard the Platinum ``strict-typing`` rule: the strict mypy check must stay on."""

from configparser import ConfigParser
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_mypy_is_strict() -> None:
    """mypy.ini turns on strict mode for the integration."""
    config = ConfigParser()
    config.read(ROOT / "mypy.ini")
    assert config.getboolean("mypy", "strict") is True
    assert config["mypy"]["files"] == "custom_components/iotawatt"


def test_mypy_job_blocks() -> None:
    """CI runs mypy as a job that fails the build (no continue-on-error)."""
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    job = workflow.split("\n  mypy:\n", 1)[1]
    assert "run: mypy" in job
    assert "continue-on-error" not in job
