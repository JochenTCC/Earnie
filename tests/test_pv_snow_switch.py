"""PV snow switch (``docs/dev/pv-snow-switch.md``)."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from data import live_consumption, live_planning_matrix, pv_snow
from runtime_store import pv_snow_state

TZ = ZoneInfo("Europe/Vienna")
NOW = datetime(2026, 11, 28, 10, 0, tzinfo=TZ)
QH = timedelta(minutes=15)
INV = "inv.inv_a.sens_inv_power_pv"
PV_WEST = "pv.roof_west.sens_pv_production_active"
PV_EAST = "pv.roof_east.sens_pv_production_active"

PV_SYSTEMS = [
    {"id": "roof_east", "label": "Ost", "pv_kwp": 6.0, "inverter_id": "inv_a"},
    {"id": "roof_west", "label": "West", "pv_kwp": 4.0, "inverter_id": "inv_a"},
]
RAW = {"roof_east": 1.0, "roof_west": 3.0}


@pytest.fixture
def state_file(tmp_path, monkeypatch):
    path = tmp_path / pv_snow_state.FILENAME
    monkeypatch.setattr(pv_snow_state, "_path", lambda: str(path))
    return path


@pytest.fixture
def daemon_env(state_file, monkeypatch):
    """Clock, timezone, PV systems and live reads for ``run_daemon_check``."""
    clock = {"now": NOW}
    live = {"scoped": {INV: 1000.0}}
    monkeypatch.setattr(
        "runtime_store.planning_clock.planning_now", lambda tz=None: clock["now"]
    )
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    monkeypatch.setattr("config.get_planning_pv_systems", lambda: list(PV_SYSTEMS))
    monkeypatch.setattr(
        "integrations.ehal_live.collect_scoped_pv_live_w", lambda: live["scoped"]
    )
    return clock, live


def _active(planes=("roof_east", "roof_west"), until=None, now=NOW):
    return pv_snow_state.activate(
        pv_snow_state.empty_state(),
        list(planes),
        now=now,
        until=until or pv_snow_state.default_until(now),
        set_by="test",
    )


def _matrix_row(raw=RAW):
    return [{"expected_p_pv": 0.0, "expected_p_pv_by_system_raw": dict(raw)}]


# --- state -----------------------------------------------------------------


def test_default_until_is_next_day_noon():
    assert pv_snow_state.default_until(NOW) == datetime(2026, 11, 29, 12, 0, tzinfo=TZ)


def test_activate_needs_future_end_within_three_days():
    with pytest.raises(ValueError, match="Zukunft"):
        _active(until=NOW)
    with pytest.raises(ValueError, match="3 Tage"):
        _active(until=NOW + timedelta(days=3, minutes=1))
    with pytest.raises(ValueError, match="keine PV-Fläche"):
        _active(planes=())


def test_entry_without_until_is_a_load_error(state_file):
    entry = {"factor": 0.0, "since": NOW.isoformat(), "good_cycles": 0,
             "last_counted_slot": None}
    state_file.write_text(
        json.dumps({"planes": {"roof_west": entry}, "history": []}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="until"):
        pv_snow_state.load_state()


def test_file_of_first_build_without_last_counted_slot_loads(state_file):
    """Re-review N2: an active switch from the first build survives the update."""
    entry = {"factor": 0.0, "since": NOW.isoformat(),
             "until": (NOW + timedelta(hours=5)).isoformat(), "set_by": "ui",
             "good_cycles": 2}
    state_file.write_text(
        json.dumps({"planes": {"roof_west": entry}, "history": []}), encoding="utf-8"
    )
    state = pv_snow_state.load_state()
    assert state["planes"]["roof_west"]["last_counted_slot"] is None
    assert state["planes"]["roof_west"]["good_cycles"] == 2
    assert pv_snow_state.active_factors(state, now=NOW) == {"roof_west": 0.0}
    # Next judged quarter-hour counts on from there: West = 2.5 − 1.0 (East) = 1.5 kW of
    # 3.0 kW = 50 % → third good quarter-hour → released.
    result = pv_snow.evaluate_release(
        state, now=NOW, pv_systems=PV_SYSTEMS, raw_slot0_kw=RAW,
        scoped_live_w={INV: 2500.0},
    )
    assert result.released == [("roof_west", "measured_share")]


def test_entry_without_good_cycles_is_still_a_load_error(state_file):
    entry = {"factor": 0.0, "since": NOW.isoformat(),
             "until": (NOW + timedelta(hours=5)).isoformat()}
    state_file.write_text(
        json.dumps({"planes": {"roof_west": entry}, "history": []}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="good_cycles"):
        pv_snow_state.load_state()


def test_invalid_json_is_a_value_error(state_file):
    state_file.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="kein gültiges JSON"):
        pv_snow_state.load_state()


def test_missing_file_is_empty_state(state_file):
    assert pv_snow_state.load_state() == pv_snow_state.empty_state()


def test_save_is_atomic_and_roundtrips(state_file, monkeypatch):
    """Review 2: temp file + replace (``write_json_atomic``), no plain overwrite."""
    from runtime_store.migration import io_util

    calls = []
    real = io_util.write_json_atomic
    monkeypatch.setattr(
        io_util, "write_json_atomic", lambda path, doc: (calls.append(path), real(path, doc))
    )
    state = _active()
    pv_snow_state.save_state(state)
    assert [str(p) for p in calls] == [str(state_file)]
    assert pv_snow_state.load_state() == state
    assert [p.name for p in state_file.parent.iterdir()] == [state_file.name]


# --- forecast scaling ------------------------------------------------------


def test_apply_snow_factors_scales_only_marked_planes_in_all_slots():
    by_system = {"roof_east": [1.0, 2.0, 3.0], "roof_west": [2.0, 4.0, 1.0]}
    out = pv_snow.apply_snow_factors(by_system, {"roof_west": 0.0})
    assert out == {"roof_east": [1.0, 2.0, 3.0], "roof_west": [0.0, 0.0, 0.0]}
    assert by_system["roof_west"] == [2.0, 4.0, 1.0]


def test_apply_snow_factors_unknown_plane_fails_loud():
    with pytest.raises(ValueError, match="ohne PV-Prognose"):
        pv_snow.apply_snow_factors({"roof_east": [1.0]}, {"carport": 0.0})


def _patch_matrix_inputs(monkeypatch, by_system):
    from data import profile_manager, pv_forecast

    hours = len(next(iter(by_system.values())))
    monkeypatch.setattr(profile_manager, "_load_consumption_profile", lambda t: [0.4] * hours)
    monkeypatch.setattr(
        profile_manager, "_load_total_consumption_profile", lambda t: [0.5] * hours
    )
    monkeypatch.setattr(
        profile_manager, "_load_flexible_consumer_hourly_profiles", lambda t: {}
    )

    def _matrix(market, cons, pv, forecast_total_consumption=None, target_hours=None):
        return [
            {"hour": i, "expected_p_act": c, "expected_p_pv": p, "expected_flex_kw": {}}
            for i, (c, p) in enumerate(zip(cons, pv))
        ]

    monkeypatch.setattr(profile_manager, "_build_optimization_matrix", _matrix)
    monkeypatch.setattr(
        pv_forecast,
        "get_hourly_pv_forecast_by_system_for_hours",
        lambda t: {k: list(v) for k, v in by_system.items()},
    )
    monkeypatch.setattr("runtime_store.planning_clock.planning_now", lambda tz=None: NOW)
    monkeypatch.setattr("config.get_planning_timezone", lambda: "Europe/Vienna")
    return [NOW + timedelta(hours=i) for i in range(hours)]


def test_matrix_uses_scaled_forecast_and_slot0_stays_live(state_file, monkeypatch):
    by_system = {"roof_east": [0.5, 1.0, 1.5], "roof_west": [2.0, 3.0, 2.5]}
    hours = _patch_matrix_inputs(monkeypatch, by_system)
    pv_snow_state.save_state(_active(planes=["roof_west"]))

    matrix, _ = live_planning_matrix.assemble_live_planning_rows([], hours)

    assert [r["expected_p_pv"] for r in matrix] == [0.5, 1.0, 1.5]
    assert [r["expected_p_pv_by_system"]["roof_west"] for r in matrix] == [0.0] * 3
    assert matrix[0]["expected_p_pv_by_system_raw"] == {"roof_east": 0.5, "roof_west": 2.0}

    monkeypatch.setattr(live_consumption.config, "get_flexible_consumers", lambda: [])
    snapshot = {"baseload_kw": 0.3, "house_kw": 0.3, "flex_kw": {}, "pv_kw": 0.05}
    live = live_consumption.apply_live_snapshot_to_matrix(matrix, snapshot, hour_index=0)
    assert live[0]["expected_p_pv"] == 0.05
    assert [r["expected_p_pv"] for r in live[1:]] == [1.0, 1.5]


def test_matrix_unchanged_without_switch(state_file, monkeypatch):
    by_system = {"roof_east": [0.5, 1.0], "roof_west": [2.0, 3.0]}
    hours = _patch_matrix_inputs(monkeypatch, by_system)
    matrix, _ = live_planning_matrix.assemble_live_planning_rows([], hours)
    assert [r["expected_p_pv"] for r in matrix] == [2.5, 4.0]
    assert "expected_p_pv_by_system_raw" not in matrix[0]


def test_matrix_after_until_uses_raw_forecast(state_file, monkeypatch):
    by_system = {"roof_east": [0.5], "roof_west": [2.0]}
    hours = _patch_matrix_inputs(monkeypatch, by_system)
    pv_snow_state.save_state(_active(until=NOW + timedelta(minutes=30)))
    monkeypatch.setattr(
        "runtime_store.planning_clock.planning_now",
        lambda tz=None: NOW + timedelta(hours=1),
    )
    matrix, _ = live_planning_matrix.assemble_live_planning_rows([], hours)
    assert matrix[0]["expected_p_pv"] == 2.5


def test_matrix_with_broken_state_file_plans_unscaled_and_logs(
    state_file, monkeypatch, caplog
):
    """Review 1/2: a broken file must not abort the matrix (and with it the cycle)."""
    by_system = {"roof_east": [0.5], "roof_west": [2.0]}
    hours = _patch_matrix_inputs(monkeypatch, by_system)
    state_file.write_text("{broken", encoding="utf-8")
    with caplog.at_level(logging.ERROR, logger="data.live_planning_matrix"):
        matrix, _ = live_planning_matrix.assemble_live_planning_rows([], hours)
    assert matrix[0]["expected_p_pv"] == 2.5
    assert "Zustand nicht lesbar" in caplog.text


# --- release ---------------------------------------------------------------


def _cycle(state, *, raw=RAW, scoped, now=NOW, pv_systems=PV_SYSTEMS):
    return pv_snow.evaluate_release(
        state, now=now, pv_systems=pv_systems, raw_slot0_kw=raw, scoped_live_w=scoped
    )


def test_release_on_measured_share_inverter_group():
    state = _active()
    for i in range(pv_snow.RELEASE_QUARTER_HOURS - 1):
        result = _cycle(state, scoped={INV: 2500.0}, now=NOW + i * QH)
        state = result.state
        assert not result.released
        assert state["planes"]["roof_west"]["good_cycles"] == i + 1
    result = _cycle(
        state, scoped={INV: 2500.0}, now=NOW + (pv_snow.RELEASE_QUARTER_HOURS - 1) * QH
    )
    assert sorted(p for p, _ in result.released) == ["roof_east", "roof_west"]
    assert result.state["planes"] == {}
    assert {h["reason"] for h in result.state["history"]} == {"measured_share"}


def test_cycles_in_one_quarter_hour_count_once():
    """Review 3: extra daemon cycles (event / early start) do not shorten ~45 min."""
    state = _active()
    for minute in (0, 3, 7, 14):
        state = _cycle(state, scoped={INV: 2500.0}, now=NOW + timedelta(minutes=minute)).state
    assert state["planes"]["roof_west"]["good_cycles"] == 1
    state = _cycle(state, scoped={INV: 2500.0}, now=NOW + QH).state
    assert state["planes"]["roof_west"]["good_cycles"] == 2


def test_low_share_resets_and_dark_quarter_hours_do_not_count():
    state = _active()
    state = _cycle(state, scoped={INV: 2500.0}).state
    # Low sun: 0.2 kW expected < 0.1 kW/kWp × 10 kWp → not judgeable, no change.
    dark = _cycle(
        state, raw={"roof_east": 0.1, "roof_west": 0.1}, scoped={INV: 0.0}, now=NOW + QH
    )
    assert dark.groups[0].judgeable is False
    assert dark.state["planes"]["roof_west"]["good_cycles"] == 1
    low = _cycle(dark.state, scoped={INV: 100.0}, now=NOW + 2 * QH)
    assert low.state["planes"]["roof_west"]["good_cycles"] == 0
    assert not low.released


def test_unmarked_plane_on_same_inverter_is_subtracted():
    state = _active(planes=["roof_west"])
    # Inverter 1.2 kW = East as forecast + 0.2 kW West → 7 % share, no count.
    result = _cycle(state, scoped={INV: 1200.0})
    group = result.groups[0]
    assert group.planes == ["roof_west"]
    assert group.measured_kw == pytest.approx(0.2)
    assert result.state["planes"]["roof_west"]["good_cycles"] == 0


def test_per_plane_measurement_releases_that_plane_only():
    state = _active()
    scoped = {INV: 2000.0, PV_WEST: 2000.0, PV_EAST: 0.0}
    for i in range(pv_snow.RELEASE_QUARTER_HOURS):
        result = _cycle(state, scoped=scoped, now=NOW + i * QH)
        state = result.state
    assert result.released == [("roof_west", "measured_share")]
    assert list(state["planes"]) == ["roof_east"]


def test_missing_measurement_is_not_judgeable():
    state = _active()
    result = _cycle(state, scoped={})
    assert result.groups[0].measured_kw is None
    assert result.state["planes"]["roof_west"]["good_cycles"] == 0
    assert not result.released


def test_zero_kwp_plane_is_not_judgeable():
    """Review 1: kWp 0 made ``0 >= 0.1 * 0`` judgeable → ZeroDivisionError."""
    systems = [{"id": "roof_east", "label": "Ost", "pv_kwp": 0.0, "inverter_id": "inv_a"}]
    result = _cycle(
        _active(planes=["roof_east"]),
        raw={"roof_east": 0.0},
        scoped={INV: 0.0},
        pv_systems=systems,
    )
    assert result.groups[0].judgeable is False
    assert not result.released


def test_plane_without_inverter_and_missing_raw_are_not_judgeable():
    """Review 1: legacy single PV (id ``pv``, no inverter) and a missing raw series."""
    systems = [{"id": "pv", "label": "PV", "pv_kwp": 5.0}] + PV_SYSTEMS
    result = _cycle(
        _active(planes=["pv", "roof_west"]),
        raw={"roof_east": 1.0},
        scoped={INV: 2500.0},
        pv_systems=systems,
    )
    sources = {tuple(g.planes): g.source for g in result.groups}
    assert sources[("pv",)] == "kein Wechselrichter"
    assert sources[("roof_west",)].startswith("Rohprognose fehlt")
    assert all(g.measured_kw is None for g in result.groups)


def test_release_on_time_limit():
    state = _active(until=NOW + timedelta(hours=1))
    result = _cycle(state, scoped={INV: 0.0}, now=NOW + timedelta(hours=1))
    assert sorted(result.released) == [
        ("roof_east", "time_limit"),
        ("roof_west", "time_limit"),
    ]
    assert result.state["planes"] == {}


def test_removed_plane_is_released():
    result = _cycle(_active(planes=["carport"]), scoped={INV: 0.0})
    assert result.released == [("carport", "plane_removed")]


def test_manual_release():
    state = pv_snow_state.release(
        _active(), ["roof_east"], now=NOW, reason=pv_snow_state.REASON_MANUAL
    )
    assert list(state["planes"]) == ["roof_west"]
    assert state["history"][-1]["reason"] == "manual"


# --- daemon check ----------------------------------------------------------


def test_daemon_check_persists_and_logs(daemon_env):
    pv_snow_state.save_state(_active(planes=["roof_west"]))
    entry = pv_snow.run_daemon_check(_matrix_row())
    assert entry == {
        "planes": {"roof_west": 0.0},
        "until": {"roof_west": "2026-11-29T12:00:00+01:00"},
    }
    saved = pv_snow_state.load_state()["planes"]["roof_west"]
    assert saved["good_cycles"] == 0
    assert saved["last_counted_slot"] == NOW.isoformat()


def test_daemon_check_inactive_reads_nothing(state_file, monkeypatch):
    def _no_read():
        raise AssertionError("no live read while inactive")

    monkeypatch.setattr("integrations.ehal_live.collect_scoped_pv_live_w", _no_read)
    assert pv_snow.run_daemon_check([{}]) is None


@pytest.mark.parametrize(
    "breakage",
    ["broken_file", "live_read_raises", "no_raw_series", "legacy_plane", "zero_kwp"],
)
def test_daemon_check_never_raises(daemon_env, monkeypatch, state_file, caplog, breakage):
    """Review 1: no error of the switch may end ``_main_cycle`` before the writes."""
    clock, live = daemon_env
    matrix = _matrix_row()
    if breakage == "broken_file":
        state_file.write_text("{broken", encoding="utf-8")
    else:
        pv_snow_state.save_state(_active(planes=["roof_west"]))
    if breakage == "live_read_raises":
        def _boom():
            raise RuntimeError("Loxone weg")

        monkeypatch.setattr("integrations.ehal_live.collect_scoped_pv_live_w", _boom)
    if breakage == "no_raw_series":
        matrix = [{}]
    if breakage == "legacy_plane":
        monkeypatch.setattr(
            "config.get_planning_pv_systems",
            lambda: [{"id": "roof_west", "label": "PV", "pv_kwp": 5.0}],
        )
    if breakage == "zero_kwp":
        monkeypatch.setattr(
            "config.get_planning_pv_systems",
            lambda: [{"id": "roof_west", "label": "W", "pv_kwp": 0.0, "inverter_id": "inv_a"}],
        )
        matrix = _matrix_row({"roof_west": 0.0})
    with caplog.at_level(logging.WARNING):
        entry = pv_snow.run_daemon_check(matrix)
    if breakage in ("broken_file", "live_read_raises"):
        assert "error" in entry
        assert "Prüfung fehlgeschlagen" in caplog.text
    else:
        assert entry["planes"] == {"roof_west": 0.0}
        if breakage != "zero_kwp":  # 0 kWp: never judgeable, like a dark quarter-hour
            assert "nicht bewertbar" in caplog.text


def test_daemon_check_keeps_ui_click_during_live_read(daemon_env, monkeypatch):
    """Review 2: a UI release / activation between read and save must survive."""
    clock, live = daemon_env
    pv_snow_state.save_state(_active(planes=["roof_west"]))

    def _ui_clicks_meanwhile():
        state = pv_snow_state.load_state()
        state = pv_snow_state.release(
            state, ["roof_west"], now=NOW, reason=pv_snow_state.REASON_MANUAL
        )
        state = pv_snow_state.activate(
            state, ["roof_east"], now=NOW, until=NOW + timedelta(hours=5), set_by="ui"
        )
        pv_snow_state.save_state(state)
        return {INV: 2500.0}

    monkeypatch.setattr(
        "integrations.ehal_live.collect_scoped_pv_live_w", _ui_clicks_meanwhile
    )
    pv_snow.run_daemon_check(_matrix_row())
    saved = pv_snow_state.load_state()
    assert list(saved["planes"]) == ["roof_east"]
    assert saved["planes"]["roof_east"]["good_cycles"] == 0
    assert [h["reason"] for h in saved["history"]] == ["manual"]


def test_merge_keeps_daemon_counts_and_releases():
    base = _active()
    result = _cycle(base, scoped={INV: 2500.0}).state
    merged = pv_snow_state.merge_daemon_result(base, base, result)
    assert merged == result
    released = pv_snow_state.release(
        result, ["roof_east"], now=NOW, reason=pv_snow_state.REASON_TIME_LIMIT
    )
    merged = pv_snow_state.merge_daemon_result(base, base, released)
    assert list(merged["planes"]) == ["roof_west"]
    assert merged["history"][-1]["reason"] == "time_limit"


# --- panel -----------------------------------------------------------------


def test_plane_options_only_markable_and_unique():
    """Review 1/4: legacy / 0-kWp planes not offered; equal labels stay apart."""
    from ui.pv_snow_panel import plane_options

    systems = [
        {"id": "pv", "label": "PV", "pv_kwp": 5.0},
        {"id": "empty", "label": "Leer", "pv_kwp": 0.0, "inverter_id": "inv_a"},
        {"id": "a", "label": "Dach", "pv_kwp": 3.0, "inverter_id": "inv_a"},
        {"id": "b", "label": "Dach", "pv_kwp": 3.0, "inverter_id": "inv_a"},
        {"id": "c", "label": "Garage", "pv_kwp": 2.0, "inverter_id": "inv_a"},
    ]
    assert plane_options(systems) == {"a": "Dach (a)", "b": "Dach (b)", "c": "Garage"}


def test_panel_callbacks_write_state(state_file, monkeypatch):
    from ui import pv_snow_panel

    monkeypatch.setattr(pv_snow_panel, "_now", lambda: NOW)
    pv_snow_panel._on_activate(["roof_east", "roof_west"])
    state = pv_snow_state.load_state()
    assert sorted(state["planes"]) == ["roof_east", "roof_west"]
    assert state["planes"]["roof_west"]["until"] == "2026-11-29T12:00:00+01:00"
    pv_snow_panel._on_release(["roof_east"])
    state = pv_snow_state.load_state()
    assert list(state["planes"]) == ["roof_west"]
    assert state["history"][-1]["reason"] == "manual"


def _panel_app(monkeypatch, state_file):
    from streamlit.testing.v1 import AppTest

    from ui import pv_snow_panel

    monkeypatch.setattr("config.get_planning_pv_systems", lambda: list(PV_SYSTEMS))
    monkeypatch.setattr(pv_snow_panel, "_now", lambda: NOW)

    def _script():
        from ui.pv_snow_panel import render_pv_snow_panel

        render_pv_snow_panel()

    return AppTest.from_function(_script)


def test_panel_offers_further_planes_while_one_is_active(state_file, monkeypatch):
    """Review 4: with one plane active the other stays markable."""
    pv_snow_state.save_state(_active(planes=["roof_west"]))
    at = _panel_app(monkeypatch, state_file).run()
    assert not at.exception
    assert "West" in at.info[0].value
    assert at.multiselect[0].options == ["Ost"]
    at.multiselect[0].set_value(["Ost"]).run()
    at.button(key="pv_snow_activate_selected").click().run()
    assert sorted(pv_snow_state.load_state()["planes"]) == ["roof_east", "roof_west"]


def test_panel_with_broken_file_shows_error_and_reset(state_file, monkeypatch):
    """Review 2: an unreadable file is shown, not raised."""
    state_file.write_text("{broken", encoding="utf-8")
    at = _panel_app(monkeypatch, state_file).run()
    assert not at.exception
    assert "nicht lesbar" in at.error[0].value
    at.button(key="pv_snow_reset_broken").click().run()
    assert pv_snow_state.load_state() == pv_snow_state.empty_state()
