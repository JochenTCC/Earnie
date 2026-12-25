"""Pool filter: what the smarthome's remaining-hours counter holds (Hausprofil form)."""
from __future__ import annotations

import json
import os
from pathlib import Path

from streamlit.testing.v1 import AppTest

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 30.0
_LABEL = "Restlaufzeit-Zähler enthält die festen Filterläufe"


def _house_path() -> Path:
    return Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])


def _add_pool_filter() -> None:
    house = json.loads(_house_path().read_text(encoding="utf-8"))
    house["profiles"][0]["annual_kwh"] = 10000.0
    house["profiles"][0].setdefault("consumers", []).append(
        {
            "id": "pool_filter",
            "label": "Pool-Filter",
            "type": "generic",
            "nominal_power_kw": 0.18,
            "use_profile_csv": False,
            "schedule": {
                "runs_per_week": 7,
                "duration_h": 4.0,
                "start_hour": 11,
                "start_shift_h": 0.0,
            },
            "daily_target_source": "loxone_remaining_hours",
            "signal_type": "binary",
            "min_on_quarterhours": 2,
            "filter_schedule": {
                "enabled": True,
                "config_fallback": {"native_start_hour": 11, "native_duration_hours": 4.0},
            },
        }
    )
    _house_path().write_text(json.dumps(house, indent=2), encoding="utf-8")


def _stored_schedule() -> dict:
    house = json.loads(_house_path().read_text(encoding="utf-8"))
    return next(c for c in house["profiles"][0]["consumers"] if c["id"] == "pool_filter")[
        "filter_schedule"
    ]


def _open() -> AppTest:
    at = AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception
    return at


def _boxes(at: AppTest) -> list:
    return [c for c in at.checkbox if c.label == _LABEL]


def test_switch_is_stored_and_survives_reopening():
    _add_pool_filter()
    at = _open()
    (box,) = _boxes(at)
    assert box.value is True
    assert "counter_includes_native" not in _stored_schedule()

    box.uncheck().run(timeout=_TIMEOUT_S)
    assert not at.exception
    stored = _stored_schedule()
    assert stored["counter_includes_native"] is False
    assert stored["config_fallback"] == {"native_start_hour": 11, "native_duration_hours": 4.0}

    again = _open()
    (box,) = _boxes(again)
    assert box.value is False
    assert _stored_schedule()["counter_includes_native"] is False


def test_other_consumers_have_no_switch():
    assert _boxes(_open()) == []


def test_switch_and_a_changed_window_are_both_stored():
    _add_pool_filter()
    at = _open()
    (box,) = _boxes(at)
    box.uncheck().run(timeout=_TIMEOUT_S)
    (duration,) = [n for n in at.number_input if "filter_duration_" in str(n.key)]
    duration.set_value(3.0).run(timeout=_TIMEOUT_S)
    assert not at.exception
    stored = _stored_schedule()
    assert stored["counter_includes_native"] is False
    assert stored["config_fallback"]["native_duration_hours"] == 3.0
