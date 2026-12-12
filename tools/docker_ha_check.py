"""Run the fork in a real Home Assistant container against the fake IoTaWatt.

Used by ``.github/workflows/docker-ha.yml`` (issue #117), and by hand:

    python tools/docker_ha_check.py --image ghcr.io/home-assistant/home-assistant:stable

It starts the fake device (``tests/fake_iotawatt``, answering like the
recorded real one), starts Home Assistant in Docker with this repo's
``custom_components/iotawatt`` mounted, creates the first user over HTTP, adds
the integration through the config flow, and checks that every input and
output of the device became an entity with a sensible state. Docker must be
installed and ``aiohttp`` importable. Exit code 0 means all is well.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
BAD_STATES = {"unavailable", "unknown"}
VOLT_RANGE = (80.0, 280.0)  # mains in any country; a guess, wide on purpose
CLIENT_ID = "http://127.0.0.1:8123/"
CONTAINER = "iotawatt-docker-check"


def judge(states: list[dict], series: list[tuple[str, str]]) -> list[str]:
    """Return what is wrong with the entities; an empty list means all good.

    ``series`` is the device's (name, unit) list. Every series needs at least
    one sensor whose id or name contains it (a voltage may have none, as those
    are disabled by default), none of them may be unavailable
    or unknown, and a voltage must be a plausible mains voltage.
    """
    problems: list[str] = []
    for name, unit in series:
        slug = re.sub(r"\W+", "_", name).strip("_").lower()
        matches = [
            s
            for s in states
            if s["entity_id"].startswith("sensor.")
            and (
                slug in s["entity_id"]
                or name.lower() in s["attributes"].get("friendly_name", "").lower()
            )
        ]
        if not matches and unit == "Volts":
            continue  # voltage sensors are disabled by default
        if not matches:
            problems.append(f"no entity for '{name}'")
            continue
        for entity in matches:
            if entity["state"] in BAD_STATES:
                problems.append(f"{entity['entity_id']} is {entity['state']}")
            elif unit == "Volts":
                volts = float(entity["state"])
                if not VOLT_RANGE[0] <= volts <= VOLT_RANGE[1]:
                    problems.append(
                        f"{entity['entity_id']} is {volts} V, "
                        f"outside {VOLT_RANGE[0]:.0f}-{VOLT_RANGE[1]:.0f} V"
                    )
    return problems


class Home:
    """The little bit of Home Assistant's HTTP API this check needs."""

    def __init__(self, base: str) -> None:
        """Remember the address; the token comes from ``onboard``."""
        self.base = base
        self.token = ""

    def call(self, path: str, body: dict | None = None, form: bool = False):
        """Send a request and return the decoded answer."""
        data = None
        headers = {}
        if body is not None:
            if form:
                data = urllib.parse.urlencode(body).encode()
                headers["Content-Type"] = "application/x-www-form-urlencoded"
            else:
                data = json.dumps(body).encode()
                headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read() or "null")
        except urllib.error.HTTPError as err:
            raise SystemExit(f"{path}: HTTP {err.code}: {err.read()[:300]!r}") from err

    def wait_until_up(self, seconds: int) -> None:
        """Wait for the onboarding page to answer."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                urllib.request.urlopen(self.base + "/api/onboarding", timeout=5)
                return
            except urllib.error.URLError, OSError:
                time.sleep(3)
        raise SystemExit(f"Home Assistant did not start within {seconds} s")

    def onboard(self) -> None:
        """Create the first user and get a token, as the first-run page does."""
        made = self.call(
            "/api/onboarding/users",
            {
                "client_id": CLIENT_ID,
                "name": "Check",
                "username": "check",
                "password": "check-password-1",
                "language": "en",
            },
        )
        token = self.call(
            "/auth/token",
            {
                "grant_type": "authorization_code",
                "code": made["auth_code"],
                "client_id": CLIENT_ID,
            },
            form=True,
        )
        self.token = token["access_token"]

    def add_device(self, host: str) -> dict:
        """Add the integration through the config flow and return its result."""
        flow = self.call("/api/config/config_entries/flow", {"handler": "iotawatt"})
        if flow.get("type") != "form":
            raise SystemExit(f"config flow did not ask for a host: {flow}")
        return self.call(
            f"/api/config/config_entries/flow/{flow['flow_id']}", {"host": host}
        )

    def states(self) -> list[dict]:
        """Every state Home Assistant has."""
        return self.call("/api/states")


def docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run a docker command."""
    done = subprocess.run(["docker", *args], text=True, capture_output=True)
    if check and done.returncode:
        raise SystemExit(f"docker {args[0]} failed: {done.stderr.strip()}")
    return done


async def run(image: str, wait: int) -> int:
    """Start everything, check the entities, clean up. Returns the exit code."""
    sys.path.insert(0, str(ROOT))
    from tests.fake_iotawatt import FakeIotawatt

    device = FakeIotawatt.from_recording()
    await device.start()
    series = [(s.name, s.unit) for s in device.series]
    print(f"Fake IoTaWatt on {device.host} with {len(series)} series.")
    # Home Assistant (root in the container) writes files here that we may not
    # delete, so cleaning up is best effort.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as config:
        (Path(config) / "configuration.yaml").write_text(
            "default_config:\nlogger:\n  default: warning\n  logs:\n"
            "    custom_components.iotawatt: debug\n"
        )
        integration = ROOT / "custom_components" / "iotawatt"
        docker("rm", "-f", CONTAINER, check=False)
        docker(
            *("run", "-d", "--name", CONTAINER, "--network", "host"),
            *("-v", f"{config}:/config"),
            *("-v", f"{integration}:/config/custom_components/iotawatt:ro"),
            image,
        )
        try:
            home = Home("http://127.0.0.1:8123")
            print(f"Waiting up to {wait} s for {image} ...")
            # Blocking calls run in a thread so the fake device keeps answering.
            await asyncio.to_thread(home.wait_until_up, wait)
            await asyncio.to_thread(home.onboard)
            result = await asyncio.to_thread(home.add_device, device.host)
            print("Config flow result:", result.get("type"), result.get("title"))
            if result.get("type") != "create_entry":
                print("FAILED: the integration was not added:", result)
                return 1
            await asyncio.sleep(20)  # first poll and entity creation
            states = await asyncio.to_thread(home.states)
            problems = judge(states, series)
            sensors = [s for s in states if s["entity_id"].startswith("sensor.")]
            print(
                f"{len(sensors)} sensors in Home Assistant; {len(problems)} problems."
            )
            for state in sensors:
                print(f"  {state['entity_id']} = {state['state']}")
            for problem in problems:
                print("PROBLEM:", problem)
            return 1 if problems else 0
        finally:
            logs = docker("logs", CONTAINER, check=False)
            lines = (logs.stdout + logs.stderr).splitlines()
            mine = [line for line in lines if "iotawatt" in line.lower()]
            print("--- Home Assistant log lines mentioning iotawatt ---")
            print("\n".join(mine[-40:]))
            docker("rm", "-f", CONTAINER, check=False)
            await device.stop()


def main() -> None:
    """Parse arguments and run."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--image", default="ghcr.io/home-assistant/home-assistant:stable"
    )
    parser.add_argument("--wait", type=int, default=240, help="seconds to wait")
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.image, args.wait)))


if __name__ == "__main__":
    main()
