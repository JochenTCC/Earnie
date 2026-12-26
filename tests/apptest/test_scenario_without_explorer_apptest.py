"""Szenarienkonfigurator without the Szenario-Explorer (``EARNIE_UI_MODES``, always so in the web UI)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.apptest.helpers import open_scenario, scenario_row_labels

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_scenario_editor.py"
_TIMEOUT_S = 30.0
_FIXED_LABEL = "Fixture 5 kWh fixe Einspeise"


@pytest.fixture(autouse=True)
def _no_explorer(monkeypatch):
    monkeypatch.setenv("EARNIE_UI_MODES", "sunset2sunset,live_environment")
    monkeypatch.setenv("EARNIE_USAGE_PING", "off")


def _path() -> Path:
    return Path(os.environ["EARNIE_BACKTESTING_SCENARIOS_PATH"])


def _session() -> AppTest:
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    return at


def _texts(at: AppTest) -> str:
    return " ".join(str(e.value) for kind in ("caption", "info", "markdown", "subheader") for e in at.get(kind))


def test_only_the_live_scenario_shows_no_overview_and_no_word_about_the_explorer():
    doc = json.loads(_path().read_text(encoding="utf-8"))
    doc["scenarios"] = [s for s in doc["scenarios"] if s["id"] == "live"]
    _path().write_text(json.dumps(doc), encoding="utf-8")
    before = _path().read_bytes()
    at = _session()
    assert scenario_row_labels(at) == []
    assert "Explorer" not in _texts(at)
    assert "Ist-Szenario" in _texts(at)
    assert "weiteren Szenario" not in _texts(at)  # there is no way to add one
    assert _path().read_bytes() == before


def test_other_scenarios_can_be_opened_and_removed_but_not_added():
    at = _session()
    labels = scenario_row_labels(at)
    assert labels[0] == "Live" and _FIXED_LABEL in labels
    keys = {str(button.key) for button in at.button}
    assert not keys & {"scenario_duplicate", "scenario_new_empty"}
    assert not [box for box in at.checkbox if str(box.key).startswith("scenario_active__")]
    open_scenario(at, _FIXED_LABEL)
    assert not at.exception
    at.button(key="scenario_delete").click().run(timeout=_TIMEOUT_S)
    at.button(key="scenario_delete_confirm_yes").click().run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert _FIXED_LABEL not in scenario_row_labels(at)
    assert _FIXED_LABEL not in _path().read_text(encoding="utf-8")
