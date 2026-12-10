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
        _tick(state, slot + timedelta(seconds=second), quiet, grid_kw=0.8)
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
        _tick(state, slot + timedelta(seconds=second), _reading(100.012, pushed_at=slot), 0.8)
    _tick(state, slot + timedelta(minutes=14, seconds=50), _reading(100.012, pushed_at=slot), 0.8)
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


_IMPORT_ID = "grid.meter.sens_grid_energy_import"


def _energy_kwh(moment: datetime, peak: datetime) -> float:
    """Import counter: 1.5 kW, 7 kW in the quarter hour from ``peak``, then 1.5 kW again."""
    base = datetime(2026, 11, 7, 17, 0)
    hours = lambda a, b: max((min(moment, b) - a).total_seconds(), 0.0) / 3600.0  # noqa: E731
    end = peak + timedelta(minutes=15)
    return 100.0 + 1.5 * hours(base, peak) + 7.0 * hours(peak, end) + 1.5 * hours(end, moment)


def _closed_slots_of_a_slow_counter(tmp_path: Path, phase_s: int) -> dict[datetime, dict]:
    """HA integration reporting every 2 minutes, the carrier repeating it every 10 s."""
    from runtime_store import ehal_push_inbox

    state = tmp_path / "sampler.json"
    peak = datetime(2026, 11, 7, 18, 0)
    start = datetime(2026, 11, 7, 17, 30)
    sensor = round(_energy_kwh(start, peak), 3)
    closed: dict[datetime, dict] = {}
    for step in range(0, 65 * 6):
        moment = start + timedelta(seconds=10 * step)
        if (moment - start).total_seconds() % 120 == phase_s:  # the integration reports
            sensor = round(_energy_kwh(moment, peak), 3)
        ehal_push_inbox.record_push(_IMPORT_ID, f"{sensor:.3f}", now=moment.astimezone(timezone.utc))
        reading = sampler._with_import_push_time(
            {"grid": {"total": sensor, "total_neg": 5.0}}, _IMPORT_ID
        )
        second_in_slot = (moment.minute % 15) * 60 + moment.second
        if moment.second % 30 == 0 and not 14 * 60 <= second_in_slot < 14 * 60 + 110:
            in_peak = peak <= moment < peak + timedelta(minutes=15)
            _tick(state, moment, reading, grid_kw=7.0 if in_peak else 1.5)
        if second_in_slot == 110 and moment - timedelta(minutes=15) >= start:
            slot = moment.replace(second=0) - timedelta(minutes=16)
            closed[slot] = _finalize(state, slot, moment, reading)

    return closed


def test_a_counter_that_reports_every_two_minutes_keeps_its_import_in_its_quarter_hour(
    tmp_path: Path,
):
    """HA integration reporting every 2 minutes, the carrier repeating it every 10 s.

    The repeats made each read claim the counter stood still up to the read, so the import
    of up to two minutes before a boundary landed in the next quarter hour (6.23 instead of 7 kW
    in the peak quarter hour, 2.27 instead of 1.5 kW after it). The reads now count from the change time, one change interval back.
    """
    # The integration reports at 18:01:10, 18:03:10, …: 70 s after the peak's start.
    closed = _closed_slots_of_a_slow_counter(tmp_path, phase_s=70)
    peak = datetime(2026, 11, 7, 18, 0)

    assert closed[peak]["grid_import_source"] == sampler.GRID_IMPORT_SOURCE_COUNTER
    assert closed[peak]["grid_import_kw"] == pytest.approx(7.0, abs=0.3)
    assert closed[peak - timedelta(minutes=15)]["grid_import_kw"] == pytest.approx(1.5, abs=0.3)
    assert closed[peak + timedelta(minutes=15)]["grid_import_kw"] == pytest.approx(1.5, abs=0.3)


def test_the_inbox_tracks_when_a_repeated_value_changed_and_how_often():
    from runtime_store import ehal_push_inbox

    t0 = datetime(2026, 11, 7, 17, 0, tzinfo=timezone.utc)
    for second in range(0, 400, 10):  # repeated every 10 s, a new value every 120 s
        value = 100.0 + 0.1 * (second // 120)
        ehal_push_inbox.record_push(_IMPORT_ID, f"{value:.3f}", now=t0 + timedelta(seconds=second))

    changed_at, interval_s = ehal_push_inbox.push_change_info(_IMPORT_ID)

    assert changed_at == (t0 + timedelta(seconds=360)).isoformat()
    assert interval_s == pytest.approx(120.0)
    assert ehal_push_inbox.push_last_ts(_IMPORT_ID) == (t0 + timedelta(seconds=390)).isoformat()


def test_without_a_known_change_interval_a_read_places_only_the_change():
    state = {"import_knots": []}
    changed = datetime(2026, 11, 7, 17, 50)
    grid = {
        "total": 100.5,
        sampler.IMPORT_PUSHED_AT_KEY: _pushed(changed + timedelta(minutes=2)),
        sampler.IMPORT_CHANGED_AT_KEY: _pushed(changed),
        sampler.IMPORT_CHANGE_INTERVAL_KEY: None,
    }

    sampler._note_import_knot(state, moment=changed + timedelta(minutes=2), readings={"grid": grid})

    assert sampler._import_knots(state) == [(changed, 100.5)]


def test_shadow_reads_the_change_time_from_prods_feed(monkeypatch):
    """Shadow places its counter reads by Prod's change tracking, carried in the feed."""
    from runtime_store import loxone_push_shadow_feed as feed
    from runtime_store.shadow import hooks
    from runtime_store.shadow import mode

    stored: dict[str, dict] = {}

    def record_transport(key, *, ok, payload=None, **_):
        stored[key] = {"ok": ok, "payload": payload, "ts": "2026-11-07T17:02:10+00:00"}

    monkeypatch.setattr(hooks, "record_transport", record_transport)
    feed._record_push_to_shadow_feed(
        _IMPORT_ID,
        "100.300",
        parse_ok=True,
        changed_ts="2026-11-07T17:02:00+00:00",
        change_ema_s=120.0,
    )
    monkeypatch.setattr(mode, "is_shadow_mode", lambda: True)
    monkeypatch.setattr(hooks, "lookup_record", lambda key, **_: stored.get(key))

    row = feed._inbox_row_from_shadow_feed(_IMPORT_ID)

    assert row["changed_ts"] == "2026-11-07T17:02:00+00:00"
    assert row["change_ema_s"] == 120.0
    assert row["last_ts"] == "2026-11-07T17:02:10+00:00"


def test_an_inbox_row_from_before_the_change_tracking_waits_for_a_real_change():
    """After the upgrade the first push repeats a value that may have changed minutes ago:
    no change time until the value changes, so the sampler keeps the push-time knots and warns."""
    from runtime_store import ehal_push_inbox

    t0 = datetime(2026, 11, 7, 17, 0, tzinfo=timezone.utc)
    ehal_push_inbox.record_push(_IMPORT_ID, "100.000", now=t0)
    for key in ("changed_ts", "change_ema_s"):
        ehal_push_inbox._memory[_IMPORT_ID].pop(key, None)  # as loaded from an older file

    ehal_push_inbox.record_push(_IMPORT_ID, "100.000", now=t0 + timedelta(seconds=10))
    assert ehal_push_inbox.push_change_info(_IMPORT_ID) == (None, None)

    ehal_push_inbox.record_push(_IMPORT_ID, "100.100", now=t0 + timedelta(seconds=20))
    assert ehal_push_inbox.push_change_info(_IMPORT_ID) == (
        (t0 + timedelta(seconds=20)).isoformat(),
        None,
    )
