"""scripts/evaluate_grid_counter_mean.py: grid sample mean vs counter per quarter hour."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import evaluate_grid_counter_mean as ev

UTC = timezone.utc
START = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def _feed_rows(*, power_kw: float, counter_kw: float, minutes: int = 45) -> list[dict]:
    """Power pushed every 5 s, import counter every 1 s, export every 10 s (as in Prod)."""
    rows: list[dict] = []
    for sec in range(0, minutes * 60 + 1):
        at = START + timedelta(seconds=sec)
        ts = at.strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(
            {
                "key": "loxone:io:grid.meter.sens_grid_energy_import",
                "ts": ts,
                "ok": True,
                "payload": {"LL": {"value": f"{1000.0 + counter_kw * sec / 3600.0:.3f}"}},
            }
        )
        if sec % 5 == 0:
            rows.append(
                {
                    "key": "loxone:io:grid.meter.sens_grid_power_active",
                    "ts": ts,
                    "ok": True,
                    "payload": {"LL": {"value": str(power_kw)}},
                }
            )
        if sec % 10 == 0:
            rows.append(
                {
                    "key": "loxone:io:grid.meter.sens_grid_energy_export",
                    "ts": ts,
                    "ok": True,
                    "payload": {"LL": {"value": "600.236"}},
                }
            )
    rows.append({"key": "loxone:io:sens_grid_power_active", "ts": "2026-12-09T10:00:00Z",
                 "ok": True, "payload": {"LL": {"value": "-9.0"}}})
    return rows


def _write_feed(folder: Path, rows: list[dict]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "feed-2026-12-09.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    return folder


def test_feed_builds_gapless_samples_and_a_matching_counter_passes(tmp_path: Path):
    folder = _write_feed(tmp_path / "feed", _feed_rows(power_kw=2.0, counter_kw=2.0))
    samples = ev.samples_from_feed(ev.read_feed_pushes(folder), interval_s=30)
    assert samples[0].at == START + timedelta(seconds=30)
    assert {s.grid_kw for s in samples} == {2.0}  # the bare house-wide key is not the grid
    results, skipped = ev.evaluate(samples)
    # 10:00 lacks a knot before its start; 10:15 and 10:30 are complete; 10:45 has no end.
    assert [r.start for r in results] == [START + timedelta(minutes=15), START + timedelta(minutes=30)]
    assert skipped == {"few_samples": 1, "no_counter": 1}
    for r in results:
        assert r.sample_count == 30
        assert r.max_step_s == pytest.approx(30.0)
        assert r.counter_kw == pytest.approx(2.0, abs=0.01)
        assert not r.mismatch


def test_counter_far_from_the_mean_is_a_mismatch(tmp_path: Path):
    folder = _write_feed(tmp_path / "feed", _feed_rows(power_kw=0.6, counter_kw=2.4))
    results, _ = ev.evaluate(ev.samples_from_feed(ev.read_feed_pushes(folder), interval_s=30))
    assert results and all(r.mismatch for r in results)
    assert results[0].diff_kw == pytest.approx(1.8, abs=0.01)
    lines = ev.summary_lines(results, {"few_samples": 0, "no_counter": 0}, worst=1, tz=None)
    assert any("mismatch (counter_mean_mismatch): 2 of 2" in line for line in lines)
    assert lines[-1].endswith("MISMATCH")


def test_sample_log_uses_local_ts_and_utc_push_times(tmp_path: Path):
    """The raw log's ts is local (CET here, UTC+1); push times are UTC."""
    folder = tmp_path / "power_samples"
    folder.mkdir()
    vienna = ZoneInfo("Europe/Vienna")
    lines = []
    for sec in range(0, 20 * 60, 30):
        at = START + timedelta(seconds=sec)
        local = at.astimezone(vienna).replace(tzinfo=None)
        pushed = (at - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines.append(
            {
                "ts": local.isoformat(timespec="seconds"),
                "grid_kw": 4.0,
                "grid_power_pushed_at": pushed,
                "grid_import_total_kwh": round(2000.0 + 4.0 * (sec - 5) / 3600.0, 3),
                "grid_import_pushed_at": pushed,
                "grid_export_total_kwh": None,
                "grid_export_pushed_at": None,
                "clock_skew_sec": None,
            }
        )
    (folder / "2026-12-09.jsonl").write_text(
        "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
    )
    samples = ev.read_sample_log(folder, tz=vienna)
    assert samples[0].at == START
    results, _ = ev.evaluate(samples)
    assert len(results) == 1
    assert results[0].start == START
    assert results[0].counter_kw == pytest.approx(4.0, abs=0.01)
    assert not results[0].mismatch


def test_interpolation_needs_close_knots_on_both_sides():
    knots = [(START, 10.0), (START + timedelta(seconds=60), 11.0)]
    assert ev.interpolate(knots, START + timedelta(seconds=30)) == pytest.approx(10.5)
    assert ev.interpolate(knots, START - timedelta(seconds=1)) is None
    far = [(START, 10.0), (START + timedelta(seconds=300), 11.0)]
    assert ev.interpolate(far, START + timedelta(seconds=150)) is None


def test_sample_log_needs_a_time_zone(tmp_path: Path, capsys):
    with pytest.raises(SystemExit):
        ev.main(["--samples-dir", str(tmp_path)])
    assert "--tz" in capsys.readouterr().err


def test_main_writes_the_csv(tmp_path: Path, capsys):
    folder = _write_feed(tmp_path / "feed", _feed_rows(power_kw=2.0, counter_kw=2.0))
    out = tmp_path / "slots.csv"
    assert ev.main(["--feed-dir", str(folder), "--csv", str(out)]) == 0
    assert "slots evaluated: 2" in capsys.readouterr().out
    rows = out.read_text(encoding="utf-8").splitlines()
    assert rows[0].startswith("slot_start_utc,")
    assert len(rows) == 3
