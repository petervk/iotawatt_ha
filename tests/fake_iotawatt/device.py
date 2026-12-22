"""A fake IoTaWatt that speaks the device's HTTP API (tracked in issue #107).

The real integration and the real ``ha-iotawattpy`` library talk to this
server over HTTP, so their request building, parsing and error handling all
run, which the other tests (that replace the library) do not cover.

The answers follow the firmware source (boblemaire/IoTaWatt,
``Firmware/IotaWatt/webServer.cpp``, ``CSVquery.cpp`` and ``auth.cpp``):

* ``/status`` answers only the parts asked for (``inputs``, ``outputs``,
  ``wifi``, ``datalogs``, ``stats``, ``device``, ``uploaders``, ``passwords``).
  A power input's ``Watts`` is a string, as in the firmware.
* ``/query?show=series`` lists voltage and power inputs, then outputs.
* ``/query?select=[...]`` answers a JSON list of rows, one value per
  selected series; a bad series gives HTTP 400 and
  ``{"error":"invalid query. Invalid series: NAME"}``.
* ``/command?restart`` answers ``ok`` (admin login only).
* Passwords use digest authentication (``qop="auth"``), user and admin level.

All data here is made up. Captured real answers, with personal details
removed, are planned as a follow-up (issue #107).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
import hashlib
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from aiohttp import web

MAC = "AA:BB:CC:DD:EE:FF"  # made up
RECORDINGS = Path(__file__).parent / "recordings"

# What a query method suffix means: the unit it asks for.
_METHODS = ("watts", "volts", "amps", "va", "var", "pf", "hz", "wh", "varh")
_PRECISION = re.compile(r"\.d(\d)$")


class Fault:
    """Ways one request can go wrong. Pass one to ``FakeIotawatt.inject``."""

    SHORT_ROW = "short_row"  # a query row with one value too few
    LONG_ROW = "long_row"  # a query row with one value too many
    GLITCH = "glitch"  # the -1e17 garbage the device sometimes returns
    TIMEOUT = "timeout"  # no answer until the client gives up
    DROP = "drop"  # the connection closes in the middle of the answer
    TRUNCATED = "truncated"  # half of a JSON answer, then the end
    INCOMPLETE = "incomplete"  # a valid answer with the lists cut short
    SERVER_ERROR = "server_error"  # HTTP 500
    UNAUTHORIZED = "unauthorized"  # HTTP 401 whatever the password
    BAD_BYTES = "bad_bytes"  # a query answer with bytes that are not text
    NULL_LISTS = "null_lists"  # "inputs" and "outputs" are null
    ERROR_REPLY = "error_reply"  # HTTP 500 with a JSON object that says why


@dataclass
class Series:
    """One input or output of the device."""

    name: str
    unit: str  # "Volts", "Watts" or an output's own unit
    value: float  # what the device is reading now
    channel: int | None = None  # input channel number; None for an output
    wh: float = 0.0  # energy in the query period, for power series
    status: dict[str, Any] | None = None  # recorded /status entry, sent as is


def _default_series() -> list[Series]:
    return [
        Series("Voltage", "Volts", 121.5, channel=0),
        Series("heat_pump", "Watts", 850.0, channel=1, wh=7.0),
        Series("solar", "Watts", -400.0, channel=2, wh=-3.0),
        Series("total", "Watts", 450.0, wh=4.0),  # an output (a script)
    ]


@dataclass
class _Injected:
    kind: str  # the request kind it applies to, or "any"
    fault: str
    times: int


@dataclass
class FakeIotawatt:
    """The device. Change its attributes between requests to change its answers."""

    series: list[Series] = field(default_factory=_default_series)
    users: dict[str, str] = field(default_factory=dict)  # name -> password
    admins: dict[str, str] = field(default_factory=dict)  # admin passwords
    mac: str = MAC
    device_name: str = "IotaWatt"
    requests: list[str] = field(default_factory=list)  # kind of every request
    paths: list[str] = field(default_factory=list)  # path and query of each
    restarts: int = 0
    recorded_status: dict[str, Any] | None = None  # a recorded wide /status answer
    # Changes the body of a good answer before it is sent: (kind, body) -> body.
    mangle: Callable[[str, bytes], bytes] | None = None
    _faults: list[_Injected] = field(default_factory=list)
    _runner: web.AppRunner | None = None
    _port: int = 0
    _released: asyncio.Event = field(default_factory=asyncio.Event)

    @classmethod
    def from_recording(cls, folder: Path = RECORDINGS) -> FakeIotawatt:
        """A device that answers like the one recorded in ``folder``.

        The recording is a real device's answers with personal details
        removed (``tools/scrub_capture.py``): the series, the inputs and
        outputs, the readings and the wide status.
        """

        def load(name: str) -> Any:
            return json.loads((folder / name).read_text(encoding="utf-8"))

        listed = load("query_series.json")["series"]
        io = load("status_io.json")
        output_names = {o["name"] for o in io["outputs"]}
        current = load("query_current.json")[0]
        energy = load("query_energy.json")[0][1:]  # after the time
        inputs = iter(io["inputs"])
        energy_values = iter(energy)
        series: list[Series] = []
        for index, entry in enumerate(listed):
            wh = 0.0 if entry["unit"] == "Volts" else next(energy_values)
            if entry["name"] in output_names:
                series.append(
                    Series(entry["name"], entry["unit"], current[index], wh=wh)
                )
                continue
            raw = next(inputs)
            series.append(
                Series(
                    entry["name"],
                    entry["unit"],
                    current[index],
                    channel=raw["channel"],
                    wh=wh,
                    status=raw,
                )
            )
        return cls(series=series, recorded_status=load("status_wide.json"))

    # -- control -------------------------------------------------------------

    @property
    def host(self) -> str:
        """The address for the integration's host setting."""
        return f"127.0.0.1:{self._port}"

    def count(self, kind: str) -> int:
        """How many requests of this kind have arrived."""
        return self.requests.count(kind)

    def inject(self, fault: str, kind: str = "any", times: int = 1) -> None:
        """Make the next ``times`` requests of ``kind`` fail in this way."""
        self._faults.append(_Injected(kind, fault, times))

    def clear_faults(self) -> None:
        """Forget every injected fault."""
        self._faults.clear()

    async def start(self) -> None:
        """Listen on a free local port."""
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self._runner = web.AppRunner(app, shutdown_timeout=0.1)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self._port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]

    async def stop(self) -> None:
        """Stop listening."""
        self._released.set()
        if self._runner is not None:
            await self._runner.cleanup()

    # -- requests ------------------------------------------------------------

    @staticmethod
    def kind_of(path: str, params: dict[str, list[str]]) -> str:
        """Name what a request asks for, so tests can count and fail them."""
        if path == "/command":
            return "command"
        if path == "/status":
            if "inputs" in params:
                return "io"
            if "datalogs" in params and "wifi" not in params:
                return "datalogs"
            if "stats" in params:
                return "device_status"
            return "wifi"
        if path == "/query":
            if params.get("show") == ["series"]:
                return "series"
            return "query"
        return "other"

    def _take_fault(self, kind: str) -> str | None:
        for injected in self._faults:
            if injected.kind in (kind, "any") and injected.times > 0:
                injected.times -= 1
                return injected.fault
        return None

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        response = await self._answer(request)
        if (
            self.mangle is not None
            and isinstance(response, web.Response)
            and response.status == 200
            and response.content_type == "application/json"
        ):
            parts = urlsplit(str(request.rel_url))
            params = parse_qs(parts.query, keep_blank_values=True)
            assert isinstance(response.body, bytes)
            response.body = self.mangle(self.kind_of(parts.path, params), response.body)
        return response

    async def _answer(self, request: web.Request) -> web.StreamResponse:
        parts = urlsplit(str(request.rel_url))
        params = parse_qs(parts.query, keep_blank_values=True)
        kind = self.kind_of(parts.path, params)
        self.requests.append(kind)
        self.paths.append(str(request.rel_url))

        fault = self._take_fault(kind)
        if fault == Fault.UNAUTHORIZED:
            return self._challenge()
        if (denied := self._check_login(request, parts.path)) is not None:
            return denied
        if fault == Fault.TIMEOUT:
            await self._released.wait()  # until the fake stops
        if fault == Fault.SERVER_ERROR:
            return web.Response(status=500, text="Internal Server Error")
        if fault == Fault.ERROR_REPLY:
            return web.json_response({"error": "out of memory"}, status=500)

        if parts.path == "/status":
            body = self._status(params, incomplete=fault == Fault.INCOMPLETE)
            if fault == Fault.NULL_LISTS:
                body = {"inputs": None, "outputs": None}
            return await self._send_json(request, body, fault)
        if parts.path == "/query":
            return await self._query(request, params, fault)
        if parts.path == "/command" and "restart" in params:
            self.restarts += 1
            return web.Response(text="ok", content_type="text/plain")
        return web.Response(status=404, text=f"Not found: GET, URI: {parts.path}")

    async def _send_json(
        self, request: web.Request, body: Any, fault: str | None
    ) -> web.StreamResponse:
        text = json.dumps(body, separators=(",", ":"))
        if fault in (Fault.DROP, Fault.TRUNCATED):
            response = web.StreamResponse(status=200)
            response.content_type = "application/json"
            response.content_length = len(text)  # promise more than is sent
            await response.prepare(request)
            await response.write(text[: len(text) // 2].encode())
            if request.transport is not None:
                request.transport.close()
            return response
        return web.Response(text=text, content_type="application/json")

    # -- authentication (digest, as the firmware does it) ---------------------

    def _challenge(self) -> web.Response:
        header = (
            f'Digest realm="{self.device_name}",qop="auth",'
            f'nonce="{"0123456789abcdef" * 2}"'
        )
        return web.Response(
            status=401,
            text="IoTaWatt-Login",
            content_type="text/html",
            headers={"WWW-Authenticate": header},
        )

    def _check_login(self, request: web.Request, path: str) -> web.Response | None:
        needs_admin = path == "/command"
        passwords = self.admins if needs_admin else {**self.users, **self.admins}
        if not self.users and not self.admins and not needs_admin:
            return None  # no passwords are set
        if not self.admins and needs_admin and not self.users:
            return None
        header = request.headers.get("Authorization", "")
        if not header.startswith("Digest "):
            return self._challenge()
        fields = {
            key: quoted or plain
            for key, quoted, plain in re.findall(
                r'(\w+)=(?:"([^"]*)"|([^",\s]*))', header
            )
        }
        user = fields.get("username", "")
        if user not in passwords:
            return self._challenge()
        ha1 = hashlib.md5(
            f"{user}:{self.device_name}:{passwords[user]}".encode()
        ).hexdigest()
        ha2 = hashlib.md5(f"GET:{fields.get('uri', '')}".encode()).hexdigest()
        expected = hashlib.md5(
            f"{ha1}:{fields.get('nonce')}:{fields.get('nc')}:"
            f"{fields.get('cnonce')}:{fields.get('qop')}:{ha2}".encode()
        ).hexdigest()
        if fields.get("response") != expected:
            return self._challenge()
        return None

    # -- /status ----------------------------------------------------------------

    def _inputs(self) -> list[Series]:
        return [s for s in self.series if s.channel is not None]

    def _status(self, params: dict[str, list[str]], *, incomplete: bool) -> dict:
        now = int(datetime.now(UTC).timestamp())
        root: dict[str, Any] = {}
        if "device" in params:
            root["device"] = {
                "name": self.device_name,
                "timediff": -300,
                "allowdst": True,
                "update": "NONE",
            }
        if "stats" in params:
            root["stats"] = {
                "cyclerate": 50.0,
                "chanrate": 100,
                "starttime": now - 86400,
                "currenttime": now,
                "runseconds": 86400,
                "stack": 22000,
                "version": "02_08_04",
                "frequency": 60.0,
                "lowbat": False,
            }
        if "inputs" in params:
            inputs: list[dict[str, Any]] = []
            for s in self._inputs():
                if s.status is not None:
                    inputs.append(s.status)
                elif s.unit == "Volts":
                    inputs.append(
                        {
                            "channel": s.channel,
                            "Vrms": s.value,
                            "Hz": 60.0,
                            "phase": 0.0,
                        }
                    )
                else:
                    inputs.append(
                        {
                            "channel": s.channel,
                            "Watts": f"{round(s.value):>2d}",
                            "Pf": 0.95,
                            "phase": 1.5,
                            "lastphase": 1.5,
                        }
                    )
            root["inputs"] = inputs[:1] if incomplete else inputs
        if "outputs" in params:
            outputs = [
                {"name": s.name, "units": s.unit, "value": s.value}
                for s in self.series
                if s.channel is None
            ]
            root["outputs"] = [] if incomplete else outputs
        if "uploaders" in params:
            root["uploaders"] = []
        if "datalogs" in params:
            root["datalogs"] = [
                {
                    "id": "Current",
                    "firstkey": now - 86400,
                    "lastkey": now,
                    "size": 1_000_000,
                    "interval": 5,
                },
                {
                    "id": "History",
                    "firstkey": now - 400 * 86400,
                    "lastkey": now,
                    "size": 5_000_000,
                    "interval": 3600,
                },
            ]
        if "wifi" in params:
            root["wifi"] = {
                "connecttime": now - 86400,
                "SSID": "example-network",
                "IP": "192.0.2.10",
                "channel": 6,
                "RSSI": -60,
                "mac": self.mac,
            }
        if "passwords" in params:
            root["passwords"] = {
                "admin": bool(self.admins),
                "user": bool(self.users),
                "localAccess": False,
            }
        if self.recorded_status is not None:
            for key in list(root):
                if key in self.recorded_status:
                    root[key] = self.recorded_status[key]
                elif key == "uploaders":
                    del root[key]  # the recorded device sent no such part
        return root

    # -- /query -----------------------------------------------------------------

    def _series_list(self, *, incomplete: bool) -> dict[str, Any]:
        listed = [
            s for s in self.series if s.channel is None or s.unit in ("Volts", "Watts")
        ]
        listed = sorted(listed, key=lambda s: (s.channel is None, s.channel or 0))
        if incomplete:
            listed = listed[:1]
        return {"series": [{"name": s.name, "unit": s.unit} for s in listed]}

    async def _query(
        self, request: web.Request, params: dict[str, list[str]], fault: str | None
    ) -> web.StreamResponse:
        if params.get("show") == ["series"]:
            body = self._series_list(incomplete=fault == Fault.INCOMPLETE)
            return await self._send_json(request, body, fault)
        if fault == Fault.BAD_BYTES:
            return web.Response(
                body=b'[["\xff\xfe",1,2,3]]', content_type="application/json"
            )
        select = params.get("select", [""])[0]
        if not (select.startswith("[") and select.endswith("]")):
            return self._query_error("select not an array []")
        if not {"begin", "end", "group"} <= params.keys():
            return self._query_error("Missing begin, end or group.")
        row: list[Any] = []
        for name in select[1:-1].split(","):
            if name == "time.iso":
                row.append(_period_start(params["begin"][0]))
                continue
            value = self._value_of(name)
            if value is None:
                base = _strip(name)[0]
                return self._query_error(f"Invalid series: {base}")
            row.append(value)
        if fault == Fault.SHORT_ROW:
            row = row[:-1]
        elif fault == Fault.LONG_ROW:
            row.append(0.0)
        elif fault == Fault.GLITCH:
            row = [v if isinstance(v, str) else -1e17 for v in row]
        return await self._send_json(request, [row], fault)

    @staticmethod
    def _query_error(reason: str) -> web.Response:
        text = json.dumps({"error": f"invalid query. {reason}"})
        return web.Response(status=400, text=text, content_type="text/plain")

    def _value_of(self, name: str) -> float | None:
        base, method, digits = _strip(name)
        for s in self.series:
            if s.name == base:
                value = s.wh if method in ("wh", "varh") else s.value
                return _number(value, 1 if digits is None else digits)
        return None


def _period_start(begin: str) -> str:
    """The time of the one row of a ``group=all`` query: where it starts.

    ``d`` is the last midnight. The fake's local time is UTC.
    """
    if begin == "d":
        return datetime.now(UTC).strftime("%Y-%m-%dT00:00:00")
    return begin.removesuffix("Z")


def _number(value: float, digits: int) -> float:
    """Round like the firmware prints: whole numbers have no decimal point."""
    rounded = round(value, digits)
    return int(rounded) if rounded == int(rounded) else rounded


def _strip(name: str) -> tuple[str, str | None, int | None]:
    """Split ``heat_pump.wh.d3`` into the series, the method and the decimals."""
    digits = None
    if match := _PRECISION.search(name):
        digits = int(match.group(1))
        name = name[: match.start()]
    for method in _METHODS:
        if name.endswith(f".{method}"):
            return name[: -len(method) - 1], method, digits
    return name, None, digits
