"""Tests for QH power-interval sampler and closed_interval means."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from runtime_store import power_interval_sampler as sampler
from runtime_store.slot_ist_powers import (
    IST_SOURCE_DECISION,
    IST_SOURCE_MEAN,
    closed_interval_usable,
    index_closed_intervals_by_start,
    resolve_ist_snapshot,
)


def _plant(pv=1.0, house=2.0, grid=0.5, battery=-0.5):
    return {"pv": pv, "house": house, "grid": grid, "battery": battery}


def test_tick_accumulate_and_finalize_mean(tmp_path: Path):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 9, 14, 13, 0, 0)
    samples = [
        (start + timedelta(seconds=30), _plant(pv=2.0, battery=1.0)),
        (start + timedelta(seconds=60), _plant(pv=4.0, battery=-1.0)),
        (start + timedelta(seconds=90), _plant(pv=6.0, battery=-1.0)),
    ]
    for moment, plant in samples:
        assert sampler.tick(
            now=moment,
            force=True,
            state_path=str(state),
            read_plant=lambda p=plant: p,
            read_soc=lambda: 42.0,
            read_flex_chart=lambda: {"ev": 1.5},
        )

    closed = sampler.finalize_closed_interval(start, state_path=str(state))
    assert closed is not None
    assert closed["sample_count"] == 3
    assert closed["pv_kw"] == pytest.approx(4.0)
    assert closed["battery_kw"] == pytest.approx(-0.333, abs=0.001)
    assert closed["flex_kw"]["ev"] == pytest.approx(1.5)
    assert closed["pv_energy_kwh"] == pytest.approx(1.0)
    assert closed_interval_usable(closed)

    again = sampler.finalize_closed_interval(start, state_path=str(state))
    assert again is None


def test_note_decision_sample_counts(tmp_path: Path):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 9, 14, 12, 45, 0)
    snap = {
        "pv_kw": 3.0,
        "grid_kw": 1.0,
        "battery_kw": -2.0,
        "house_kw": 2.0,
        "baseload_kw": 2.0,
        "flex_sum_kw": 0.0,
        "flex_kw": {},
    }
    sampler.note_decision_sample(
        snap, soc_percent=40.0, now=start + timedelta(seconds=5), state_path=str(state)
    )
    sampler.note_decision_sample(
        snap, soc_percent=41.0, now=start + timedelta(seconds=35), state_path=str(state)
    )
    sampler.note_decision_sample(
        snap, soc_percent=42.0, now=start + timedelta(seconds=65), state_path=str(state)
    )
    closed = sampler.finalize_closed_interval(start, state_path=str(state))
    assert closed is not None
    assert closed["sample_count"] == 3
    assert closed["soc_start_percent"] == 40.0
    assert closed["soc_end_percent"] == 42.0


def test_low_sample_count_not_usable():
    assert not closed_interval_usable({"sample_count": 2, "pv_kw": 1.0})
    assert closed_interval_usable({"sample_count": 3, "pv_kw": 1.0})


def test_resolve_ist_prefers_closed_interval():
    slot = datetime(2026, 9, 14, 13, 0, 0)
    plan = {
        "consumption_snapshot": {
            "pv_kw": 9.0,
            "grid_kw": 0.0,
            "battery_kw": 2.5,
            "house_kw": 1.0,
            "baseload_kw": 1.0,
            "flex_kw": {},
        }
    }
    closed = {
        "interval_start": "2026-09-14T13:00:00",
        "sample_count": 5,
        "pv_kw": 1.2,
        "grid_kw": 0.3,
        "battery_kw": -0.8,
        "house_kw": 2.0,
        "baseload_kw": 2.0,
        "flex_sum_kw": 0.0,
        "flex_kw": {},
    }
    indexed = index_closed_intervals_by_start([{"closed_interval": closed}])
    snap, source = resolve_ist_snapshot(slot, plan, indexed)
    assert source == IST_SOURCE_MEAN
    assert snap["battery_kw"] == pytest.approx(-0.8)
    assert snap["pv_kw"] == pytest.approx(1.2)


def test_resolve_ist_falls_back_to_decision_when_low_samples():
    slot = datetime(2026, 9, 14, 13, 0, 0)
    plan = {
        "consumption_snapshot": {
            "pv_kw": 9.0,
            "grid_kw": 0.0,
            "battery_kw": 2.5,
            "house_kw": 1.0,
            "baseload_kw": 1.0,
            "flex_kw": {},
            "flex_sum_kw": 0.0,
        }
    }
    closed = {
        "interval_start": "2026-09-14T13:00:00",
        "sample_count": 1,
        "pv_kw": 1.2,
        "battery_kw": -0.8,
        "grid_kw": 0.0,
        "house_kw": 1.0,
        "baseload_kw": 1.0,
        "flex_kw": {},
    }
    indexed = index_closed_intervals_by_start([{"closed_interval": closed}])
    snap, source = resolve_ist_snapshot(slot, plan, indexed)
    assert source == IST_SOURCE_DECISION
    assert snap["battery_kw"] == pytest.approx(2.5)


def test_finalize_overlays_counter_delta_when_anchored(tmp_path: Path):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 9, 14, 14, 0, 0)
    readings = {
        "open": {
            "pv": {"total": 10.012},
            "grid": {"total": 100.0, "total_neg": 20.0},
        },
        "close": {
            "pv": {"total": 10.512},
            "grid": {"total": 100.25, "total_neg": 20.05},
        },
    }
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        return readings["open"] if phase["n"] == 1 else readings["close"]

    for offset in (30, 60, 90):
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=2.1, grid=9.0),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy
    )
    assert closed is not None
    assert closed["ist_power_source"]["pv"] == "counter"
    assert closed["ist_power_source"]["grid"] == "counter"
    assert closed["ist_power_source"]["battery"] == "mean"
    assert closed["pv_kw"] == pytest.approx(2.0)
    assert closed["pv_energy_kwh"] == pytest.approx(0.5)
    # Δimport 0.25 − Δexport 0.05 = 0.20 kWh → 0.8 kW
    assert closed["grid_kw"] == pytest.approx(0.8)
    assert closed["battery_kw"] == pytest.approx(-0.5)


def _sample_grid(state: Path, start: datetime, grids, read_energy=None) -> None:
    for offset, grid in zip(range(30, 30 * (len(grids) + 1), 30), grids):
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda g=grid: _plant(grid=g),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )


def _energy(open_grid: dict, close_grid: dict):
    calls = {"n": 0}

    def read_energy():
        calls["n"] += 1
        return {"grid": open_grid if calls["n"] == 1 else close_grid}

    return read_energy


def test_import_mean_is_not_offset_by_export_in_the_same_slot(tmp_path: Path):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 11, 7, 18, 0, 0)
    _sample_grid(state, start, [3.0, -3.0, 3.0])
    closed = sampler.finalize_closed_interval(start, state_path=str(state))
    assert closed["grid_kw"] == pytest.approx(1.0)
    assert closed["grid_import_kw"] == pytest.approx(2.0)
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_MEAN
    assert (closed["grid_import_start"], closed["grid_import_end"]) == (
        "2026-11-07T18:00:30",
        "2026-11-07T18:01:30",
    )


def test_import_counter_divides_by_the_real_window(tmp_path: Path):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 11, 7, 18, 0, 0)
    read_energy = _energy({"total": 100.0, "total_neg": 5.0}, {"total": 100.29, "total_neg": 5.2})
    _sample_grid(state, start, [9.0, 9.0, 9.0], read_energy)
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + timedelta(minutes=15)
    )
    # 0.29 kWh imported over 870 s (first read 30 s into the slot), export counter left out
    assert closed["grid_import_kw"] == pytest.approx(1.2)
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_COUNTER
    assert (closed["grid_import_start"], closed["grid_import_end"]) == (
        "2026-11-07T18:00:30",
        "2026-11-07T18:15:00",
    )
    # the net counter value keeps its fixed 0.25 h, as before
    assert closed["grid_kw"] == pytest.approx(0.36)


@pytest.mark.parametrize(
    ("close_total", "closed_after"),
    [(99.0, timedelta(minutes=15)), (100.29, timedelta(minutes=4))],
    ids=["counter reset", "window too short"],
)
def test_import_stays_on_the_mean_without_a_usable_counter_window(
    tmp_path: Path, close_total, closed_after
):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 11, 7, 18, 0, 0)
    read_energy = _energy({"total": 100.0}, {"total": close_total})
    _sample_grid(state, start, [2.0, 2.0, 2.0], read_energy)
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + closed_after
    )
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_MEAN
    assert closed["grid_import_kw"] == pytest.approx(2.0)


@pytest.fixture
def own_runtime(tmp_path: Path, monkeypatch) -> Path:
    """The raw log goes to the runtime dir; pin it so no other test's files are seen."""
    runtime = tmp_path / "runtime"
    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(runtime))
    return runtime


def _tick_at(state: Path, moment: datetime, grid: float, total: float) -> None:
    assert sampler.tick(
        now=moment,
        force=True,
        state_path=str(state),
        read_plant=lambda: _plant(grid=grid),
        read_soc=lambda: 50.0,
        read_flex_chart=lambda: {},
        read_energy=lambda: {"grid": {"total": total, "total_neg": 7.0}},
    )


def test_raw_sample_log_keeps_counters_and_only_the_last_days(tmp_path: Path, monkeypatch, own_runtime):
    from runtime_store import clock_skew

    monkeypatch.setenv("EARNIE_POWER_SAMPLE_LOG_DAYS", "2")
    monkeypatch.setattr(
        clock_skew, "current_estimate", lambda: clock_skew.SkewEstimate(-1.2, 5, ("example.org",))
    )
    from runtime_store import ehal_push_inbox

    pushed = datetime(2026, 11, 6, 22, 59, 12, tzinfo=timezone.utc)
    ehal_push_inbox.record_push("grid.meter.sens_grid_energy_import", "110.0", now=pushed)
    ehal_push_inbox.record_push("grid.meter.sens_grid_power_active", "2500", now=pushed)
    state = tmp_path / "sampler.json"
    first = datetime(2026, 11, 5, 23, 59, 30)
    _tick_at(state, first, 1.5, 100.0)
    _tick_at(state, first + timedelta(days=1), 2.5, 110.0)
    folder = Path(sampler.sample_log_dir())
    lines = (folder / "2026-11-06.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == [{
        "ts": "2026-11-06T23:59:30",
        "grid_kw": 2.5,
        "grid_power_pushed_at": pushed.isoformat(),
        "grid_import_total_kwh": 110.0,
        "grid_import_pushed_at": pushed.isoformat(),
        "grid_export_total_kwh": 7.0,
        "grid_export_pushed_at": None,
        "clock_skew_sec": -1.2,
    }]
    _tick_at(state, first + timedelta(days=2), 3.5, 120.0)
    assert sorted(p.name for p in folder.iterdir()) == ["2026-11-06.jsonl", "2026-11-07.jsonl"]


def test_in_shadow_mode_the_push_time_is_prods_from_the_feed(monkeypatch):
    """Shadow reads through the feed: the logged push time must be when Prod got the value."""
    from runtime_store import ehal_push_inbox

    monkeypatch.setattr(
        ehal_push_inbox,
        "_shadow_feed_overlay_if_active",
        lambda eid: {eid: {"value": 110.0, "parse_ok": True, "last_ts": "2026-11-08T07:00:12+00:00"}},
    )
    assert ehal_push_inbox.push_last_ts("grid.meter.sens_grid_energy_import") == "2026-11-08T07:00:12+00:00"


def test_raw_sample_log_is_off_by_default(tmp_path: Path, monkeypatch, own_runtime):
    monkeypatch.delenv("EARNIE_POWER_SAMPLE_LOG_DAYS", raising=False)
    _tick_at(tmp_path / "sampler.json", datetime(2026, 11, 7, 18, 0, 30), 1.0, 100.0)
    assert Path(sampler.sample_log_dir()) == own_runtime / sampler.SAMPLE_LOG_DIRNAME
    assert not (own_runtime / sampler.SAMPLE_LOG_DIRNAME).exists()


def test_a_bad_log_setting_is_reported_and_sampling_goes_on(
    tmp_path: Path, monkeypatch, caplog, own_runtime
):
    monkeypatch.setenv("EARNIE_POWER_SAMPLE_LOG_DAYS", "-1")
    with caplog.at_level(logging.WARNING):
        _tick_at(tmp_path / "sampler.json", datetime(2026, 11, 7, 18, 0, 30), 1.0, 100.0)
    assert "raw sample log failed" in caplog.text
    assert "POWER_SAMPLE_LOG_DAYS" in caplog.text


def test_finalize_overlays_flex_counter_when_anchored(tmp_path: Path):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 9, 14, 14, 0, 0)
    readings = {
        "open": {
            "flex": {"ev": {"total": 10.012}},
        },
        "close": {
            "flex": {"ev": {"total": 10.512}},
        },
    }
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        return readings["open"] if phase["n"] == 1 else readings["close"]

    for offset in (30, 60, 90):
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=1.0, grid=0.0),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {"ev": 1.0, "merker_only": 0.5},
            read_energy=read_energy,
        )
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy
    )
    assert closed is not None
    assert closed["flex_kw"]["ev"] == pytest.approx(2.0)
    assert closed["flex_energy_kwh"]["ev"] == pytest.approx(0.5)
    assert closed["flex_kw"]["merker_only"] == pytest.approx(0.5)
    assert closed["ist_power_source"]["flex"]["ev"] == "counter"
    assert closed["ist_power_source"]["flex"]["merker_only"] == "mean"


def test_whole_kwh_pv_counter_keeps_the_mean_and_no_import_counter(tmp_path: Path):
    """Bug (production 2026-11-23): whole-kWh counters made 4 kW PV spikes in Chart 1."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 11, 23, 17, 45, 0)
    readings = {
        "open": {"pv": {"total": 40240.0}, "grid": {"total": 2122.0}},
        "close": {"pv": {"total": 40241.0}, "grid": {"total": 2123.0}},
    }
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        return readings["open"] if phase["n"] == 1 else readings["close"]

    for offset in (30, 60, 90):
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=0.0, grid=0.6),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + timedelta(minutes=15)
    )
    assert closed["pv_kw"] == pytest.approx(0.0)
    assert closed["ist_power_source"]["pv"] == "mean"
    assert closed["grid_kw"] == pytest.approx(0.6)
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_MEAN
    assert closed["coarse_counters"] == ["pv", "grid"]


def _close_slot(state: Path, start: datetime, open_pv: float, close_pv: float) -> dict:
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        return {"pv": {"total": open_pv if phase["n"] == 1 else close_pv}}

    for offset in (30, 60, 90):
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=0.3, grid=0.6),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )
    return sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + timedelta(minutes=15)
    )


def test_coarse_counter_is_kept_for_the_ehal_com_warning_until_it_counts_finely(tmp_path: Path):
    """The user must learn that a counter is too coarse (EHAL-Com warning), and the
    warning must go once the counter sends decimals again."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 11, 23, 17, 45, 0)
    _close_slot(state, start, 40240.0, 40241.0)
    seen = sampler.coarse_counter_channels(
        state_path=str(state), now=start + timedelta(minutes=20)
    )
    assert seen == {"pv": "2026-11-23T18:00:00"}
    # Older than a day: no warning any more.
    assert sampler.coarse_counter_channels(
        state_path=str(state), now=start + timedelta(days=2)
    ) == {}
    # Loxone now sends <v.3>: the next slot uses the counter and the warning goes.
    later = start + timedelta(minutes=15)
    closed = _close_slot(state, later, 40241.012, 40241.087)
    assert closed["ist_power_source"]["pv"] == "counter"
    assert sampler.coarse_counter_channels(
        state_path=str(state), now=later + timedelta(minutes=20)
    ) == {}


def test_rescaled_grid_counter_keeps_the_import_mean(tmp_path: Path):
    """A grid import counter that jumps by a factor (Loxone rescale) must not set the
    capacity-charge import of the slot."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 11, 23, 22, 45, 0)
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        total = 2129.281 if phase["n"] == 1 else 21292.81
        return {"grid": {"total": total, "total_neg": 594.318}}

    for offset in (30, 60, 90):
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=0.0, grid=0.6),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + timedelta(minutes=15)
    )
    assert closed["grid_kw"] == pytest.approx(0.6)
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_MEAN
    assert closed["implausible_counters"] == ["grid"]


def _close_judged_slot(
    state: Path,
    start: datetime,
    open_r: dict,
    close_r: dict,
    *,
    pv: float,
    grid: float,
    samples: int = 12,
) -> dict:
    """Twelve samples spread over the slot by default: enough for the mean to judge a counter."""
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        return open_r if phase["n"] == 1 else close_r

    step = 900 // samples
    for offset in range(step // 2, 900, step):
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=pv, grid=grid),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )
    return sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + timedelta(minutes=15)
    )


def test_mismatched_counter_is_kept_for_the_ehal_com_warning_until_it_matches(tmp_path: Path):
    """The user must learn that a counter counts something else (production 2026-12-02:
    inverter AC yield on ``sens_pv_energy``); the warning goes once it matches again."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 10, 30, 0)
    closed = _close_judged_slot(
        state, start, {"pv": {"total": 40288.99}}, {"pv": {"total": 40289.12}}, pv=1.8, grid=0.0
    )
    assert closed["ist_power_source"]["pv"] == "mean"
    assert closed["pv_kw"] == pytest.approx(1.8)
    seen = sampler.mismatched_counter_channels(
        state_path=str(state), now=start + timedelta(minutes=20)
    )
    assert seen == {
        "pv": {"seen": "2026-12-02T10:45:00", "counter_kw": 0.52, "mean_kw": 1.8}
    }
    assert sampler.mismatched_counter_channels(
        state_path=str(state), now=start + timedelta(days=2)
    ) == {}
    # Loxone now counts the PV fields only: the counter is used and the warning goes.
    later = start + timedelta(minutes=15)
    closed = _close_judged_slot(
        state, later, {"pv": {"total": 40289.12}}, {"pv": {"total": 40289.57}}, pv=1.8, grid=0.0
    )
    assert closed["ist_power_source"]["pv"] == "counter"
    assert sampler.mismatched_counter_channels(
        state_path=str(state), now=later + timedelta(minutes=20)
    ) == {}


def test_restart_slot_keeps_the_mismatch_warning(tmp_path: Path):
    """Review of 7833ecb6: a slot with too few samples (restart) is not judged and keeps the
    counter; that is no proof the counter matches, so the warning must stay."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 10, 30, 0)
    _close_judged_slot(
        state, start, {"pv": {"total": 40288.99}}, {"pv": {"total": 40289.12}}, pv=1.8, grid=0.0
    )
    later = start + timedelta(minutes=15)
    closed = _close_judged_slot(
        state,
        later,
        {"pv": {"total": 40289.12}},
        {"pv": {"total": 40289.25}},
        pv=1.8,
        grid=0.0,
        samples=3,
    )
    assert closed["ist_power_source"]["pv"] == "counter"
    seen = sampler.mismatched_counter_channels(
        state_path=str(state), now=later + timedelta(minutes=20)
    )
    assert set(seen) == {"pv"}


def test_grid_counter_that_disagrees_with_the_mean_keeps_the_grid_mean(tmp_path: Path):
    """The grid is judged like PV (field data: 2748 gapless quarter hours, largest spread
    0.29 kW). A grid counter of 2.4 kW against a mean of 0.6 kW counts something else:
    the slot keeps the grid mean, and so does the import for the capacity charge."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 11, 0, 0)
    closed = _close_judged_slot(
        state,
        start,
        {"grid": {"total": 2528.43, "total_neg": 594.757}},
        {"grid": {"total": 2529.03, "total_neg": 594.757}},
        pv=0.0,
        grid=0.6,
    )
    assert closed["ist_power_source"]["grid"] == "mean"
    assert closed["grid_kw"] == pytest.approx(0.6)
    assert closed["grid_energy_kwh"] == pytest.approx(0.15)  # mean x 0.25 h
    assert closed["mismatched_counters"] == {"grid": {"counter_kw": 2.4, "mean_kw": 0.6}}
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_MEAN
    assert closed["grid_import_kw"] == pytest.approx(0.6)
    seen = sampler.mismatched_counter_channels(
        state_path=str(state), now=start + timedelta(minutes=20)
    )
    assert set(seen) == {"grid"}


def test_import_only_grid_counter_is_not_a_mismatch_while_exporting(tmp_path: Path):
    """Review of c870fd33: Loxone may bind the import counter without the export counter.
    Exporting 3 kW, the net mean is -3 kW and the import counter stands still; judged
    against the net mean that was a false mismatch, and the import fell back to the mean."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 12, 0, 0)
    closed = _close_judged_slot(
        state, start, {"grid": {"total": 2528.43}}, {"grid": {"total": 2528.43}}, pv=0.0, grid=-3.0
    )
    assert "mismatched_counters" not in closed
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_COUNTER
    assert closed["grid_import_kw"] == pytest.approx(0.0)


def test_import_only_grid_counter_keeps_the_net_mean_in_a_slot_with_export(tmp_path: Path):
    """Bug (found in the review of c870fd33): an import counter without an export counter
    replaced the net grid of the slot, so Chart 1 showed 0 kW instead of 3 kW export."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 12, 0, 0)
    closed = _close_judged_slot(
        state, start, {"grid": {"total": 2528.43}}, {"grid": {"total": 2528.43}}, pv=0.0, grid=-3.0
    )
    assert closed["ist_power_source"]["grid"] == "mean"
    assert closed["grid_kw"] == pytest.approx(-3.0)
    assert closed["grid_energy_kwh"] == pytest.approx(-0.75)
    assert closed["grid_export_kw"] == pytest.approx(3.0)
    # The import for the capacity charge still comes from the counter.
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_COUNTER


def test_import_only_grid_counter_is_the_net_grid_in_a_slot_without_export(tmp_path: Path):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 12, 0, 0)
    closed = _close_judged_slot(
        state, start, {"grid": {"total": 2528.43}}, {"grid": {"total": 2528.93}}, pv=0.0, grid=1.8
    )
    assert closed["grid_export_kw"] == pytest.approx(0.0)
    assert closed["ist_power_source"]["grid"] == "counter"
    assert closed["grid_kw"] == pytest.approx(2.0)


def test_import_only_grid_counter_survives_sample_noise_around_zero(tmp_path: Path):
    """Review of 771087d9: one noise sample of -0.02 kW among import samples is no export
    worth losing the counter for."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 12, 0, 0)
    powers = iter([-0.02] + [1.8] * 11)
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        return {"grid": {"total": 2528.43 if phase["n"] == 1 else 2528.93}}

    for offset in range(30, 30 + 30 * 12, 30):
        grid = next(powers)
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda grid=grid: _plant(pv=0.0, grid=grid),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + timedelta(minutes=15)
    )
    assert closed["grid_export_kw"] == pytest.approx(0.002, abs=0.001)
    assert closed["ist_power_source"]["grid"] == "counter"
    assert closed["grid_kw"] == pytest.approx(2.0)


def test_import_only_grid_counter_far_from_the_import_mean_is_a_mismatch(tmp_path: Path):
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 12, 0, 0)
    closed = _close_judged_slot(
        state, start, {"grid": {"total": 2528.43}}, {"grid": {"total": 2529.03}}, pv=0.0, grid=0.6
    )
    assert closed["mismatched_counters"] == {"grid": {"counter_kw": 2.4, "mean_kw": 0.6}}
    assert closed["ist_power_source"]["grid"] == "mean"
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_MEAN


def test_grid_counter_of_a_restart_slot_is_not_judged(tmp_path: Path):
    """Fewer than 10 samples: the grid counter is used unjudged, as for PV."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 11, 0, 0)
    closed = _close_judged_slot(
        state,
        start,
        {"grid": {"total": 2528.43, "total_neg": 594.757}},
        {"grid": {"total": 2529.03, "total_neg": 594.757}},
        pv=0.0,
        grid=0.6,
        samples=3,
    )
    assert closed["ist_power_source"]["grid"] == "counter"
    assert "mismatched_counters" not in closed


def test_samples_with_a_gap_do_not_judge_the_counter(tmp_path: Path):
    """Bug (production 2026-12-11 18:45): restarts from 18:54:44 left no samples until the
    slot end. The heat pump started at 18:54:47 (1.9 kW); its Loxone counter, which integrates
    that power, gave 0.92 kW, the 23 samples (2 of them after the start) a mean of 0.17 kW.
    The correct counter was rejected and EHAL-Com warned of a wrong register."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 11, 18, 45, 0)
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        return {"flex": {"waermepumpe": {"total": 215.579 if phase["n"] == 1 else 215.809}}}

    offsets = [*range(15, 570, 30), 875, 890]  # 18:45:15 .. 18:54:15, then 18:59:35 / 50
    for offset in offsets:
        heat_pump = 1.9 if offset > 600 else 0.0
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=0.0, grid=0.5),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda heat_pump=heat_pump: {"waermepumpe": heat_pump},
            read_energy=read_energy,
        )
    closed = sampler.finalize_closed_interval(
        start,
        state_path=str(state),
        read_energy=read_energy,
        now=start + timedelta(minutes=16, seconds=29),
    )
    assert closed["ist_power_source"]["flex"]["waermepumpe"] == "counter"
    assert closed["flex_kw"]["waermepumpe"] == pytest.approx(0.92)
    assert "mismatched_counters" not in closed
    assert closed["sample_count"] == len(offsets)
    assert closed["max_sample_gap_sec"] == pytest.approx(875 - 555)
    assert sampler.mismatched_counter_channels(
        state_path=str(state), now=start + timedelta(minutes=20)
    ) == {}


def test_counters_are_cut_at_the_slot_boundaries(tmp_path: Path):
    """Bug (production 2026-12-11 18:45): the end reading came from the close at 19:01:29,
    divided by 15 min; the minutes after 19:00 counted in this slot and again in the next
    (heat pump 0.92 kW instead of 0.72 kW). The counter is now interpolated on the boundary
    between the readings around it; the next slot starts where this one ends."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 11, 18, 45, 0)
    clock = {"at": start}

    def read_energy():
        # 1.8 kW all the time: 0.0005 kWh per second.
        seconds = (clock["at"] - start).total_seconds()
        return {"flex": {"waermepumpe": {"total": round(215.579 + 0.0005 * seconds, 3)}}}

    def tick(offset: int) -> None:
        clock["at"] = start + timedelta(seconds=offset)
        assert sampler.tick(
            now=clock["at"],
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=0.0, grid=2.3),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {"waermepumpe": 1.8},
            read_energy=read_energy,
        )

    def close(slot: datetime, offset: int) -> dict:
        clock["at"] = start + timedelta(seconds=offset)
        return sampler.finalize_closed_interval(
            slot, state_path=str(state), read_energy=read_energy, now=clock["at"]
        )

    for offset in range(-10, 900, 30):  # 18:44:50 (previous slot), 18:45:20 .. 18:59:50
        tick(offset)
    tick(920)  # 19:00:20, already in the next slot
    first = close(start, 989)  # 19:01:29, the cycle closes late
    assert first["flex_kw"]["waermepumpe"] == pytest.approx(1.8, abs=0.005)
    assert first["flex_energy_kwh"]["waermepumpe"] == pytest.approx(0.45, abs=0.001)
    for offset in range(950, 1800, 30):
        tick(offset)
    second_start = start + timedelta(minutes=15)
    second = close(second_start, 1820)  # 19:15:20; no tick after the boundary yet
    assert second["flex_kw"]["waermepumpe"] == pytest.approx(1.8, abs=0.005)
    assert first["flex_energy_kwh"]["waermepumpe"] + second["flex_energy_kwh"][
        "waermepumpe"
    ] == pytest.approx(0.9, abs=0.001)


def test_a_coarse_counter_is_not_interpolated_and_stays_detectable():
    """An interpolated whole-kWh counter would show fine decimals and pass the coarse check."""
    from runtime_store.power_sampler_counters import _interpolate_readings

    out = _interpolate_readings(
        {"pv": {"total": 923.0}, "grid": {"total": 2528.43, "total_neg": 594.75}},
        {"pv": {"total": 924.0}, "grid": {"total": 2528.53, "total_neg": 594.75}, "x": 1},
        0.5,
        span_h=60 / 3600,
    )
    assert out["pv"] == {"total": 924.0}
    assert out["grid"]["total"] == pytest.approx(2528.48)
    assert out["x"] == 1


def test_a_counter_jump_across_the_boundary_stays_in_one_slot(tmp_path: Path):
    """Review of 47f98f74: a rescale (100 -> 1000 kWh) between the last tick before the
    boundary and the first after it was split by the interpolation, so both slots saw half the
    jump and fell back to the mean. Without interpolation only the ending slot sees it."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 11, 18, 45, 0)
    totals = {"value": 100.0}

    def read_energy():
        return {"pv": {"total": totals["value"]}}

    def tick(offset: int) -> None:
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=0.4, grid=0.0),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )

    for offset in range(-10, 900, 30):
        totals["value"] = round(100.0 + 0.0001 * (offset + 10), 4)
        tick(offset)
    totals["value"] = 1000.1
    tick(920)
    first = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + timedelta(seconds=989)
    )
    assert first["implausible_counters"] == ["pv"]
    for offset in range(950, 1800, 30):
        totals["value"] = round(1000.1 + 0.0001 * (offset - 920), 4)
        tick(offset)
    second = sampler.finalize_closed_interval(
        start + timedelta(minutes=15),
        state_path=str(state),
        read_energy=read_energy,
        now=start + timedelta(seconds=1820),
    )
    assert "implausible_counters" not in second
    assert second["ist_power_source"]["pv"] == "counter"


def test_counters_across_a_long_gap_keep_the_readings_as_they_are(tmp_path: Path):
    """No interpolation across more than 5 min without a reading (restart, outage): the slot
    starts at its first reading, as before."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 11, 18, 45, 0)
    totals = iter([10.0, 10.2, 10.3, 10.45])

    def read_energy():
        return {"pv": {"total": next(totals)}}

    for offset in (-400, 300, 600):  # 18:38:20, then nothing until 18:50
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=1.0, grid=0.0),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )
    closed = sampler.finalize_closed_interval(
        start,
        state_path=str(state),
        read_energy=read_energy,
        now=start + timedelta(minutes=21),
    )
    assert closed["pv_energy_kwh"] == pytest.approx(0.25)  # 10.45 - 10.2


def test_samples_ending_early_do_not_judge_the_counter(tmp_path: Path):
    """The gap to the slot end counts too: twelve samples in the first six minutes say
    nothing about the last nine."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 10, 30, 0)
    phase = {"n": 0}

    def read_energy():
        phase["n"] += 1
        return {"pv": {"total": 40288.99 if phase["n"] == 1 else 40289.12}}

    for offset in range(30, 390, 30):
        assert sampler.tick(
            now=start + timedelta(seconds=offset),
            force=True,
            state_path=str(state),
            read_plant=lambda: _plant(pv=1.8, grid=0.0),
            read_soc=lambda: 50.0,
            read_flex_chart=lambda: {},
            read_energy=read_energy,
        )
    closed = sampler.finalize_closed_interval(
        start, state_path=str(state), read_energy=read_energy, now=start + timedelta(minutes=15)
    )
    assert closed["ist_power_source"]["pv"] == "counter"
    assert "mismatched_counters" not in closed
    assert closed["sample_count"] == 12
    assert closed["max_sample_gap_sec"] == pytest.approx(540)


def test_grid_counter_close_to_the_mean_is_used(tmp_path: Path):
    """Within the spread the field data showed, the grid counter wins for grid and import."""
    state = tmp_path / "sampler.json"
    start = datetime(2026, 12, 2, 11, 0, 0)
    closed = _close_judged_slot(
        state,
        start,
        {"grid": {"total": 2528.43, "total_neg": 594.757}},
        {"grid": {"total": 2529.03, "total_neg": 594.757}},
        pv=0.0,
        grid=2.1,
    )
    assert closed["ist_power_source"]["grid"] == "counter"
    assert closed["grid_kw"] == pytest.approx(2.4)
    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_COUNTER
    assert "mismatched_counters" not in closed
