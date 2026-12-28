"""Tests for reordering, durations and the snapshot of scripts.suite_queue."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from scripts import suite_queue as tq


@pytest.fixture
def qdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "queue"
    directory.mkdir()
    monkeypatch.setenv(tq.QUEUE_DIR_ENV, str(directory))
    monkeypatch.delenv(tq.HELD_ENV, raising=False)
    monkeypatch.delenv(tq.DISABLE_ENV, raising=False)
    return directory


def _ticket(directory: Path, name: str, **extra: object) -> Path:
    data = {"pid": os.getpid(), "label": f"pytest {name} [Earnie]", "cwd": f"/{name}", "created": 1.0,
            "running_since": None, "reorderable": True, **extra}
    path = directory / f"{name}{tq.TICKET_SUFFIX}"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _ids(directory: Path) -> list[str]:
    return [t.id for t in tq.live_tickets(directory)]


@pytest.mark.parametrize(
    ("ticket", "direction", "expected"),
    [
        ("3", "up", ["0", "1", "3", "2"]),
        ("1", "down", ["0", "2", "1", "3"]),
        ("3", "first", ["0", "3", "1", "2"]),
        ("1", "last", ["0", "2", "3", "1"]),
        ("1", "up", ["0", "1", "2", "3"]),
        ("3", "down", ["0", "1", "2", "3"]),
    ],
)
def test_move_keeps_running_first(qdir: Path, ticket: str, direction: str, expected: list[str]) -> None:
    _ticket(qdir, "0", running_since=time.time())
    for name in "123":
        _ticket(qdir, name)
    tq.move(ticket, direction)
    assert _ids(qdir) == expected


def test_new_run_joins_behind_ordered_runs(qdir: Path) -> None:
    for name in "12":
        _ticket(qdir, name)
    tq.move("2", "first")
    _ticket(qdir, "3")
    assert _ids(qdir) == ["2", "1", "3"]


def test_running_run_stays_first_when_ranked_last(qdir: Path) -> None:
    for name in "12":
        _ticket(qdir, name)
    tq.move("2", "first")
    _ticket(qdir, "1", running_since=time.time())
    assert _ids(qdir) == ["1", "2"]


def test_old_ticket_restores_fifo_and_blocks_moves(qdir: Path) -> None:
    for name in "12":
        _ticket(qdir, name)
    tq.move("2", "first")
    _ticket(qdir, "3", reorderable=False)
    assert _ids(qdir) == ["1", "2", "3"]
    assert tq.snapshot()["reorder"] is False
    with pytest.raises(tq.QueueOrderError, match="/3"):
        tq.move("2", "last")


def test_move_rejects_running_unknown_and_bad_direction(qdir: Path) -> None:
    _ticket(qdir, "1", running_since=time.time())
    _ticket(qdir, "2")
    for ticket_id, direction in (("1", "last"), ("9", "up"), ("2", "sideways")):
        with pytest.raises(tq.QueueOrderError):
            tq.move(ticket_id, direction)
    assert not (qdir / tq.ORDER_NAME).exists()


def test_moved_run_waits_for_the_run_ranked_first(qdir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.StringIO()
    later = "99999999999999999999-later"

    def leave(_seconds: float) -> None:
        (qdir / f"{later}{tq.TICKET_SUFFIX}").unlink()

    _ticket(qdir, later)
    (qdir / tq.ORDER_NAME).write_text(json.dumps([later]), encoding="utf-8")
    monkeypatch.setattr(tq.time, "sleep", leave)
    with tq.queued_slot("mine [Earnie]", out=out):
        assert "position 2/2" in out.getvalue()
        assert f"ahead: pytest {later}" in out.getvalue()


def test_slot_records_session_and_duration(qdir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(tq.SESSION_ENV, "local_abc")
    with tq.queued_slot("suite [Earnie]", out=io.StringIO()):
        run = tq.snapshot()["runs"][0]
        assert (run["session"], run["reorderable"], run["kind"]) == ("local_abc", True, "suite")
    assert tq.estimate_seconds(qdir, "suite") is not None


def test_failed_block_records_no_duration(qdir: Path) -> None:
    with pytest.raises(KeyboardInterrupt), tq.queued_slot("suite [Earnie]", out=io.StringIO()):
        raise KeyboardInterrupt
    assert tq.estimate_seconds(qdir, "suite") is None


def test_unreadable_history_warns_and_keeps_the_run(qdir: Path) -> None:
    (qdir / tq.HISTORY_NAME).write_text("{}", encoding="utf-8")
    out = io.StringIO()
    with tq.queued_slot("suite [Earnie]", out=out):
        pass
    assert "duration not recorded" in out.getvalue()
    assert tq.live_tickets(qdir) == []


def test_snapshot_expected_end_accumulates_until_unknown(qdir: Path) -> None:
    now = time.time()
    _ticket(qdir, "1", label="a [X]", running_since=now - 40)
    _ticket(qdir, "2", label="b [X]")
    _ticket(qdir, "3", label="c [X]")
    _ticket(qdir, "4", label="a [X]")
    history = [{"kind": "a", "seconds": s, "finished": 1} for s in (90, 100, 500)]
    history.append({"kind": "b", "seconds": 30, "finished": 1})
    (qdir / tq.HISTORY_NAME).write_text(json.dumps(history), encoding="utf-8")
    ends = [r["expected_end"] for r in tq.snapshot()["runs"]]
    assert ends[0] == pytest.approx(now + 60, abs=2)
    assert ends[1] == pytest.approx(now + 90, abs=2)
    assert ends[2:] == [None, None]


def test_snapshot_counts_the_running_run_first_in_fifo_mode(qdir: Path) -> None:
    now = time.time()
    _ticket(qdir, "1", label="a [X]")
    _ticket(qdir, "2", label="a [X]", running_since=now - 100)
    _ticket(qdir, "3", label="a [X]", reorderable=False)
    (qdir / tq.HISTORY_NAME).write_text(json.dumps([{"kind": "a", "seconds": 600, "finished": 1}]), encoding="utf-8")
    runs = tq.snapshot()["runs"]
    assert [r["id"] for r in runs] == ["2", "1", "3"]
    assert [r["expected_end"] - now for r in runs] == pytest.approx([500, 1100, 1700], abs=2)


@pytest.mark.parametrize("content", ["", "{}"])
def test_damaged_order_file_is_named(qdir: Path, content: str) -> None:
    _ticket(qdir, "1")
    (qdir / tq.ORDER_NAME).write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=r"order\.json is damaged .* delete it"):
        tq.live_tickets(qdir)


def test_output_options_do_not_split_kinds(qdir: Path) -> None:
    plain = tq.run_kind("pytest -n auto tests [Earnie]")
    assert tq.run_kind("pytest -n auto tests -q --tb=short --color=no [Earnie]") == plain
    assert tq.run_kind("pytest -n auto tests -k quick [Earnie]") != plain
    entry = {"kind": "pytest -n auto tests -q --tb=short", "seconds": 150, "finished": 1}
    (qdir / tq.HISTORY_NAME).write_text(json.dumps([entry]), encoding="utf-8")
    assert tq.estimate_seconds(qdir, plain) == 150


def test_runner_started_by_path_uses_its_own_checkout(tmp_path: Path) -> None:
    runner = Path(tq.__file__).with_name("run_pytest.py")
    code = f"import runpy, sys; runpy.run_path({str(runner)!r}, run_name='runner'); print(sys.path[0])"
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, check=True)
    assert Path(done.stdout.strip()) == runner.parents[1]


def test_ticket_names_the_tested_checkout(qdir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from scripts import run_pytest

    seen = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run_pytest.subprocess, "call", lambda *_a, **_k: seen.append(tq.snapshot()["runs"][0]["cwd"]) or 0)
    run_pytest.main(["tests", "-n", "0"])
    assert seen == [str(run_pytest.ROOT)]


@pytest.mark.parametrize(("code", "recorded"), [(0, True), (2, False)])
def test_failed_compare_run_is_not_timed(
    qdir: Path, monkeypatch: pytest.MonkeyPatch, code: int, recorded: bool
) -> None:
    from scripts import run_regression
    from tests.regression import loader

    monkeypatch.setattr(run_regression, "_case_roots", lambda _args: ([], [], None))
    monkeypatch.setattr(loader, "load_cases", lambda *_a, **_k: [object()])
    monkeypatch.setattr(run_regression, "_compare_at", lambda *_a: code)
    assert run_regression.main(["--compare-at", "abc"]) == code
    assert (tq.estimate_seconds(qdir, "run_regression --compare-at") is not None) is recorded


def test_compare_runs_share_one_kind() -> None:
    assert tq.run_kind("run_regression --compare-at abc123 [Earnie]") == "run_regression --compare-at"


@pytest.mark.parametrize(("code", "recorded"), [(0, True), (1, False), (2, False)])
def test_run_pytest_records_only_green_runs(
    qdir: Path, monkeypatch: pytest.MonkeyPatch, code: int, recorded: bool
) -> None:
    from scripts import run_pytest

    monkeypatch.setattr(run_pytest.subprocess, "call", lambda *_a, **_k: code)
    assert run_pytest.main(["tests", "-n", "0"]) == code
    assert (tq.estimate_seconds(qdir, "pytest tests -n 0") is not None) is recorded


def test_cli_status_json_and_move(qdir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for name in "12":
        _ticket(qdir, name)
    assert tq.main(["move", "2", "first"]) == 0
    assert tq.main(["status", "--json"]) == 0
    assert [r["id"] for r in json.loads(capsys.readouterr().out)["runs"]] == ["2", "1"]
    assert tq.main(["move", "9", "first"]) == 1
    assert tq.main(["nonsense"]) == 2
