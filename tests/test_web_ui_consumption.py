"""Card „Verbrauchsdaten“ of the web UI: without the Scenario Explorer it is the only way to them."""
from __future__ import annotations

import json
import threading

import pytest

from runtime_store.optimize_request import OptimizeRequestError
from scripts import generate_consumption_baseline as script
from ui import cons_data_refresh
from ui.web import consumption


@pytest.fixture
def state(monkeypatch, tmp_path):
    """A planned house without consumption data; the calls of the process and the daemon are recorded."""
    path = tmp_path / "cons_data.csv"
    calls: list[str] = []
    monkeypatch.setattr(consumption, "_populated", None)
    monkeypatch.setattr(consumption.setup_readiness, "is_planning_ready", lambda: True)
    monkeypatch.setattr(consumption, "is_shadow_mode", lambda: False)
    monkeypatch.setattr(consumption.cons_data_store, "get_output_path", lambda: str(path))
    monkeypatch.setattr(consumption.cons_data_store, "cons_data_consumer_match_reason", lambda: None)
    monkeypatch.setattr(consumption.cons_data_refresh, "baseload_floor_text", lambda: None)
    monkeypatch.setattr(consumption, "run_script", lambda module, *_args, **_kwargs: calls.append(module))
    monkeypatch.setattr(consumption, "request_optimize", lambda: calls.append("run"))
    return path, calls


def _fill(path) -> None:
    path.write_text("timestamp;total_kw;baseload_kw;pv_kw;source\n2026-01-01 00:00:00;1;1;0;synthetic\n", encoding="utf-8")


def test_missing_data_stand_on_every_page_until_they_are_there(state):
    path, _calls = state
    assert consumption.notice()[0] == "warning" and "Optimierer-Dienst" in consumption.notice()[1]
    path.write_text("timestamp;total_kw;baseload_kw;pv_kw;source\n", encoding="utf-8")  # as bootstrap creates it
    assert consumption.section()["problem"] == consumption.MISSING
    _fill(path)
    assert consumption.notice() is None
    assert consumption.section()["state"]


def test_a_changed_house_profile_makes_them_outdated(state, monkeypatch):
    _fill(state[0])
    monkeypatch.setattr(consumption.cons_data_store, "cons_data_consumer_match_reason", lambda: "profile_mismatch")
    assert "veraltet" in consumption.section()["problem"]


def test_nothing_is_shown_or_generated_before_there_is_a_house(state, monkeypatch):
    monkeypatch.setattr(consumption.setup_readiness, "is_planning_ready", lambda: False)
    assert consumption.section() is None and consumption.notice() is None
    with pytest.raises(ValueError, match="Einrichtung"):
        consumption.generate(b"")
    assert state[1] == []


def test_generating_runs_in_its_own_process_and_then_plans(state, monkeypatch):
    assert "plant jetzt" in consumption.generate(b"")["message"]
    assert state[1] == ["scripts.generate_consumption_baseline", "run"]

    def busy():
        raise OptimizeRequestError("läuft schon")

    monkeypatch.setattr(consumption, "request_optimize", busy)
    assert "nächsten Takt (läuft schon)" in consumption.generate(b"")["message"]


def test_a_second_click_is_refused_and_a_failure_releases_the_lock(state, monkeypatch):
    started, go_on = threading.Event(), threading.Event()

    def slow(*_args, **_kwargs):
        started.set()
        go_on.wait(10)
        raise ValueError("kein Netz")

    monkeypatch.setattr(consumption, "run_script", slow)
    errors: list[str] = []

    def first():
        try:
            consumption.generate(b"")
        except ValueError as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=first)
    thread.start()
    assert started.wait(10)
    assert consumption.section()["running"]
    with pytest.raises(ValueError, match="gerade erzeugt"):
        consumption.generate(b"")
    go_on.set()
    thread.join(10)
    assert errors == ["kein Netz"] and not consumption.section()["running"]


@pytest.mark.parametrize(("failure", "answer"), [
    (None, {"done": True}),
    (RuntimeError("API nicht erreichbar"), {"error": "Generierung fehlgeschlagen: API nicht erreichbar"}),
])
def test_script_answers_with_one_line(monkeypatch, capsys, failure, answer):
    def regenerate():
        if failure:
            raise failure

    monkeypatch.setattr("ui.frontend.select_web", lambda: None)
    monkeypatch.setattr("runtime_store.dotenv_loader.load_app_dotenv", lambda **_kwargs: None)
    monkeypatch.setattr(cons_data_refresh, "regenerate_consumption_baseline", regenerate)
    assert script.main() == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == answer
