"""CONF-2 (review December 2026): a device named "Pool-Filter" is saved as a complete filter.

A device called "Pool-Filter" got the reserved id ``pool_filter`` without the fields of a
filter. The migration gate then found ``dm4.pool_filter`` pending and the optimizer did not
start any more.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store.migration.steps import pool_filter as pool_filter_step

_HOUSE_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 60.0


def _doc() -> dict:
    return json.loads(Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"]).read_text(encoding="utf-8"))


def _consumers() -> list[dict]:
    return _doc()["profiles"][0]["consumers"]


def _run(at: AppTest) -> AppTest:
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    return at


def _widget(elements, part: str, index: int):
    pattern = re.compile(rf"hc_g\d+_{part}_{index}$")
    return next(w for w in elements if w.key and pattern.search(w.key))


@pytest.fixture
def form() -> tuple[AppTest, int]:
    """The form with a new generic consumer; its row index."""
    path = Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])
    doc = _doc()
    doc["profiles"][0]["annual_kwh"] = 200000.0
    path.write_text(json.dumps(doc), encoding="utf-8")
    from house_config.profiles_store import clear_house_profiles_doc_cache

    clear_house_profiles_doc_cache()
    at = _run(AppTest.from_file(str(_HOUSE_SCRIPT), default_timeout=_TIMEOUT_S))
    index = len(_consumers())
    next(b for b in at.button if b.label == "Verbraucher hinzufügen").click()
    return _run(at), index


@pytest.mark.parametrize("label", ["Pool-Filter", "Pool Filter"])
def test_the_name_makes_a_complete_filter(form, label):
    at, index = form
    _widget(at.text_input, "label", index).set_value(label)
    _run(at)
    saved = _consumers()[-1]
    assert saved["label"] == label
    assert saved["id"] == "pool_filter"
    assert saved["daily_target_source"] == "loxone_remaining_hours"
    assert saved["filter_schedule"]["enabled"] is True
    assert "earnie_role" not in saved
    assert not pool_filter_step.detect({"house_profiles.json": _doc()})
    from ui.flash import _SESSION_KEY

    assert "Laufzeit aus der Poolsteuerung" in str(at.session_state[_SESSION_KEY])
    before = _doc()
    _run(at)
    assert _doc() == before, "the next run leaves the filter as it is"
