"""AppTest of the Cockpit demo mode (P7): both pages without a backend, inputs only in the session.

Every backend read the pages use outside demo mode raises here, so a page that still reached
one would fail. The inputs file and the house profile must stay untouched.
"""
from __future__ import annotations

import json
from datetime import time
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store import cockpit_inputs as store
from runtime_store.persist_paths import resolve_house_profiles_json_path
from ui import cockpit_demo as demo

_SCRIPTS = Path(__file__).parent / "scripts"
_EV = "familienauto"


def _no_backend(*_args, **_kwargs):
    raise AssertionError("Demo-Modus darf kein Backend lesen")


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setenv(demo.ENV, "1")
    inputs_file = tmp_path / store.FILENAME
    monkeypatch.setattr(store, "_path", lambda: str(inputs_file))
    for target in (
        "integrations.ehal_live.read_live_power_kw",
        "integrations.ehal_live.read_ess_soc",
        "integrations.ehal_live.read_ess_soc_by_id",
        "integrations.ehal_live.read_generic_value",
        "runtime_store.live_display_loader.load_live_display_snapshot",
        "ui.ledger_kpi.load_ledger_kpi",
        "optimizer.absent_mode.resolve_absent_status",
        "house_config.ev_week_plan.save_day_plan",
        "runtime_store.cockpit_inputs.save_state",
    ):
        monkeypatch.setattr(target, _no_backend)
    house = Path(resolve_house_profiles_json_path())
    return {"inputs": inputs_file, "house": house, "house_bytes": house.read_bytes()}


def _untouched(files) -> None:
    assert not files["inputs"].exists()
    assert files["house"].read_bytes() == files["house_bytes"]


def _texts(at: AppTest) -> str:
    return "\n".join(
        [m.value for m in at.markdown] + [c.value for c in at.caption] + [i.value for i in at.info]
    )


def _cockpit() -> AppTest:
    return AppTest.from_file(str(_SCRIPTS / "run_page_home.py")).run(timeout=30)


def test_cockpit_shows_the_example_house(files):
    at = _cockpit()
    assert not at.exception, at.exception
    text = _texts(at)
    assert "Beispielhaus" in text and "17:30" in text
    assert "Die Batterie versorgt gerade das Haus" in text
    assert "**🚗 Familienauto** · angeschlossen · 35 % · ca. 110 km" in text
    assert "**🔋 Batterie** · 64 % ▼ versorgt das Haus" in text
    assert [m.value for m in at.metric] == ["312,00 €"]
    assert not at.get("page_link"), "keine Links zu Monitor oder Startseite im Demo-Modus"
    _untouched(files)


def test_cockpit_inputs_stay_in_the_session(files):
    at = _cockpit()
    at.time_input(key=f"cockpit_input::{_EV}::ready").set_value(time(6, 0)).run(timeout=30)
    assert not at.exception, at.exception
    assert "im Cockpit geändert" in _texts(at)
    assert at.time_input(key=f"cockpit_input::{_EV}::ready").value == time(6, 0)

    at.toggle(key="cockpit_input::absent").set_value(True).run(timeout=30)
    assert not at.exception, at.exception
    assert "Du bist abwesend" in _texts(at)
    _untouched(files)


def test_week_plan_stays_in_the_session(files):
    at = _cockpit()
    key = f"cockpit_week::{_EV}::weekday::ready"
    at.selectbox(key=key).set_value(5).run(timeout=30)
    assert not at.exception, at.exception
    assert at.selectbox(key=key).value == 5
    assert at.session_state["cockpit_demo::evs"][0]["charging_schedule"]["weekday"]["ready_by_hour"] == 5
    _untouched(files)


def test_mein_tag_moves_the_ready_marker(files):
    at = AppTest.from_file(str(_SCRIPTS / "run_page_home_day.py")).run(timeout=30)
    assert not at.exception, at.exception
    assert "Beispielhaus" in _texts(at)
    assert len(at.get("plotly_chart")) == 1
    at.time_input(key=f"cockpit_input::{_EV}::ready").set_value(time(6, 0)).run(timeout=30)
    assert not at.exception, at.exception
    spec = json.loads(at.get("plotly_chart")[0].proto.spec)
    labels = [a.get("text", "") for a in spec["layout"].get("annotations", [])]
    assert any(label.startswith("⏰ 6:00") for label in labels), labels
    _untouched(files)
