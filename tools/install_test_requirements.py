"""Install the test requirements within Home Assistant's own version limits.

Without them, a new release of any dependency can break every test here with no
change in this repo. The limits are the ``package_constraints.txt`` that ships
inside each Home Assistant release, so that release is installed first.

    python tools/install_test_requirements.py            newest stable release
    python tools/install_test_requirements.py 2027.1.0b1 that version
    python tools/install_test_requirements.py --oldest   oldest one in hacs.json

``--oldest`` falls back to that month's newest beta when the release is not out
yet, and writes ``SKIP_OLDEST=1`` to ``$GITHUB_ENV`` when there is neither.
Run from the repository root. Uses only the standard library.
"""

import importlib
from importlib.metadata import requires
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.request

PYPI = "https://pypi.org/pypi/pytest-homeassistant/json"


def run_pip(*args):
    """Run ``pip install``, stopping on failure."""
    subprocess.run([sys.executable, "-m", "pip", "install", *args], check=True)


def installed_homeassistant():
    """Return the Home Assistant version the installed test package is for."""
    importlib.invalidate_caches()
    for requirement in requires("pytest-homeassistant"):
        if match := re.fullmatch(r"homeassistant==(\S+)", requirement):
            return match[1]
    raise RuntimeError("pytest-homeassistant does not name a Home Assistant version")


def constraints_file():
    """Return the path of the installed Home Assistant's version limits."""
    importlib.invalidate_caches()
    package = Path(find_spec("homeassistant").origin).parent
    return str(package / "package_constraints.txt")


def install(
    version,
    *,
    pip=run_pip,
    homeassistant_of=installed_homeassistant,
    constraints=constraints_file,
):
    """Install the test requirements for VERSION, or the newest if None."""
    plugin = "pytest-homeassistant" + (f"=={version}" if version else "")
    pip("--no-deps", "--upgrade", plugin)
    homeassistant = homeassistant_of()
    pip("--no-deps", f"homeassistant=={homeassistant}")
    pip("-c", constraints(), "-r", "requirements_test.txt", plugin)


def _order(version):
    """Sort key: by number, and a beta before its release."""
    number, _, beta = version.partition("b")
    return tuple(map(int, number.split("."))), not beta, int(beta or 0)


def oldest_version(wanted, releases):
    """Return WANTED if published, else its month's newest beta, else None."""
    if wanted in releases:
        return wanted
    month = wanted.rsplit(".", 1)[0]
    same_month = [
        v
        for v in releases
        if v.startswith(f"{month}.") and re.fullmatch(r"[\d.]+(b\d+)?", v)
    ]
    return max(same_month, key=_order, default=None)


def main(argv):
    """Pick the version and install."""
    if argv != ["--oldest"]:
        install(argv[0] if argv else None)
        return
    wanted = json.loads(Path("hacs.json").read_text(encoding="utf-8"))["homeassistant"]
    with urllib.request.urlopen(PYPI, timeout=30) as response:
        version = oldest_version(wanted, list(json.load(response)["releases"]))
    if version is None:
        print(
            f"::warning::Home Assistant {wanted} is not on PyPI yet (no release or "
            "beta); skipping the oldest-version tests"
        )
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env:
            env.write("SKIP_OLDEST=1\n")
        return
    if version != wanted:
        print(
            f"::warning::Home Assistant {wanted} is not released yet; testing "
            f"against {version} instead"
        )
    install(version)


if __name__ == "__main__":
    main(sys.argv[1:])
