"""Scrub raw IoTaWatt answers so they are safe to publish.

Usage:  py scrub_capture.py RAW_DIR OUT_DIR

Capture first (read-only GETs, about 2 seconds apart, never iotamsgs.txt or
/command), saving each answer as a file in RAW_DIR:

  /status?wifi=yes                       status_wifi.json
  /status?inputs=yes&outputs=yes         status_io.json
  /status?datalogs=yes                   status_datalogs.json
  /status?stats=yes&wifi=yes&datalogs=yes&uploaders=yes&device=yes&passwords=yes
                                         status_wide.json
  /query?show=series                     query_series.json
  /query?select=[<every series as name.unit>]&begin=s-30s&end=s&group=30s
                                         query_current.json
  /query?select=[time.iso,<non-voltage series as name.wh.d3>]&begin=d&end=s&group=all
                                         query_energy.json

Reads the seven files saved by the capture steps (status_*.json, query_*.json)
and writes cleaned copies. It changes: the MAC address, network name (SSID),
IP address, device name, uploader messages, and the names of your inputs and
outputs (circuit names). Everything else (readings, times, sizes) is kept.
It then searches the output for anything it should have removed and stops
with an error if it finds it, so a wrong file is never written silently.
"""

import json
from pathlib import Path
import re
import sys

FAKE_MAC = "AA:BB:CC:DD:EE:FF"
FAKE_IP = "192.0.2.10"  # a documentation-only address
FAKE_SSID = "example-network"
FAKE_NAME = "IotaWatt"

MAC_RE = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
IP_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def load(raw: Path, name: str):
    """Read one JSON file of the capture, or None if it was not captured."""
    path = raw / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def secrets_in(raw: Path) -> set[str]:
    """Collect the real values that must not survive anywhere in the output."""
    found: set[str] = set()
    for name in ("status_wifi.json", "status_wide.json"):
        data = load(raw, name) or {}
        wifi = data.get("wifi", {})
        for key in ("SSID", "IP", "mac"):
            if wifi.get(key):
                found.add(str(wifi[key]))
        if data.get("device", {}).get("name"):
            found.add(data["device"]["name"])
    # A real value that equals the stand-in (such as the default device name
    # "IotaWatt") is harmless: it cannot reveal anything.
    fakes = {FAKE_MAC, FAKE_IP, FAKE_SSID, FAKE_NAME}
    return {s for s in found if (len(s) > 3 or s.isdigit()) and s not in fakes}


def rename_map(raw: Path) -> dict[str, str]:
    """Return generic names for the circuits, in the order the device lists them."""
    series = (load(raw, "query_series.json") or {}).get("series", [])
    io = load(raw, "status_io.json") or {}
    outputs = {o["name"] for o in io.get("outputs", [])}
    names: dict[str, str] = {}
    for index, entry in enumerate(series, start=1):
        if entry["name"] in outputs:
            names[entry["name"]] = f"output_{index}"
        elif entry["unit"] == "Volts":
            names[entry["name"]] = "Voltage" if index == 1 else f"Voltage_{index}"
        else:
            names[entry["name"]] = f"circuit_{index}"
    return names


def scrub(data, names: dict[str, str], key: str = ""):
    """Return a copy of ``data`` with every personal value replaced."""
    if isinstance(data, dict):
        return {k: scrub(v, names, k) for k, v in data.items()}
    if isinstance(data, list):
        return [scrub(v, names, key) for v in data]
    if isinstance(data, str):
        if key == "SSID":
            return FAKE_SSID
        if key == "IP":
            return FAKE_IP
        if key == "mac":
            return FAKE_MAC
        if key == "message":
            return "example message"
        if key == "name" and data in names:
            return names[data]
        if key == "name":
            return FAKE_NAME  # the device's own name
        return MAC_RE.sub(FAKE_MAC, IP_RE.sub(FAKE_IP, data))
    return data


def strings_in(data):
    """Every string value in a parsed JSON document."""
    if isinstance(data, dict):
        for value in data.values():
            yield from strings_in(value)
    elif isinstance(data, list):
        for value in data:
            yield from strings_in(value)
    elif isinstance(data, str):
        yield data


def main() -> int:
    """Scrub the files named on the command line; return the exit code."""
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    raw, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    secrets = secrets_in(raw)
    names = rename_map(raw)
    wanted = sorted(p.name for p in raw.glob("*.json"))
    if not wanted:
        print(f"No .json files in {raw}")
        return 1
    for name in wanted:
        text = scrub(load(raw, name), names)
        result = json.dumps(text, indent=2, sort_keys=False) + "\n"
        (out / name).write_text(result, encoding="utf-8")
        print(f"wrote {out / name}")
    # Safety net: nothing real may remain, in any file.
    leaks: list[tuple[str, str]] = []
    real_names = {n for n, new in names.items() if n != new}
    for path in out.glob("*.json"):
        body = path.read_text(encoding="utf-8")
        leaks += [(path.name, secret) for secret in secrets if secret in body]
        leaks += [
            (path.name, text)
            for text in strings_in(json.loads(body))
            if text in real_names
        ]
        leaks += [
            (path.name, "a MAC address") for _ in set(MAC_RE.findall(body)) - {FAKE_MAC}
        ]
        leaks += [
            (path.name, "an IP-like number " + ip)
            for ip in set(IP_RE.findall(body)) - {FAKE_IP}
        ]
    if leaks:
        for name, what in leaks:
            print(f"LEAK in {name}: {what!r}")
        print("Do not share these files. Tell Claude which line was reported.")
        return 1
    print("Done: no MAC, IP, network name, device name or circuit name remains.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
