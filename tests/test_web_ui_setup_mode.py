"""Web UI while the configuration cannot be used: migration and configuration error."""
from __future__ import annotations

import gzip
import http.client
import json
import os
import shutil
import subprocess
import sys
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

from runtime_store.migration.planner import plan_migration
from runtime_store.persist_paths import clear_sidecar_path_cache
from scripts import run_web
from ui import streamlit_server
from ui.web import config_error, migration, pack, restart, setup_mode, shell
from ui.web.server import WRITE_HEADER

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "migration"


def _env(folder: Path) -> dict[str, str]:
    sidecars = ("components", "tariffs", "house_profiles", "backtesting_scenarios", "deviation_rules", "grid_fees")
    return {
        "EARNIE_CONFIG_PATH": str(folder / "config.json"),
        "EARNIE_RUNTIME_PATH": str(folder.parent / "runtime"),
        **{f"EARNIE_{name.upper()}_PATH": str(folder / f"{name}.json") for name in sidecars},
    }


@pytest.fixture
def old_config(tmp_path, monkeypatch):
    """A config of data model 4 with two choices and two numbers to answer."""
    folder = tmp_path / "config"
    shutil.copytree(FIXTURES / "v4_pre_tariff_track", folder)
    for name, value in _env(folder).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(setup_mode, "_restored", None)
    clear_sidecar_path_cache()
    yield folder
    clear_sidecar_path_cache()


@pytest.fixture
def restarts(monkeypatch):
    calls: list = []
    for module in (migration, config_error, pack):
        monkeypatch.setattr(module, "restart_soon", lambda: calls.append(1))
    return calls


def _answers(shown: dict) -> dict:
    return {q["id"]: q["choices"][0] if q["kind"] == "choice" else q["suggestion"] for q in shown["questions"]}


def _run(shown: dict, answers: dict) -> dict:
    return migration.run(json.dumps({"plan": shown["plan"], "answers": answers}).encode())


def test_migration_shows_the_plan_runs_it_and_restarts(old_config, restarts):
    shown = migration.page()
    assert shown["can_run"] and shown["blocked"] is None and shown["steps"] and shown["diffs"] and shown["todos"]
    assert {q["kind"] for q in shown["questions"]} == {"choice", "number"}
    report = _run(shown, _answers(shown))
    assert restarts == [1] and report["restart_error"] is None
    assert report["steps"] and report["todos"] and (Path(report["backup"]) / "manifest.json").is_file()
    assert plan_migration(old_config).pending_step_ids == ()
    with pytest.raises(ValueError, match="hat sich geändert"):  # the same click in another window
        _run(shown, _answers(shown))
    assert restarts == [1]


def test_report_is_shown_even_when_the_restart_is_refused(old_config, monkeypatch):
    def refuse():
        raise ValueError("noch offen")

    monkeypatch.setattr(migration, "restart_soon", refuse)
    shown = migration.page()
    assert _run(shown, _answers(shown))["restart_error"] == "noch offen"


@pytest.mark.parametrize("wrong", ["Unsinn", -1, True, [], float("nan")])
def test_a_wrong_answer_changes_nothing(old_config, restarts, wrong):
    before = {path.name: path.read_bytes() for path in old_config.glob("*.json")}
    shown = migration.page()
    for question in shown["questions"]:
        with pytest.raises(ValueError, match="Ungültige Antwort"):
            _run(shown, {**_answers(shown), question["id"]: wrong})
        with pytest.raises(ValueError, match="Fehlende Antworten"):
            _run(shown, {**_answers(shown), question["id"]: None})
    with pytest.raises(ValueError, match="Unbekannte Fragen: x"):
        _run(shown, {**_answers(shown), "x": 1})
    assert {path.name: path.read_bytes() for path in old_config.glob("*.json")} == before and restarts == []


def test_blocked_plan_cannot_run(old_config, restarts):
    shutil.rmtree(old_config)
    shutil.copytree(FIXTURES / "v3_last", old_config)
    shown = migration.page()
    assert shown["blockers"] and shown["blocked"] and not shown["can_run"]
    with pytest.raises(ValueError, match="blockiert"):
        _run(shown, {})
    assert restarts == []


@contextmanager
def _serving(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def ask(method: str, path: str, body: bytes = b"", *, header: bool = True):
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
        connection.request(method, path, body, {WRITE_HEADER: "1"} if header else {})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response.status, gzip.decompress(data) if response.getheader("Content-Encoding") == "gzip" else data

    try:
        yield ask
    finally:
        server.shutdown()
        server.server_close()


def test_only_the_migration_page_answers(old_config, restarts):
    with _serving(migration.create_server(0, host="127.0.0.1")) as ask:
        assert ask("GET", "/")[0] == 200  # health check of the container
        status, meta = ask("GET", "/api/meta")
        assert status == 200 and json.loads(meta)["pages"] == ["migration"] == [json.loads(meta)["start_page"]]
        shown = json.loads(ask("GET", "/api/migration/page")[1])
        for method, path in (("GET", "/api/cockpit/live"), ("POST", "/api/input"), ("POST", "/api/backup/import")):
            assert ask(method, path)[0] == 503
        body = json.dumps({"plan": shown["plan"], "answers": _answers(shown)}).encode()
        assert ask("POST", "/api/migration/run", body, header=False)[0] == 403
        assert restarts == []
        assert ask("POST", "/api/migration/run", body)[0] == 200
    assert restarts == [1]


def test_config_error_page_says_why_and_takes_a_pack(old_config, restarts, monkeypatch):
    monkeypatch.setattr(pack, "run_script", lambda *_a, **_k: {"written": ["config.json"]})
    with _serving(config_error.create_server(0, "Tarif x fehlt", host="127.0.0.1")) as ask:
        shown = json.loads(ask("GET", "/api/config_error/page")[1])
        assert shown["error"] == "Die Konfiguration kann nicht geladen werden: Tarif x fehlt"
        assert ask("GET", "/api/backup/config.zip")[1].startswith(b"PK")
        assert ask("POST", "/api/restart", header=False)[0] == 403 and restarts == []
        assert ask("POST", "/api/restart")[0] == 200 and restarts == [1]
        assert "Importiert: 1" in json.loads(ask("POST", "/api/backup/import", b"zip")[1])["message"]
    assert restarts == [1, 1]


def test_undone_migration_is_reported_in_every_window(old_config, monkeypatch):
    pending = ["zurückgesetzt"]
    for module in (setup_mode, shell.config_write):
        monkeypatch.setattr(module, "consume_restore_notice", lambda: pending.pop() if pending else None)
    assert [migration.page()["restored"] for _window in range(2)] == ["zurückgesetzt"] * 2
    pending.append("zurückgesetzt")
    monkeypatch.setattr(shell, "_restored", None)
    monkeypatch.setattr(shell, "_drift_text", lambda: None)
    monkeypatch.setattr(shell.consumption, "notice", lambda: None)
    for _window in range(2):
        assert {"kind": "warning", "text": "zurückgesetzt"} in shell.notices()


# --- start -----------------------------------------------------------------------------------


def test_restart_goes_to_the_migration_page_only_with_the_web_starter(monkeypatch):
    monkeypatch.setattr(restart, "plan_for_active_config", lambda: None)
    monkeypatch.setattr(restart, "migration_blocks_normal_startup", lambda _plan: True)
    monkeypatch.setattr(restart, "daemon_refuse_message", lambda _plan: "offen")
    monkeypatch.setenv(run_web.UI_ENV, "web")
    restart.check_restart()
    monkeypatch.setenv(run_web.UI_ENV, "")
    with pytest.raises(ValueError, match="offen"):
        restart.check_restart()


def test_port_without_a_configuration_is_the_one_of_the_last_start(old_config, monkeypatch):
    monkeypatch.delenv("EARNIE_UI_STREAMLIT_PORT", raising=False)
    assert streamlit_server.setup_port() == 8501
    streamlit_server.store_served_port(8600)
    assert streamlit_server.setup_port() == 8600
    monkeypatch.setenv("EARNIE_UI_STREAMLIT_PORT", "8700")
    assert streamlit_server.setup_port() == 8700


_START = """
import sys
from ui import frontend
frontend.select_web()
from scripts import run_web
problem = run_web._problem()
from ui.web import config_error, migration
page = migration.page() if problem[0] == "migration" else config_error.page(problem[1])
print(problem[0], bool(page), [name for name in ("config", "streamlit", "plotly") if name in sys.modules])
"""


def _start(folder: Path) -> str:
    done = subprocess.run(
        [sys.executable, "-c", _START], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        env={**os.environ, **_env(folder), "PYTHONUTF8": "1"},
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.strip().splitlines()[-1]


def test_start_picks_the_page_and_loads_no_configuration(old_config):
    assert _start(old_config) == "migration True []"
    (old_config / "tariffs.json").write_text("{kaputt", encoding="utf-8")
    assert _start(old_config) == "error True []"


def test_shadow_without_client_stops_the_start(old_config, monkeypatch):
    monkeypatch.setattr("runtime_store.shadow.hooks.shadow_migration_mode_refusal", lambda _plan: "kein Client")
    with pytest.raises(SystemExit):
        run_web._problem()


def test_web_ui_listens_before_the_wait_for_the_smart_home():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert source.index("    start_configured_web_ui()") < source.index("    prepare_loxone_push_inbox_for_startup(")
