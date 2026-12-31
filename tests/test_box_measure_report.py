"""Evaluation of Earnie-Box measurement runs (scripts/box_measure_report.py)."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from scripts import box_measure_report as bmr

START = 1_765_600_000  # 2025-12-13T04:26:40Z
HOUR = 3600


def _write_stage(
    root: Path,
    *,
    hours: float = 24,
    sectors_written: int = 2_000_000,
    writes: int = 50_000,
    fs_kb: int = 1_200_000,
    mem_available_kb: tuple[int, ...] = (1_000_000, 600_000, 900_000),
    throttled: str = "0x0",
    end: bool = True,
    earnie_utc_offset: str | None = "+0100",
    earnie_utc_offset_end: str | None = None,
) -> Path:
    stage = root / "C-test"
    stage.mkdir()
    end_epoch = START + int(hours * HOUR)
    meta = {
        "stage": "C",
        "model": "Raspberry Pi 5 Model B Rev 1.0",
        "page_size": 16384,
        "interval_sec": 60,
        "start_epoch": START,
        "end_epoch": end_epoch if end else None,
        "utc_offset": "+0000",
        "earnie_utc_offset": earnie_utc_offset,
        "earnie_utc_offset_end": earnie_utc_offset_end,
        "tools": {"docker": True, "pidstat": True, "fatrace": True, "vcgencmd": True, "curl": True},
    }
    (stage / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    header = (
        "epoch,reads_completed,sectors_read,writes_completed,sectors_written,fs_lifetime_kb,"
        "mem_total_kb,mem_available_kb,swap_total_kb,swap_free_kb,psi_some_avg10,psi_full_avg10,"
        "temp_c,throttled\n"
    )
    rows = []
    n = len(mem_available_kb)
    for i, avail in enumerate(mem_available_kb):
        epoch = START + int(i * hours * HOUR / (n - 1))
        frac = i / (n - 1)
        rows.append(
            f"{epoch},10,100,{int(writes * frac)},{int(sectors_written * frac)},{int(fs_kb * frac)},"
            f"2000000,{avail},0,0,{0.5 * i},0.00,{50 + i},{throttled}\n"
        )
    (stage / "samples.csv").write_text(header + "".join(rows), encoding="utf-8")
    return stage


def _write_recorder(stage: Path, solver_records: list[list[dict]], *, offset_hours: float = 1) -> None:
    rec = stage / "recorder"
    rec.mkdir()
    lines = []
    for i, records in enumerate(solver_records):
        epoch = START + int((offset_hours + i * 0.25) * HOUR)
        from datetime import datetime, timedelta, timezone

        local = datetime.fromtimestamp(epoch, tz=timezone(timedelta(hours=1))).replace(tzinfo=None)
        lines.append(json.dumps({"timestamp": local.isoformat(timespec="seconds"), "outputs": {"solver": records}}))
    with gzip.open(rec / "cycles_2025-12-13.jsonl.gz", "wt", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def test_write_load_is_scaled_to_one_day(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path, hours=12, sectors_written=1_000_000, writes=40_000, fs_kb=600_000)
    report = bmr.analyze_stage(stage)
    assert report.device_bytes_per_day == pytest.approx(1_000_000 * 512 * 2)
    assert report.device_write_ops_per_day == pytest.approx(80_000)
    assert report.fs_bytes_per_day == pytest.approx(600_000 * 1024 * 2)
    assert any("shorter than 24 h" in note for note in report.notes)


def test_memory_minimum_and_throttling(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path, throttled="0x50000")
    report = bmr.analyze_stage(stage)
    assert report.mem_available_min_mb == pytest.approx(600_000 / 1024)
    assert report.mem_available_min_fraction == pytest.approx(0.3)
    assert report.throttled_flags == 0x50000
    assert report.temp_max_c == 52


def _add_counters(stage: Path, *rows: str) -> None:
    path = stage / "samples.csv"
    header, *samples = path.read_text(encoding="utf-8").splitlines()
    names = "swap_in_pages,swap_out_pages,major_faults,cpu_system_ticks,kswapd_ticks"
    lines = [f"{header},{names}", *(f"{old},{new}" for old, new in zip(samples, rows, strict=True))]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    meta = json.loads((stage / "meta.json").read_text(encoding="utf-8"))
    (stage / "meta.json").write_text(json.dumps({**meta, "clk_tck": 100}), encoding="utf-8")


def test_swap_counters_are_scaled_to_one_day(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path, hours=12)
    _add_counters(stage, "100,200,10,5000,300", "100,900,20,6000,400", "1100,2200,60,15000,1300")
    report = bmr.analyze_stage(stage)
    assert report.swap_in_bytes_per_day == pytest.approx(1000 * 16384 * 2)
    assert report.swap_out_bytes_per_day == pytest.approx(2000 * 16384 * 2)
    assert report.swap_in_interval_share == pytest.approx(0.5)
    assert report.major_faults_per_day == pytest.approx(100)
    assert report.cpu_system_sec_per_day == pytest.approx(200)
    assert report.kswapd_cpu_sec_per_day == pytest.approx(20)
    text = bmr.format_markdown([report], None)
    assert "swapped in 32.8 MB/day, out 65.5 MB/day; intervals with swap-in: 50%" in text
    assert "CPU time of kswapd: 20 s/day" in text


def _swap_stage(root: Path, name: str, pages_in: int, pages_out: int, *, hours: float = 24) -> Path:
    parent = root / name
    parent.mkdir()
    stage = _write_stage(parent, hours=hours)
    _add_counters(stage, "0,0,0,0,0", "0,0,0,0,0", f"{pages_in},{pages_out},0,0,0")
    return stage


@pytest.mark.parametrize(
    ("small", "large", "verdict"),
    [
        ((400, 600), (800, 1200), "PASS"),
        ((400, 600), (800, 1201), "CHECK"),
        ((0, 0), (0, 0), "PASS"),
        ((0, 0), (0, 1), "CHECK"),
    ],
)
def test_swap_is_judged_against_the_baseline(
    tmp_path: Path, small: tuple[int, int], large: tuple[int, int], verdict: str
) -> None:
    baseline = bmr.analyze_stage(_swap_stage(tmp_path, "small", *small))
    report = bmr.analyze_stage(_swap_stage(tmp_path, "large", *large))
    verdicts = {name: v for name, v, _ in bmr.acceptance(report, None, baseline)}
    assert verdicts["swap <= 2x baseline"] == verdict


@pytest.mark.parametrize(("hours", "shown"), [(0.25, "(C, 0.2 h, extrapolated)"), (24, "(C, 24.0 h)")])
def test_swap_verdict_shows_the_length_of_the_baseline(tmp_path: Path, hours: float, shown: str) -> None:
    baseline = bmr.analyze_stage(_swap_stage(tmp_path, "small", 400, 600, hours=hours))
    report = bmr.analyze_stage(_swap_stage(tmp_path, "large", 400, 600))
    details = {name: detail for name, _, detail in bmr.acceptance(report, None, baseline)}
    assert shown in details["swap <= 2x baseline"]


def test_swap_without_counters_is_not_applicable(tmp_path: Path) -> None:
    with_counters = bmr.analyze_stage(_swap_stage(tmp_path, "new", 1, 1))
    without = bmr.analyze_stage(_write_stage(tmp_path))
    for report, baseline in ((with_counters, without), (without, with_counters)):
        rows = {name: (v, detail) for name, v, detail in bmr.acceptance(report, None, baseline)}
        assert rows["swap <= 2x baseline"][0] == "n/a"
        assert "no swap counters" in rows["swap <= 2x baseline"][1]


def test_main_compares_swap_with_the_baseline(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    small, large = _swap_stage(tmp_path, "small", 1, 1), _swap_stage(tmp_path, "large", 9, 9)
    assert bmr.main([str(large), "--swap-baseline", str(small)]) == 0
    assert "| swap <= 2x baseline | CHECK |" in capsys.readouterr().out


def test_run_without_swap_counters_is_still_readable(tmp_path: Path) -> None:
    report = bmr.analyze_stage(_write_stage(tmp_path))
    assert report.swap_in_bytes_per_day is None
    assert report.kswapd_cpu_sec_per_day is None
    assert any("no swap counters" in note for note in report.notes)
    assert "swapped in" not in bmr.format_markdown([report], None)


def test_collector_header_matches_the_columns_of_the_report() -> None:
    script = (Path(bmr.__file__).parent / "box_measure" / "collect.sh").read_text(encoding="utf-8")
    header = next(line for line in script.splitlines() if line.startswith('echo "epoch,reads_completed'))
    for name in ("swap_in_pages", "swap_out_pages", "major_faults", "cpu_system_ticks", "kswapd_ticks"):
        assert name in header
    assert '"clk_tck"' in script


def test_unfinished_run_is_rejected(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path, end=False)
    with pytest.raises(bmr.MeasureError, match="not finished"):
        bmr.analyze_stage(stage)


def test_recorder_solver_records_inside_window(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    exact = {"stage": "strict", "final_status": "Optimal", "strict_elapsed_sec": 1.0, "strict_time_limit_hit": False}
    slow = {"stage": "gap", "final_status": "Optimal", "strict_elapsed_sec": 5.0, "strict_time_limit_hit": True}
    _write_recorder(stage, [[exact], [exact, slow], [exact]])
    report = bmr.analyze_stage(stage)
    assert report.solves == 4
    assert report.time_limit_hits == 1
    assert report.inexact_solves == 1
    assert report.solve_elapsed["max"] == 5.0
    assert report.solve_elapsed["p50"] == 1.0


def test_single_run_records_count_only_unproven_stops(tmp_path: Path) -> None:
    """Of the ``single_run`` records only those with an unproven stop count as not exact."""
    stage = _write_stage(tmp_path)
    optimal = {"stage": "single_run", "stop": "optimal", "elapsed_sec": 0.03, "final_status": "Optimal"}
    quality = {"stage": "single_run", "stop": "quality", "elapsed_sec": 1.2, "final_status": "Optimal"}
    limit = {"stage": "single_run", "stop": "limit", "elapsed_sec": 5.0, "final_status": "Optimal"}
    _write_recorder(stage, [[optimal], [optimal], [quality], [limit]])
    report = bmr.analyze_stage(stage)
    assert report.solves == 4
    assert report.inexact_solves == 2
    assert report.time_limit_hits == 1
    assert report.solve_elapsed["max"] == 5.0
    verdicts = {c: v for c, v, _ in bmr.acceptance(report, None)}
    assert verdicts["not exact <= 5 %"] == "FAIL"


def test_all_optimal_single_run_records_pass(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    optimal = {"stage": "single_run", "stop": "optimal", "elapsed_sec": 0.03, "final_status": "Optimal"}
    _write_recorder(stage, [[optimal]] * 4)
    report = bmr.analyze_stage(stage)
    verdicts = {c: v for c, v, _ in bmr.acceptance(report, None)}
    assert report.inexact_solves == 0
    assert verdicts["not exact <= 5 %"] == "PASS"
    assert verdicts["solve p95 < 3 s"] == "PASS"


def test_strict_unlimited_counts_as_exact(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    _write_recorder(stage, [[{"stage": "strict_unlimited", "final_status": "Optimal", "strict_elapsed_sec": 2.0}]])
    report = bmr.analyze_stage(stage)
    assert report.solves == 1
    assert report.inexact_solves == 0
    assert report.solve_elapsed["max"] == 2.0


def test_unknown_solver_stage_fails_loud(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    _write_recorder(stage, [[{"stage": "future_mode", "elapsed_sec": 0.1}]])
    with pytest.raises(bmr.MeasureError, match="future_mode"):
        bmr.analyze_stage(stage)


@pytest.mark.parametrize(
    "record",
    [
        {"stage": "single_run", "stop": "optimal", "elapsed_sec": 0.02, "final_status": "Infeasible"},
        {"stage": "strict", "strict_elapsed_sec": 0.02, "final_status": "Infeasible"},
        {"stage": "strict_unlimited", "strict_elapsed_sec": 0.02, "final_status": "Infeasible"},
    ],
    ids=lambda record: record["stage"],
)
def test_solve_without_a_plan_is_not_exact(tmp_path: Path, record: dict) -> None:
    stage = _write_stage(tmp_path)
    _write_recorder(stage, [[record]])
    report = bmr.analyze_stage(stage)
    assert report.inexact_solves == 1
    verdicts = {c: v for c, v, _ in bmr.acceptance(report, None)}
    assert verdicts["not exact <= 5 %"] == "FAIL"


@pytest.mark.parametrize(
    "record",
    [
        {"stage": "future_mode", "elapsed_sec": 0.1, "final_status": "Optimal"},
        {"elapsed_sec": 0.1, "final_status": "Optimal"},
        {"stage": "single_run", "stop": "optimal", "elapsed_sec": 0.1},
    ],
    ids=["unknown stage", "no stage", "no final_status"],
)
def test_main_reports_an_unreadable_solver_record(tmp_path: Path, capsys, record: dict) -> None:
    stage = _write_stage(tmp_path)
    _write_recorder(stage, [[record]])
    assert bmr.main([str(stage)]) == 1
    assert "box_measure_report: C: solver record" in capsys.readouterr().err


def test_recorder_entries_outside_window_are_ignored(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path, hours=24)
    _write_recorder(stage, [[{"stage": "strict", "final_status": "Optimal", "strict_elapsed_sec": 1.0}]], offset_hours=30)
    report = bmr.analyze_stage(stage)
    assert report.solves == 0


def test_recorder_window_uses_container_offset_not_host(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    _write_recorder(stage, [[{"stage": "strict", "final_status": "Optimal", "strict_elapsed_sec": 1.0}]], offset_hours=-0.5)
    report = bmr.analyze_stage(stage)
    assert report.solves == 0


def test_recorder_without_container_offset_fails_loud(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path, earnie_utc_offset=None)
    _write_recorder(stage, [[{"stage": "strict", "final_status": "Optimal", "strict_elapsed_sec": 1.0}]])
    with pytest.raises(bmr.MeasureError, match="earnie_utc_offset"):
        bmr.analyze_stage(stage)


def test_offset_change_during_run_is_noted(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path, earnie_utc_offset_end="+0200")
    _write_recorder(stage, [[{"stage": "strict", "final_status": "Optimal", "strict_elapsed_sec": 1.0}]])
    report = bmr.analyze_stage(stage)
    assert any("DST" in note for note in report.notes)


def test_parse_utc_offset_rejects_garbage() -> None:
    assert bmr.parse_utc_offset("-0530").utcoffset(None).total_seconds() == -(5 * 3600 + 30 * 60)
    with pytest.raises(bmr.MeasureError):
        bmr.parse_utc_offset("CET")


def test_truncated_recorder_file_keeps_complete_entries(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    record = {"stage": "strict", "final_status": "Optimal", "strict_elapsed_sec": 1.0}
    _write_recorder(stage, [[record], [record]])
    path = stage / "recorder" / "cycles_2025-12-13.jsonl.gz"
    whole = path.read_bytes()
    with gzip.open(path, "ab") as fh:
        fh.write(b"x" * 10)
    path.write_bytes(path.read_bytes()[:-6])
    assert len(path.read_bytes()) > len(whole)
    report = bmr.analyze_stage(stage)
    assert report.solves == 2
    assert any("truncated" in note for note in report.notes)


def test_docker_lines_without_mem_usage_are_skipped_with_note(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    lines = [
        {"epoch": START, "stats": {"Name": "earnie-box", "MemUsage": "300MiB / 1.9GiB"}},
        {"epoch": START, "stats": {"Name": "openems_edge_box"}},
    ]
    (stage / "docker_stats.jsonl").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    report = bmr.analyze_stage(stage)
    assert report.container_mem_peak_mb == {"earnie-box": 300}
    assert any("skipped" in note for note in report.notes)


def test_cycle_phases(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    rows = [{"slot": "s", "phases_sec": {"milp_live": v, "total": v + 1}} for v in (1.0, 2.0, 3.0)]
    (stage / "cycles.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    report = bmr.analyze_stage(stage)
    assert report.cycles == 3
    assert report.phase_stats["milp_live"]["p50"] == 2.0
    assert report.phase_stats["total"]["max"] == 4.0


def test_docker_and_process_peaks(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    lines = [
        {"epoch": START, "stats": {"Name": "earnie-box", "MemUsage": "300MiB / 1.9GiB"}},
        {"epoch": START + 60, "stats": {"Name": "earnie-box", "MemUsage": "512MiB / 1.9GiB"}},
        {"epoch": START + 60, "stats": {"Name": "openems_edge", "MemUsage": "1.5GiB / 1.9GiB"}},
    ]
    (stage / "docker_stats.jsonl").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    (stage / "proc_mem.csv").write_text(
        "epoch,name,pid,vmrss_kb,vmhwm_kb\n"
        f"{START},earnie_main,10,200000,400000\n"
        f"{START + 60},earnie_main,10,210000,409600\n",
        encoding="utf-8",
    )
    report = bmr.analyze_stage(stage)
    assert report.container_mem_peak_mb == {"earnie-box": 512, "openems_edge": 1536}
    assert report.process_hwm_mb == {"earnie_main": 400}


def test_parse_size_units() -> None:
    assert bmr.parse_size("1.5GiB") == 1.5 * 1024**3
    assert bmr.parse_size("200kB") == 200_000
    with pytest.raises(bmr.MeasureError):
        bmr.parse_size("12 parsecs")


def test_parse_pidstat_sums_per_command() -> None:
    text = (
        "# Time   UID  PID  kB_rd/s  kB_wr/s  kB_ccwr/s  iodelay  Command\n"
        " 1765600000  0  10  0.00  2.00  0.00  0  python3\n"
        " 1765600060  0  10  0.00  4.00  0.00  0  python3\n"
        " 10:00:00 AM  0  20  0.00  1.00  0.00  0  java\n"
    )
    assert bmr.parse_pidstat(text, 60) == {"python3": 360.0, "java": 60.0}


def test_parse_fatrace_counts_writes_per_path() -> None:
    text = (
        "10:00:00.000001 python3(10): W /opt/earnie-box/earnie_env/runtime/pv_counter_state.json\n"
        "10:01:00.000001 python3(10): CW /opt/earnie-box/earnie_env/runtime/pv_counter_state.json\n"
        "10:01:00.000002 java(20): W /var/lib/docker/volumes/x/data/rrd4j\n"
        "10:01:00.000003 java(20): R /ignored\n"
    )
    counts = bmr.parse_fatrace(text)
    assert counts == {
        "/opt/earnie-box/earnie_env/runtime/pv_counter_state.json": 2,
        "/var/lib/docker/volumes/x/data/rrd4j": 1,
    }


def test_edge_cycle_outliers(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path)
    (stage / "edge_cycle.csv").write_text(
        "epoch,value\n" + "".join(f"{START + i},{v}\n" for i, v in enumerate([1000, 1000, 1010, 2500])),
        encoding="utf-8",
    )
    report = bmr.analyze_stage(stage)
    assert report.edge_cycle["over_2x_median"] == 1


def test_acceptance_verdicts(tmp_path: Path) -> None:
    stage = _write_stage(tmp_path, sectors_written=2_000_000, mem_available_kb=(1_000_000, 400_000, 900_000))
    exact = {"stage": "strict", "final_status": "Optimal", "strict_elapsed_sec": 1.0}
    _write_recorder(stage, [[exact]] * 20)
    report = bmr.analyze_stage(stage)
    verdicts = {name: verdict for name, verdict, _ in bmr.acceptance(report, endurance_tbw=40)}
    assert verdicts["SD lifetime >= 10 y"] == "PASS"
    assert not any("MemAvailable" in name for name in verdicts)
    assert verdicts["swap <= 2x baseline"] == "n/a"
    assert verdicts["solve p95 < 3 s"] == "PASS"
    assert verdicts["not exact <= 5 %"] == "PASS"
    assert verdicts["Edge cycle <= 2x median"] == "n/a"
    assert verdicts["no throttling"] == "PASS"


def test_acceptance_without_endurance_is_not_applicable(tmp_path: Path) -> None:
    report = bmr.analyze_stage(_write_stage(tmp_path))
    verdicts = {name: verdict for name, verdict, _ in bmr.acceptance(report, endurance_tbw=None)}
    assert verdicts["SD lifetime >= 10 y"] == "n/a"


def test_main_prints_markdown_and_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    stage = _write_stage(tmp_path)
    assert bmr.main([str(stage), "--endurance-tbw", "40"]) == 0
    text = capsys.readouterr().out
    assert "## Stage C" in text
    assert "Acceptance (proposed criteria)" in text
    assert bmr.main([str(stage), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["name"] == "C"


def test_main_reports_missing_meta(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    assert bmr.main([str(empty)]) == 1
    assert "meta.json missing" in capsys.readouterr().err
