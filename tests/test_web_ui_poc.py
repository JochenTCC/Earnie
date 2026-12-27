"""Web UI in the daemon (POC, ``internal doc web-ui-poc``): same content as Streamlit, safe server."""
from __future__ import annotations

import base64
import gzip
import http.client
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest

from ui.web import figure, server

ROOT = Path(__file__).resolve().parents[1]
_TIME = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)(?:[+-]\d\d:\d\d)?")


def _run(mode: str, folder: Path) -> dict:
    runtime, out = folder / mode, folder / f"{mode}.json"
    runtime.mkdir()
    proc = subprocess.run(
        [sys.executable, "-m", "tests.web_ui_payload_runner", mode, str(runtime), str(out)],
        cwd=ROOT,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
        capture_output=True, text=True, encoding="utf-8",
    )
    assert proc.returncode == 0, proc.stderr[-4000:]
    return json.loads(out.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def answers(tmp_path_factory) -> dict[str, dict]:
    pytest.importorskip("time_machine", exc_type=ImportError)
    folder = tmp_path_factory.mktemp("web_ui")
    with ThreadPoolExecutor(2) as pool:
        return dict(zip(("web", "package"), pool.map(lambda mode: _run(mode, folder), ("web", "package"))))


def _comparable(value):
    """Without the default template of the Plotly package (``static/app.js`` sets the part in use)."""
    if isinstance(value, dict) and "bdata" in value:  # the package's packed number arrays
        return _comparable(np.frombuffer(base64.b64decode(value["bdata"]), dtype=value["dtype"]).tolist())
    if isinstance(value, dict):
        return {k: _comparable(v) for k, v in value.items() if k != "template" and v not in (None, {})}
    if isinstance(value, list):
        return [_comparable(item) for item in value]
    if isinstance(value, str) and (time := _TIME.fullmatch(value)):
        return time[1]  # Plotly.js ignores the UTC offset, the package partly removes it before
    if isinstance(value, float):
        return round(value, 9) if value == value else None  # both are a gap in the line
    return value


def _differences(a, b, path: str = ""):
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            yield from _differences(a.get(key, "missing"), b.get(key, "missing"), f"{path}.{key}")
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for index, pair in enumerate(zip(a, b)):
            yield from _differences(*pair, f"{path}[{index}]")
    elif a != b:
        yield f"{path}: {str(a)[:120]} != {str(b)[:120]}"


def test_web_answers_equal_those_built_with_streamlit_and_plotly(answers):
    web, package = answers["web"]["answers"], answers["package"]["answers"]
    assert web.keys() == package.keys()
    assert list(_differences(_comparable(web), _comparable(package))) == []


def test_answers_contain_every_chart(answers):
    web = answers["web"]["answers"]
    for device in ("desktop", "phone"):
        assert web[f"{device}/now"]["chart1"]["data"]
        assert web[f"{device}/now"]["chart2"]["data"]
        assert web[f"{device}/monitor_live"]["chart"]["data"][0]["type"] == "sankey"
        assert web[f"{device}/cockpit_page"]["plan"]["axis"]["data"]
        assert "<svg" in web[f"{device}/cockpit_live"]["flow"]["svg"]


def test_web_answers_load_no_streamlit_or_plotly(answers):
    assert answers["web"]["packages"] == []
    assert answers["package"]["packages"] == ["plotly", "streamlit"]


def test_recorder_rejects_what_it_does_not_cover():
    with pytest.raises(NotImplementedError):
        figure.Figure().add_vline(x=1, annotation_text="a", annotation_position="bottom")
    with pytest.raises(NotImplementedError):
        figure.make_subplots(rows=1, cols=2, shared_xaxes=True, row_heights=[1], vertical_spacing=0)
    assert not hasattr(figure, "Heatmap")


def test_select_web_after_streamlit_was_handed_out_fails():
    code = "from ui.frontend import st\nfrom ui import frontend\nfrontend.select_web()"
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    assert "came too late" in proc.stderr


# --- server --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "local"),
    [
        ("192.168.1.5:8502", True), ("[::1]:8502", True), ("localhost", True), ("earnie", True),
        ("earnie.local:8502", True), ("earnie.fritz.box", True),
        ("evil.example.com", False), ("local.example", False), ("", False), (None, False), ("[", False),
    ],
)
def test_only_home_network_names_are_answered(host, local):
    assert server.is_local_host(host) is local


def test_web_ui_is_off_without_a_port(monkeypatch):
    monkeypatch.delenv(server.PORT_ENV, raising=False)
    assert server.start_configured_web_ui() is None
    monkeypatch.setenv(server.PORT_ENV, "abc")
    with pytest.raises(ValueError, match=server.PORT_ENV):
        server.configured_port()


@pytest.fixture
def web_server(monkeypatch):
    monkeypatch.setenv(server.EXPERT_ENV, "1")
    """The real server; ``payload`` runs here with the packages this test process has loaded."""
    import threading

    instance = server.WebServer(0, "127.0.0.1")
    threading.Thread(target=instance.serve_forever, daemon=True).start()
    yield instance
    instance.shutdown()
    instance.server_close()


def _ask(web_server, method: str, path: str, body: str | None = None, **headers: str):
    connection = http.client.HTTPConnection("127.0.0.1", web_server.server_address[1], timeout=20)
    connection.request(method, path, body=body, headers={k.replace("_", "-"): v for k, v in headers.items()})
    response = connection.getresponse()
    raw = response.read()
    if response.headers.get("Content-Encoding") == "gzip":
        raw = gzip.decompress(raw)
    return response.status, raw


def test_monitor_is_not_answered_outside_the_expert_version(web_server, monkeypatch):
    monkeypatch.delenv(server.EXPERT_ENV)
    assert _ask(web_server, "GET", "/api/monitor/live")[0] == 404


def test_static_files_and_chart_library(web_server):
    for path in ("/", "/app.js", "/style.css"):
        assert _ask(web_server, "GET", path)[0] == 200
    status, script = _ask(web_server, "GET", "/plotly.min.js")
    assert status == 200 and len(script) == server.plotly_js_path().stat().st_size
    assert _ask(web_server, "GET", "/../server.py")[0] == 404
    assert _ask(web_server, "GET", "/", Host="evil.example.com")[0] == 403


def test_write_needs_the_header_and_valid_input(web_server, monkeypatch):
    from ui.web import payload

    saved = []
    monkeypatch.setattr(payload.inputs, "apply_change", saved.append)
    monkeypatch.setattr(payload.inputs, "ev_consumers", lambda: [{"id": "ev"}])
    monkeypatch.setattr(payload, "cockpit_page", lambda message=None: {"title": "x"})

    def write(body, **headers):
        return _ask(web_server, "POST", "/api/input", json.dumps(body), **headers)

    good = {"kind": "limit", "ev": "ev", "value": 80}
    assert write(good)[0] == 403
    assert write(good, X_Earnie_Web="1", Host="evil.example.com")[0] == 403
    for bad in (
        [], {"kind": "limit", "ev": "other", "value": 80}, {"kind": "limit", "ev": "ev", "value": 101},
        {"kind": "limit", "ev": "ev", "value": True}, {"kind": "ready", "ev": "ev", "value": "25:00"},
        {"kind": "charge_now", "ev": "ev", "on": "ja"}, {"kind": "new", "ev": "ev"},
        {"kind": "absence", "on": True, "until": "morgen"},
    ):
        status, answer = write(bad, X_Earnie_Web="1")
        assert status == 422 and json.loads(answer)["error"], bad
    assert write({**good, "x": "y" * server.MAX_BODY_BYTES}, X_Earnie_Web="1")[0] == 413
    assert saved == []
    assert write(good, X_Earnie_Web="1") == (200, b'{"title":"x"}')
    assert len(saved) == 1


def test_charts_are_built_once_until_something_changes(web_server, monkeypatch):
    from ui.web import payload

    built, key = [], ["a"]
    monkeypatch.setattr(payload, "charts_key", lambda params: (key[0], tuple(params.items())))
    monkeypatch.setattr(payload, "monitor_charts", lambda params: built.append(params) or {"n": len(built)})
    assert [_ask(web_server, "GET", "/api/monitor/charts")[1] for _ in range(2)] == [b'{"n":1}'] * 2
    key[0] = "b"
    assert _ask(web_server, "GET", "/api/monitor/charts")[1] == b'{"n":2}'
    assert _ask(web_server, "GET", "/api/monitor/charts?go=back")[1] == b'{"n":3}'


def test_a_broken_page_answers_500_without_details(web_server, monkeypatch):
    from ui.web import payload

    def broken():
        raise KeyError("secret")

    monkeypatch.setattr(payload, "monitor_live", broken)
    status, body = _ask(web_server, "GET", "/api/monitor/live")
    assert status == 500 and b"secret" not in body
