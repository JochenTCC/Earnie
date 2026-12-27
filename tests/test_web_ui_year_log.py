"""The generated year of log for the memory test on the Pi (studies/poc_web_ui/year_log.py)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from runtime_store.month_file_rotation import list_rotated_siblings
from studies.poc_web_ui import year_log


def _entry(moment: datetime) -> str:
    return json.dumps({
        "written_at": f"{moment + timedelta(hours=1):%Y-%m-%dT%H:%M:%S}",
        "written_at_utc": moment.isoformat(),
        "success": True,
        "closed_interval": {"start": f"{moment - timedelta(minutes=15, seconds=5):%Y-%m-%d %H:%M}", "day": f"{moment:%Y-%m-%d}"},
    }) + "\n"


def test_every_quarter_hour_before_the_log_has_one_entry(tmp_path):
    log = tmp_path / year_log.LOG
    # Four runs only: the write tests of an installation leave a short log.
    first = datetime(2026, 12, 20, 9, 0, 5, tzinfo=timezone.utc)
    log.write_text("".join(_entry(first + n * year_log.QUARTER) for n in range(4)), encoding="utf-8")
    before = log.read_bytes()
    files = year_log.write_year(tmp_path, days=40)
    assert log.read_bytes() == before
    assert list_rotated_siblings(str(log)) == [str(path) for path in files]  # Earnie reads them, oldest first
    entries = [json.loads(line) for path in files for line in path.read_text(encoding="utf-8").splitlines()]
    times = [datetime.fromisoformat(entry["written_at_utc"]) for entry in entries]
    assert times == [first - timedelta(days=40) + n * year_log.QUARTER for n in range(40 * 96)]
    assert entries[0]["written_at"] == "2026-11-10T10:00:05"
    assert entries[0]["closed_interval"]["start"] == "2026-11-10 08:45"
    with pytest.raises(SystemExit, match="--remove"):
        year_log.write_year(tmp_path, days=1)


def test_a_log_without_measured_values_is_refused(tmp_path):
    (tmp_path / year_log.LOG).write_text('{"written_at_utc": "2026-12-20T09:00:05+00:00", "success": false}\n', encoding="utf-8")
    with pytest.raises(SystemExit, match="measured values"):
        year_log.write_year(tmp_path, days=1)


def test_lines_damaged_by_a_power_cut_do_not_stop_the_year(tmp_path, capsys):
    """Regression: NUL bytes in the log ended the script with a JSONDecodeError (Pi test 2026-12-26)."""
    first = datetime(2026, 12, 20, 9, 0, 5, tzinfo=timezone.utc)
    whole, half = _entry(first), _entry(first + year_log.QUARTER)
    log = tmp_path / year_log.LOG
    log.write_text(whole + "\0" * 396 + _entry(first + 2 * year_log.QUARTER) + half[:-20] + half, encoding="utf-8")
    files = year_log.write_year(tmp_path, days=2)
    lines = [line for path in files for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2 * 96
    assert all(json.loads(line) for line in lines)
    assert "1 unreadable line" in capsys.readouterr().out
