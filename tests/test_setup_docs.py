"""The setup fields are described for the user (issue #140).

Quality-scale rule ``docs-installation-parameters``: every value asked during
setup is explained in the setup form and in the documentation.
"""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
STRINGS = ROOT / "custom_components" / "iotawatt" / "translations" / "en.json"


@pytest.mark.parametrize("step_id", ["auth", "reauth_confirm", "reconfigure_auth"])
@pytest.mark.parametrize("field", ["username", "password"])
def test_the_login_step_explains_each_field(step_id: str, field: str) -> None:
    """Every login form has a description for the username and the password."""
    step = json.loads(STRINGS.read_text())["config"]["step"][step_id]
    assert step["data_description"][field].strip()


@pytest.mark.parametrize("page", ["README.md", "docs/entities.md"])
def test_the_docs_describe_each_setup_field(page: str) -> None:
    """Both pages have a 'Setting up' section that names every field."""
    text = (ROOT / page).read_text()
    assert "## Setting up" in text
    section = text.split("## Setting up", 1)[1].split("\n## ", 1)[0]
    for field in ("Host", "Username", "Password"):
        assert f"**{field}**" in section
