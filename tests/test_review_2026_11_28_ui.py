"""ui/ review 2026-11-28 (internal doc code-review-2026-11-28/ui): logic fixes without AppTest.

Each test names its finding number.
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest


class _FakeSt:
    """Records the Streamlit calls the tested helpers make."""

    def __init__(self) -> None:
        self.session_state: dict = {}
        self.messages: list[tuple[str, str]] = []

    def _record(self, kind: str):
        def _call(text, *args, **kwargs):
            self.messages.append((kind, str(text)))

        return _call

    def __getattr__(self, name: str):
        if name in ("caption", "warning", "info", "error", "markdown"):
            return self._record(name)
        raise AttributeError(name)

    def rerun(self) -> None:
        raise _Rerun()


class _Rerun(Exception):
    pass


# --- 18: live "wait for main.py" clears a stale "kein Plan" ------------------------------


@pytest.fixture
def live_fragment(monkeypatch):
    from ui import live_mode
    from ui.simulation_results import SESSION_LIVE_DISPLAY_BUNDLE

    fake = _FakeSt()
    fake.session_state[SESSION_LIVE_DISPLAY_BUNDLE] = {"old": True}
    fake.session_state[live_mode.SESSION_LIVE_NO_PLAN] = "automatik"
    monkeypatch.setattr(live_mode, "st", fake)
    monkeypatch.setattr(live_mode, "reload_runtime_config", lambda: None)
    monkeypatch.setattr(live_mode.optimization_schedule, "quarter_hour_slot_key", lambda: "slot")
    monkeypatch.setattr(live_mode.run_state, "load_run_state", lambda: None)
    monkeypatch.setattr(live_mode, "_render_pv_source_notice", lambda state: None)
    monkeypatch.setattr(live_mode, "load_live_display_snapshot", lambda: None)
    monkeypatch.setattr(live_mode, "main_sync_poll_interval_sec", lambda: 5)
    monkeypatch.setattr(
        live_mode.main_daemon, "status", lambda: SimpleNamespace(state="running")
    )
    monkeypatch.setattr(live_mode, "_snapshot_cache_key", lambda *args: "key")
    monkeypatch.setattr(live_mode, "_render_main_down_notice", lambda *a, **k: None)
    monkeypatch.setattr(live_mode, "_render_opt_in_simulation_prompt", lambda: None)
    monkeypatch.setattr(live_mode, "_opt_in_cache_valid", lambda key: False)

    def _run(reason: str) -> _FakeSt:
        monkeypatch.setattr(
            live_mode.optimization_schedule,
            "live_simulation_readiness",
            lambda *a, **k: (True, reason, 0, 0, False),
        )
        live_mode._live_optimization_prepare_fragment.__wrapped__(50.0)
        return fake

    return _run


@pytest.mark.parametrize("reason", ["main_synced", "main_down"])
def test_18_waiting_for_the_first_run_drops_the_stale_no_plan(live_fragment, reason) -> None:
    from ui import live_mode
    from ui.simulation_results import SESSION_LIVE_DISPLAY_BUNDLE

    fake = live_fragment(reason)
    assert SESSION_LIVE_DISPLAY_BUNDLE not in fake.session_state
    assert live_mode.SESSION_LIVE_NO_PLAN not in fake.session_state


# --- 19: a slot without any Ist measurement is not costed as actual ----------------------


def test_19_slot_without_ist_is_left_out_and_counted(monkeypatch) -> None:
    from runtime_store import appliance_schedules, optimization_history
    from ui import consumer_cost_analysis_data as data

    from zoneinfo import ZoneInfo

    first = datetime(2026, 11, 24, 10, 0, tzinfo=ZoneInfo("Europe/Vienna"))
    second = first + timedelta(minutes=15)
    entries = [
        {
            "completed_at": "2026-11-24T10:00:05+01:00",
            "consumption_snapshot": {"pv_kw": 1.0, "grid_kw": 0.5, "house_kw": 1.5},
            "forecast_consumption_kw": 0.4,
            "import_price_cent": 30.0,
        },
        {
            "completed_at": "2026-11-24T10:15:05+01:00",
            "forecast_consumption_kw": 9.0,
            "import_price_cent": 30.0,
        },
    ]
    monkeypatch.setattr(optimization_history, "earliest_replay_completed_at", lambda: first)
    monkeypatch.setattr(
        optimization_history, "load_replay_entries_between", lambda start, end: list(entries)
    )
    monkeypatch.setattr(appliance_schedules, "load_schedules", lambda: {})
    series = data.build_cost_analysis_series(
        now=second + timedelta(minutes=30), consumers=[]
    )
    assert series is not None
    assert [slot.slot_start for slot in series.slots] == [first]
    assert series.slots_without_ist == (second,)


# --- 20: Produktiv overlay shows "—" for missing values, not 0 % / Normal ---------------


def _produktiv_state(**fields) -> dict:
    state = {
        "success": True,
        "completed_at": datetime.now().isoformat(timespec="seconds"),
    }
    state.update(fields)
    return state


def test_20_caption_without_mode_and_targets_shows_dashes() -> None:
    from ui import sankey_produktiv as produktiv

    caption = produktiv.produktiv_caption(_produktiv_state())
    assert "Modus: **—**" in caption
    assert "Ziel: **— kW** / **— % SoC**" in caption
    assert "Normal" not in caption
    assert "0 % SoC" not in caption


def test_20_battery_label_without_mode_and_target_soc_shows_dashes() -> None:
    from ui import sankey_produktiv as produktiv

    label = produktiv.battery_node_label(55.0, 1.0, _produktiv_state())
    assert "Soll: — → — % SoC" in label
    assert "Automatikbetrieb" not in label


def test_20_complete_state_keeps_the_values() -> None:
    from ui import sankey_produktiv as produktiv

    state = _produktiv_state(mode=1, target_power_kw=2.5, target_soc_percent=85.0)
    caption = produktiv.produktiv_caption(state)
    assert "Modus: **Zwangs-Laden**" in caption
    assert "Ziel: **2,50 kW** / **85 % SoC**" in caption
    label = produktiv.battery_node_label(55.0, 1.0, state)
    assert "Soll: Zwangsladen (2.5 kW) → 85 % SoC" in label


# --- 21: jump to KW 53 of a year without one -------------------------------------------


def test_21_jump_to_a_missing_week_53_names_it_without_crashing(monkeypatch) -> None:
    from ui.consumption_display import navigation

    fake = _FakeSt()
    monkeypatch.setattr(navigation, "st", fake)
    windows = [SimpleNamespace(iso_year=2025, iso_week=1)]
    navigation._apply_iso_week_jump(
        windows, "53/2025", period_idx_key="idx", error_key="err"
    )
    assert fake.session_state["err"] == "KW 53/2025 gibt es nicht (2025 hat 52 Kalenderwochen)."


def test_21_existing_week_53_outside_the_data_keeps_its_date_label(monkeypatch) -> None:
    from ui.consumption_display import navigation

    fake = _FakeSt()
    monkeypatch.setattr(navigation, "st", fake)
    windows = [SimpleNamespace(iso_year=2026, iso_week=1)]
    navigation._apply_iso_week_jump(
        windows, "53/2026", period_idx_key="idx", error_key="err"
    )
    assert fake.session_state["err"] == (
        "KW 53/2026 (28.12.–03.01.2027) liegt außerhalb des Zeitraums."
    )


# --- 22: growing data keeps the rolling window the user looks at ------------------------


def _rolling_windows(end: datetime, count: int):
    from ui.consumption_display.period import PeriodKind, TimeWindow

    return [
        TimeWindow(
            start=end - timedelta(days=7 * (count - i)),
            end=end - timedelta(days=7 * (count - 1 - i)),
            kind=PeriodKind.ROLLING_7,
        )
        for i in range(count)
    ]


def test_22_new_window_keeps_the_latest_selected(monkeypatch) -> None:
    from ui.consumption_display import navigation

    fake = _FakeSt()
    monkeypatch.setattr(navigation, "st", fake)
    end = datetime(2026, 11, 20, 12, 0)
    kwargs = dict(key_prefix="ca", token="t:rolling_7", default_to_latest=True)
    assert navigation._sync_period_index(windows=_rolling_windows(end, 3), **kwargs) == 2
    later = end + timedelta(days=1)
    assert navigation._sync_period_index(windows=_rolling_windows(later, 4), **kwargs) == 3


def test_22_new_window_keeps_an_older_page_at_its_distance(monkeypatch) -> None:
    from ui.consumption_display import navigation

    fake = _FakeSt()
    monkeypatch.setattr(navigation, "st", fake)
    end = datetime(2026, 11, 20, 12, 0)
    kwargs = dict(key_prefix="ca", token="t:rolling_7", default_to_latest=True)
    navigation._sync_period_index(windows=_rolling_windows(end, 3), **kwargs)
    fake.session_state["ca_period_idx"] = 1  # one page back
    later = end + timedelta(days=1)
    assert navigation._sync_period_index(windows=_rolling_windows(later, 4), **kwargs) == 2


def test_22_switching_the_window_length_starts_at_the_latest_window(monkeypatch) -> None:
    from ui.consumption_display import navigation

    fake = _FakeSt()
    monkeypatch.setattr(navigation, "st", fake)
    end = datetime(2026, 11, 20, 12, 0)
    navigation._sync_period_index(
        windows=_rolling_windows(end, 8), key_prefix="ca", token="t:rolling_7",
        default_to_latest=True,
    )
    index = navigation._sync_period_index(
        windows=_rolling_windows(end, 2), key_prefix="ca", token="t:rolling_28",
        default_to_latest=True,
    )
    assert index == 1


def test_22_iso_weeks_keep_their_index_when_a_week_is_added(monkeypatch) -> None:
    from ui.consumption_display import navigation
    from ui.consumption_display.period import iso_week_time_window

    fake = _FakeSt()
    monkeypatch.setattr(navigation, "st", fake)
    weeks = [iso_week_time_window(2026, w) for w in (45, 46, 47)]
    kwargs = dict(key_prefix="hk", token="t:iso_week", default_to_latest=False)
    navigation._sync_period_index(windows=weeks, **kwargs)
    fake.session_state["hk_period_idx"] = 1
    more = weeks + [iso_week_time_window(2026, 48)]
    assert navigation._sync_period_index(windows=more, **kwargs) == 1


# --- 23: heat-content read error is not "no data" ---------------------------------------


@pytest.mark.parametrize("loader", ["_load_entries_by_hour", "_load_horizons_by_hour"])
def test_23_history_read_error_surfaces(monkeypatch, loader) -> None:
    from runtime_store import optimization_history
    from ui.consumption_display import heat_content_history

    def _broken(start, end):
        raise OSError("optimization_history.jsonl gesperrt")

    monkeypatch.setattr(optimization_history, "load_replay_entries_between", _broken)
    with pytest.raises(OSError, match="gesperrt"):
        getattr(heat_content_history, loader)(
            datetime(2026, 11, 1), datetime(2026, 11, 2)
        )


@pytest.mark.parametrize("loader", ["_load_entries_by_hour", "_load_horizons_by_hour"])
def test_23_unreadable_history_file_reaches_the_page(tmp_path, monkeypatch, loader) -> None:
    """Review 2026-11-30: the JSONL reader swallowed the OSError and returned no rows, so the
    page said "no data" although the docs promise the cause. A path that cannot be opened as
    a file (a directory) must raise up to the page loader."""
    from runtime_store import optimization_history
    from ui.consumption_display import heat_content_history

    unreadable = tmp_path / "optimization_history.jsonl"
    unreadable.mkdir()
    monkeypatch.setattr(optimization_history, "_history_paths_to_load", lambda: [str(unreadable)])
    optimization_history._clear_jsonl_history_cache()
    try:
        with pytest.raises(OSError, match="Produktiv-Log"):
            getattr(heat_content_history, loader)(datetime(2026, 11, 1), datetime(2026, 11, 2))
    finally:
        optimization_history._clear_jsonl_history_cache()


# --- 24: a second Szenario-Explorer run on the same machine is refused -------------------


def _fake_command(monkeypatch, code: str) -> None:
    from ui import backtesting_runner as runner

    monkeypatch.setattr(
        runner,
        "build_backtesting_command",
        lambda **_kwargs: [sys.executable, "-c", code],
    )


def test_24_second_run_is_refused_while_the_first_runs(tmp_path, monkeypatch) -> None:
    from simulation import backtesting_progress as bp
    from ui import backtesting_runner as runner

    progress = str(tmp_path / ".backtesting_progress")
    marker = Path(progress) / bp.CANCEL_MARKER_NAME
    code = (
        "import os, sys, time\n"
        f"marker = {str(marker)!r}\n"
        "for _ in range(600):\n"
        "    if os.path.exists(marker):\n"
        "        sys.exit(130)\n"
        "    time.sleep(0.05)\n"
        "sys.exit(1)\n"
    )
    _fake_command(monkeypatch, code)
    first = runner.start_backtesting_subprocess(
        progress_file=progress, output_dir=str(tmp_path), references=()
    )
    try:
        with pytest.raises(runner.BacktestingRunBusyError, match="läuft bereits"):
            runner.start_backtesting_subprocess(
                progress_file=progress, output_dir=str(tmp_path), references=()
            )
        # The refused start must not touch the running run's cancel marker.
        assert not marker.exists()
    finally:
        runner.cancel_backtesting_run(first)
        runner.finish_backtesting_run(first)
    _fake_command(monkeypatch, "print('ok')")
    second = runner.start_backtesting_subprocess(
        progress_file=progress, output_dir=str(tmp_path), references=()
    )
    assert runner.finish_backtesting_run(second)[0] == 0


def test_24_stale_lock_of_a_dead_run_is_taken_over(tmp_path, monkeypatch) -> None:
    from ui import backtesting_runner as runner

    lock = Path(runner.backtesting_run_lock_path(str(tmp_path)))
    lock.write_text("999999999", encoding="utf-8")
    _fake_command(monkeypatch, "print('ok')")
    run = runner.start_backtesting_subprocess(
        progress_file=str(tmp_path / ".p"), output_dir=str(tmp_path), references=()
    )
    assert runner.finish_backtesting_run(run)[0] == 0
    assert not lock.exists()


# --- 25: date jump picks the window holding most of the day ------------------------------


def test_25_date_at_a_window_boundary_goes_to_the_window_with_most_of_the_day() -> None:
    from ui.consumption_display.period import window_containing_date

    windows = _rolling_windows(datetime(2026, 11, 20, 1, 0), 2)
    # 13.11.: older window holds 00:00-01:00, newer one 01:00-24:00.
    assert window_containing_date(windows, date(2026, 11, 13)) is windows[1]


def test_25_date_outside_all_windows_is_none() -> None:
    from ui.consumption_display.period import window_containing_date

    windows = _rolling_windows(datetime(2026, 11, 20, 1, 0), 2)
    assert window_containing_date(windows, date(2026, 12, 24)) is None


# --- 27: silent fallbacks in the consumption adapters / SE result helpers ----------------


def _bundle(hours: int = 3):
    from ui.consumption_display.types import ConsumptionSeriesBundle

    return ConsumptionSeriesBundle(
        timestamps=[f"2026-01-01 {h:02d}:00:00" for h in range(hours)],
        consumer_series={},
        baseload=[0.1] * hours,
        consumer_labels={"baseload": "Basislast"},
    )


def test_27_missing_pv_import_csv_is_reported(tmp_path) -> None:
    from ui.consumption_display.adapters import with_imported_pv_overlay

    missing = tmp_path / "pv_fehlt.csv"
    with pytest.raises(FileNotFoundError, match="pv_fehlt.csv"):
        with_imported_pv_overlay(_bundle(), profile={"pv_profile_csv": str(missing)})


def test_27_missing_pv_import_csv_shows_a_warning_in_the_panel(tmp_path, monkeypatch) -> None:
    from ui.consumption_display import panel

    fake = _FakeSt()
    monkeypatch.setattr(panel, "st", fake)
    missing = tmp_path / "pv_fehlt.csv"
    bundle = panel._with_imported_pv(_bundle(), profile={"pv_profile_csv": str(missing)}, scenarios=None)
    assert bundle.pv_imported is None
    assert any(kind == "warning" and "pv_fehlt.csv" in text for kind, text in fake.messages)


def test_27_pv_system_without_a_modeled_series_fails_loud(monkeypatch) -> None:
    from data import modeled_climate
    from ui.consumption_display import adapters

    pv = {"id": "pv_a", "label": "PV A", "kwp": 5.0}
    scenarios = {"live": {"_planning_pv_systems": [pv]}}
    monkeypatch.setattr(adapters, "collect_unique_planning_pv", lambda s: [pv], raising=False)

    class _Climate:
        def pv_kw_by_system_for_slots(self, slots):
            return {}

    monkeypatch.setattr(
        modeled_climate.ModeledClimateContext, "from_scenario", staticmethod(lambda s: _Climate())
    )
    with pytest.raises(ValueError, match="pv_a"):
        adapters.with_modeled_pv_from_all_scenarios(_bundle(), scenarios)


def test_27_old_se_log_without_live_id_does_not_take_the_current_one(monkeypatch) -> None:
    import config
    from ui import backtesting_results_helpers as helpers

    monkeypatch.setattr(config, "get_live_scenario_id", lambda: "live_now")
    assert helpers._resolve_live_scenario_id({}) is None
    assert helpers._resolve_live_scenario_id({"live_scenario_id": "live_then"}) == "live_then"


# --- review of cc8a5969 (2026-11-30): pages show an unreadable Produktiv-Log ----------------


def _history_error():
    from runtime_store.optimization_history import HistoryReadError

    return HistoryReadError("Produktiv-Log X konnte nicht gelesen werden: gesperrt")


def test_cockpit_shows_an_unreadable_history_instead_of_a_traceback(monkeypatch) -> None:
    from ui import history_read_error
    from ui.pages import page_cockpit as page

    shown: list[str] = []
    monkeypatch.setattr(history_read_error.st, "error", lambda text: shown.append(text))
    for name in ("reload_runtime_config", "render_page_title_with_help", "render_countdown_block",
                 "_render_absent_mode_hint"):
        monkeypatch.setattr(page, name, lambda *a, **k: None)
    monkeypatch.setattr(page, "is_live_s2_window", lambda: False)
    monkeypatch.setattr(page.ehal_live, "read_ess_soc", lambda: 50.0)
    import ui.ev_assignment_panel as evp
    import ui.pv_snow_panel as snow

    monkeypatch.setattr(evp, "render_ev_assignment_panel", lambda: None)
    monkeypatch.setattr(snow, "render_pv_snow_panel", lambda: None)

    def _broken(_soc):
        raise _history_error()

    monkeypatch.setattr(page, "render_optimization_savings_and_chart", _broken)

    page.render()

    assert len(shown) == 1 and "gesperrt" in shown[0]


def test_cost_analysis_shows_an_unreadable_history_instead_of_a_traceback(monkeypatch) -> None:
    from ui import history_read_error
    from ui.pages import page_consumer_analysis as page

    shown: list[str] = []
    monkeypatch.setattr(history_read_error.st, "error", lambda text: shown.append(text))
    monkeypatch.setattr(page, "render_page_title_with_help", lambda *a, **k: None)

    def _broken(**_k):
        raise _history_error()

    monkeypatch.setattr(page, "build_cost_analysis_series", _broken)

    page.render()

    assert len(shown) == 1 and "Produktiv-Log" in shown[0]
