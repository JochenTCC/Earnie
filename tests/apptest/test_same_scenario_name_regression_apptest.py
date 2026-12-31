"""Scenarios with the same name are told apart in the detail view of the Szenario-Explorer."""
from __future__ import annotations

from datetime import date

import pandas as pd
from streamlit.testing.v1 import AppTest

_DAY = "2026-06-24"


def _deviation_list_app():
    import streamlit as st

    import ui.backtesting  # noqa: F401
    from ui.backtesting_deviation_list import render_deviation_list

    render_deviation_list(
        st.session_state["_meta"],
        st.session_state["_labels"],
        log_dir=st.session_state["_log_dir"],
        hourly_df=st.session_state["_hourly"],
    )


def _run(tmp_path, labels: dict[str, str]) -> AppTest:
    from simulation.engine import window_anchor_for_date

    ids = list(labels)
    at = AppTest.from_function(_deviation_list_app, default_timeout=60)
    at.session_state["_labels"] = labels
    at.session_state["_meta"] = {
        "scenario_ids": ids,
        "labels": labels,
        "period": {
            "start": _DAY,
            "end": _DAY,
            "backtesting_year": 2026,
            "window_anchors": {_DAY: window_anchor_for_date(date(2026, 6, 24)).isoformat()},
        },
    }
    at.session_state["_hourly"] = pd.DataFrame(
        {"ts": pd.date_range(_DAY, periods=24, freq="h"), "scenario_id": [ids[0]] * 24}
    )
    at.session_state["_log_dir"] = str(tmp_path)
    at.run()
    assert not at.exception
    return at


def _scenario_radio(at: AppTest):
    return next(radio for radio in at.radio if radio.label == "Szenario")


def test_same_name_shows_the_id_in_the_selection_and_the_header(tmp_path):
    at = _run(tmp_path, {"a1": "Gleicher Name", "b1": "Gleicher Name", "c1": "Anderer Name"})
    radio = _scenario_radio(at)
    assert list(radio.options) == ["Gleicher Name (a1)", "Gleicher Name (b1)", "Anderer Name"]
    radio.set_value("b1").run()
    assert not at.exception
    assert any("**Szenario:** Gleicher Name (b1)" in block.value for block in at.markdown)


def test_different_names_stay_without_the_id(tmp_path):
    at = _run(tmp_path, {"a1": "Eins", "b1": "Zwei"})
    assert list(_scenario_radio(at).options) == ["Eins", "Zwei"]
