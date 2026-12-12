"""The recorded device answers and the script that scrubs new ones."""

import importlib.util
import json
from pathlib import Path
import re

import pytest

from .fake_iotawatt.device import RECORDINGS

ROOT = Path(__file__).parent.parent
MAC = re.compile(r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b")
IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")


def _scrub_module():
    spec = importlib.util.spec_from_file_location(
        "scrub_capture", ROOT / "tools" / "scrub_capture.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_recordings_hold_no_personal_details() -> None:
    """Recorded files contain only the stand-in MAC, address and network name."""
    files = sorted(RECORDINGS.glob("*.json"))
    assert len(files) == 7
    for path in files:
        text = path.read_text(encoding="utf-8")
        json.loads(text)
        assert set(MAC.findall(text)) <= {"AA:BB:CC:DD:EE:FF"}, path.name
        assert set(IP.findall(text)) <= {"192.0.2.10"}, path.name
        assert '"SSID"' not in text or '"example-network"' in text, path.name


def _write_raw(folder: Path, *, extra: dict | None = None) -> None:
    wifi = {"SSID": "RealHomeWifi", "IP": "10.9.8.7", "mac": "30:AE:A4:12:34:56"}
    wide = {
        "wifi": wifi,
        "device": {"name": "HouseMeter"},
        "uploaders": [{"id": "emoncms", "message": "post to http://10.9.8.6 failed"}],
        **(extra or {}),
    }
    files = {
        "status_wifi.json": {"wifi": wifi},
        "status_wide.json": wide,
        "status_io.json": {
            "inputs": [{"channel": 0}, {"channel": 1}],
            "outputs": [{"name": "Dryer_total", "units": "Watts", "value": 1}],
        },
        "query_series.json": {
            "series": [
                {"name": "Mains", "unit": "Volts"},
                {"name": "Kitchen", "unit": "Watts"},
                {"name": "Dryer_total", "unit": "Watts"},
            ]
        },
    }
    for name, content in files.items():
        (folder / name).write_text(json.dumps(content))


def test_the_scrub_script_replaces_personal_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Network name, address, MAC, device name and circuit names are replaced."""
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    _write_raw(raw)
    scrub = _scrub_module()
    monkeypatch.setattr("sys.argv", ["scrub_capture.py", str(raw), str(out)])

    assert scrub.main() == 0

    text = "".join(p.read_text() for p in out.glob("*.json"))
    for secret in ("RealHomeWifi", "10.9.8", "30:AE", "HouseMeter", "Kitchen", "Dryer"):
        assert secret not in text
    series = json.loads((out / "query_series.json").read_text())["series"]
    assert [s["name"] for s in series] == ["Voltage", "circuit_2", "output_3"]


def test_the_scrub_script_stops_when_something_real_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    """A real value in an unexpected field is reported, not written silently."""
    raw, out = tmp_path / "raw", tmp_path / "out"
    raw.mkdir()
    _write_raw(raw, extra={"note": {"text": "joined RealHomeWifi"}})
    scrub = _scrub_module()
    monkeypatch.setattr("sys.argv", ["scrub_capture.py", str(raw), str(out)])

    assert scrub.main() == 1
    assert "LEAK in status_wide.json" in capsys.readouterr().out
