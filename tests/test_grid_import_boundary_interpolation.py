"""Grid import per quarter hour from the counter interpolated on the slot boundaries.

Field test 2026-11-23 (max-power tariff P5c): the sampler pauses while the cycle runs, so
the first counter read of a slot came up to about two minutes after its start and the import
of those minutes was lost, or the window failed its check and the slot fell back to the mean.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from runtime_store import power_interval_sampler as sampler


def _pushed(moment: datetime) -> str:
    """The inbox stamps ``last_ts`` in aware UTC; the sampler's clock is naive local."""
    return moment.astimezone().astimezone(timezone.utc).isoformat()


def _reading(total: float, pushed_at: datetime | None) -> dict:
    grid = {"total": total, "total_neg": 5.0}
    if pushed_at is not None:
        grid[sampler.IMPORT_PUSHED_AT_KEY] = _pushed(pushed_at)
    return {"grid": grid}


def _tick(state: Path, moment: datetime, reading: dict, grid_kw: float = 0.0) -> None:
    assert sampler.tick(
        now=moment,
        force=True,
        state_path=str(state),
        read_plant=lambda: {"pv": 0.0, "house": 1.0, "grid": grid_kw, "battery": 0.0},
        read_soc=lambda: 50.0,
        read_flex_chart=lambda: {},
        read_energy=lambda: reading,
    )


def _finalize(state: Path, slot: datetime, at: datetime, reading: dict) -> dict:
    closed = sampler.finalize_closed_interval(
        slot, state_path=str(state), read_energy=lambda: reading, now=at
    )
    assert closed is not None
    return closed


def test_import_in_the_minutes_the_cycle_paused_the_sampler_counts(tmp_path: Path):
    """10 kW from 18:00 to 18:02 while the cycle runs, nothing after: 1.33 kW for the slot."""
    state = tmp_path / "sampler.json"
    prev, slot = datetime(2026, 11, 7, 17, 45), datetime(2026, 11, 7, 18, 0)
    quiet = _reading(100.012, pushed_at=prev + timedelta(minutes=13))
    for minute in range(0, 14):
        _tick(state, prev + timedelta(minutes=minute), quiet)
    # The cycle holds until 18:00 and closes the previous slot right at the boundary.
    _finalize(state, prev, slot, quiet)
    after_pause = _reading(100.012 + 10.0 * 2 / 60, pushed_at=slot + timedelta(minutes=2))
    for second in range(120, 15 * 60, 30):
        _tick(state, slot + timedelta(seconds=second), after_pause, grid_kw=0.0)

    closed = _finalize(state, slot, slot + timedelta(minutes=15), after_pause)

    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_COUNTER
    assert closed["grid_import_kw"] == pytest.approx(10.0 * 2 / 15, abs=0.001)
    assert (closed["grid_import_start"], closed["grid_import_end"]) == (
        "2026-11-07T18:00:00",
        "2026-11-07T18:15:00",
    )


def test_the_boundary_value_is_placed_at_its_push_time_not_at_the_late_read(tmp_path: Path):
    """The plan was late: the slot closes at 18:01 but the counter arrived at 18:00."""
    state = tmp_path / "sampler.json"
    slot = datetime(2026, 11, 7, 17, 45)
    quiet = _reading(100.012, pushed_at=slot)
    for second in range(0, 13 * 60, 30):
        _tick(state, slot + timedelta(seconds=second), quiet)
    end = slot + timedelta(minutes=15)

    closed = _finalize(state, slot, end + timedelta(minutes=1), _reading(100.212, pushed_at=end))

    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_COUNTER
    assert closed["grid_import_kw"] == pytest.approx(0.8, abs=0.001)
    assert closed["grid_import_end"] == "2026-11-07T18:00:00"


def test_a_late_read_of_an_earlier_push_replaces_what_older_reads_said(tmp_path: Path):
    """Shadow reads Prod's feed late: a read at 17:59:50 still shows 100.012, but Prod had
    100.212 from 17:59:40 on. The newer value wins from its push time."""
    state = tmp_path / "sampler.json"
    slot = datetime(2026, 11, 7, 17, 45)
    for second in range(0, 14 * 60 + 30, 30):
        _tick(state, slot + timedelta(seconds=second), _reading(100.012, pushed_at=slot))
    _tick(state, slot + timedelta(minutes=14, seconds=50), _reading(100.012, pushed_at=slot))
    end = slot + timedelta(minutes=15)
    late = _reading(100.212, pushed_at=end - timedelta(seconds=20))

    closed = _finalize(state, slot, end + timedelta(seconds=10), late)

    assert closed["grid_import_kw"] == pytest.approx(0.8, abs=0.001)


def test_a_counter_reset_between_the_boundaries_keeps_the_mean(tmp_path: Path):
    state = tmp_path / "sampler.json"
    slot = datetime(2026, 11, 7, 17, 45)
    _tick(state, slot, _reading(100.012, pushed_at=slot), grid_kw=2.0)
    _tick(state, slot + timedelta(minutes=5), _reading(100.2, pushed_at=None), grid_kw=2.0)
    _tick(state, slot + timedelta(minutes=10), _reading(0.1, pushed_at=None), grid_kw=2.0)

    closed = _finalize(state, slot, slot + timedelta(minutes=15), _reading(0.3, pushed_at=None))

    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_MEAN
    assert closed["grid_import_kw"] == pytest.approx(2.0)


def test_knots_before_the_closed_slot_are_dropped_but_the_boundary_bracket_stays(
    tmp_path: Path,
):
    state = tmp_path / "sampler.json"
    slot = datetime(2026, 11, 7, 17, 45)
    for second in range(0, 15 * 60, 30):
        _tick(state, slot + timedelta(seconds=second), _reading(100.0, pushed_at=None))
    end = slot + timedelta(minutes=15)
    _finalize(state, slot, end, _reading(100.1, pushed_at=None))

    knots = sampler._load_state(str(state))["import_knots"]

    assert knots == [["2026-11-07T18:00:00", 100.1]]


def test_the_default_reader_adds_when_the_import_counter_arrived(monkeypatch):
    from datetime import timezone

    from runtime_store import ehal_push_inbox

    pushed = datetime(2026, 11, 8, 7, 0, 12, tzinfo=timezone.utc)
    ehal_push_inbox.record_push("grid.meter.sens_grid_energy_import", "110.0", now=pushed)

    readings = sampler._with_import_push_time(
        {"grid": {"total": 110.0}}, "grid.meter.sens_grid_energy_import"
    )

    assert readings["grid"][sampler.IMPORT_PUSHED_AT_KEY] == pushed.isoformat()
    assert sampler._parse_push_ts(pushed.isoformat()) == pushed.astimezone().replace(tzinfo=None)


def test_an_outage_before_the_slot_is_not_interpolated_across(tmp_path: Path):
    """Bug (review 2026-11-30): the daemon was down 14:49-15:20, the EV charged 11 kW until
    15:15, then 1 kW flowed. Interpolating 15:15 between 14:49 and 15:20 gave 3.8 kW; the
    window must start at the first value after the restart."""
    state = tmp_path / "sampler.json"
    before = datetime(2026, 11, 7, 14, 49)
    base = 100.012
    _tick(state, before - timedelta(seconds=30), _reading(base, pushed_at=None))
    _tick(state, before, _reading(base, pushed_at=None))
    slot = datetime(2026, 11, 7, 15, 15)
    restart = datetime(2026, 11, 7, 15, 20)
    at_restart = base + 11.0 * 26 / 60 + 1.0 * 5 / 60

    def counter(moment: datetime) -> float:
        return at_restart + 1.0 * (moment - restart).total_seconds() / 3600.0

    moment = restart
    while moment < slot + timedelta(minutes=15):
        _tick(state, moment, _reading(counter(moment), pushed_at=moment), grid_kw=1.0)
        moment += timedelta(seconds=30)
    end = slot + timedelta(minutes=15)

    closed = _finalize(state, slot, end, _reading(counter(end), pushed_at=end))

    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_COUNTER
    assert closed["grid_import_kw"] == pytest.approx(1.0, abs=0.01)
    assert closed["grid_import_start"] == "2026-11-07T15:20:00"
    # The outage stays visible in the record.
    assert closed["grid_import_gap_sec"] == 31 * 60


def test_a_short_window_after_an_outage_keeps_the_mean(tmp_path: Path):
    state = tmp_path / "sampler.json"
    _tick(state, datetime(2026, 11, 7, 14, 0), _reading(100.012, pushed_at=None), grid_kw=2.0)
    slot = datetime(2026, 11, 7, 15, 15)
    for second in (12 * 60, 12 * 60 + 30, 13 * 60):
        _tick(state, slot + timedelta(seconds=second), _reading(100.512, pushed_at=None), grid_kw=2.0)

    closed = _finalize(state, slot, slot + timedelta(minutes=15), _reading(100.612, pushed_at=None))

    assert closed["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_MEAN
