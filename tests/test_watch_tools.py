"""The scripts behind the weekly checks and the test install (tools/)."""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"

# Stands in for the GitHub command line tool. FAKE_GH holds the answer for each
# ref or for "releases"; anything not listed fails as `gh api` does on a 404.
FAKE_GH = """#!{python}
import json, os, sys
path = sys.argv[2]
key = path.split("?ref=")[1] if "?ref=" in path else "releases"
answers = json.loads(os.environ["FAKE_GH"])
if key not in answers:
    print('{{"message":"Not Found","status":"404"}}')
    sys.exit(1)
print("\\n".join(answers[key]))
"""


def _core_watch(tmp_path, answers, *args):
    gh = tmp_path / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable))
    gh.chmod(0o755)
    output = tmp_path / "github_output"
    output.write_text("")
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "core_watch.py"), *args],
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "FAKE_GH": json.dumps(answers),
            "GITHUB_OUTPUT": str(output),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, output.read_text()


FILES = ["a/sensor.py 111", "a/const.py 222"]


@pytest.mark.parametrize(
    "answers",
    [
        {},
        {"1.0.0": FILES},
        {"2.0.0": FILES},
        {"1.0.0": [], "2.0.0": []},
    ],
    ids=["both fail", "new fails", "old fails", "empty lists"],
)
def test_unreadable_files_are_never_reported_as_no_changes(tmp_path, answers):
    result, output = _core_watch(tmp_path, answers, "compare", "1.0.0", "2.0.0")

    assert result.returncode == 0, result.stderr
    assert output == "changed=unknown\n"
    assert "Could not compare" in result.stdout
    assert "No files changed" not in result.stdout


def test_same_files_are_no_change(tmp_path):
    answers = {"1.0.0": FILES, "2.0.0": FILES[::-1]}

    result, output = _core_watch(tmp_path, answers, "compare", "1.0.0", "2.0.0")

    assert output == "changed=false\n"
    assert "No files changed" in result.stdout


def test_changed_files_are_listed(tmp_path):
    answers = {"1.0.0": FILES, "2.0.0": ["a/sensor.py 999", "a/new.py 1"]}

    result, output = _core_watch(tmp_path, answers, "compare", "1.0.0", "2.0.0")

    assert output == "changed=true\n"
    assert "- a/const.py\n- a/new.py\n- a/sensor.py\n" in result.stdout
    assert "compare/1.0.0...2.0.0" in result.stdout


def test_latest_release_is_the_highest_stable_version(tmp_path):
    answers = {"releases": ["2026.9.4", "2026.11.0", "2027.1.0b1", "2026.10.1"]}

    result, _ = _core_watch(tmp_path, answers, "latest", "2026.10.0")

    assert result.stdout == "2026.11.0\n"


@pytest.mark.parametrize("answers", [{}, {"releases": []}], ids=["fails", "empty"])
def test_unreadable_releases_fail_the_run(tmp_path, answers):
    result, _ = _core_watch(tmp_path, answers, "latest", "2026.10.0")

    assert result.returncode != 0
    assert result.stdout == ""


def _installer():
    spec = importlib.util.spec_from_file_location(
        "install_test_requirements", ROOT / "tools" / "install_test_requirements.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_install_is_limited_by_that_versions_constraints():
    tool = _installer()
    commands = []

    tool.install(
        "2026.11.0",
        pip=lambda *args: commands.append(args),
        homeassistant_of=lambda: "2026.11.0",
        constraints=lambda: "/x/package_constraints.txt",
    )

    assert commands == [
        ("--no-deps", "--upgrade", "pytest-homeassistant==2026.11.0"),
        ("--no-deps", "homeassistant==2026.11.0"),
        (
            "-c",
            "/x/package_constraints.txt",
            "-r",
            "requirements_test.txt",
            "pytest-homeassistant==2026.11.0",
        ),
    ]


@pytest.mark.parametrize(
    ("releases", "expected"),
    [
        (["2027.1.0", "2027.1.0b2"], "2027.1.0"),
        (["2027.1.0b9", "2027.1.0b10", "2027.2.0b0"], "2027.1.0b10"),
        (["2026.12.3"], None),
    ],
    ids=["released", "beta only", "not published"],
)
def test_oldest_supported_version(releases, expected):
    assert _installer().oldest_version("2027.1.0", releases) == expected


@pytest.mark.parametrize("workflow", ["ci.yml", "core-watch.yml", "beta-watch.yml"])
def test_workflows_install_through_the_script(workflow):
    text = (WORKFLOWS / workflow).read_text()

    assert "install_test_requirements.py" in text
    assert "pip install -r requirements_test.txt" not in text
    assert "pytest-homeassistant==${{" not in text
