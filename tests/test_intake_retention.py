"""Retention check of the private support data."""
from __future__ import annotations

import json
from datetime import date

import pytest

from scripts import intake_retention

TODAY = date(2027, 3, 1)


@pytest.fixture
def data_dir(tmp_path):
    for name, day in (("20261201-1000-1-dump", "2027-03-01"), ("20261202-1000-2-dump", "2027-03-02"), ("20261203-1000-3-log", None)):
        folder = tmp_path / "intake" / "UserA" / name
        folder.mkdir(parents=True)
        if day:
            (folder / "upload.json").write_text(json.dumps({"delete_after": day}), encoding="utf-8")
    case = tmp_path / "cases" / "REG-1-old"
    case.mkdir(parents=True)
    (case / "case.yaml").write_text("id: REG-1-old\ndelete_after: 2027-01-31\n", encoding="utf-8")
    return tmp_path


def test_due_lists_overdue_intake_and_cases(data_dir, capsys):
    assert intake_retention.main(["--due", "--data-dir", str(data_dir)], today=TODAY) == 1
    assert capsys.readouterr().out.splitlines() == [
        "DUE 2027-03-01  intake/UserA/20261201-1000-1-dump",
        "DUE 2027-01-31  cases/REG-1-old",
        "2 due, 1 later, 1 without delete_after",
    ]


def test_nothing_due(data_dir, capsys):
    assert intake_retention.main(["--due", "--data-dir", str(data_dir)], today=date(2027, 1, 1)) == 0
    assert "0 due, 3 later" in capsys.readouterr().out


def test_items_without_a_date_are_named(data_dir, capsys):
    intake_retention.main(["--data-dir", str(data_dir)], today=TODAY)
    assert "    no date     intake/UserA/20261203-1000-3-log" in capsys.readouterr().out.splitlines()


@pytest.mark.parametrize("content", ["", "a: [", "- 1"])
def test_an_unreadable_file_is_an_error_and_not_due(data_dir, capsys, content):
    meta = data_dir / "cases" / "REG-1-old" / "case.yaml"
    meta.write_text(content, encoding="utf-8")
    assert intake_retention.main(["--due", "--data-dir", str(data_dir)], today=TODAY) == 2
    assert "case.yaml" in capsys.readouterr().err


def test_a_date_with_time_counts(data_dir, capsys):
    (data_dir / "cases" / "REG-1-old" / "case.yaml").write_text("delete_after: 2027-02-01 10:00:00\n", encoding="utf-8")
    assert intake_retention.main(["--due", "--data-dir", str(data_dir)], today=TODAY) == 1
    assert "DUE 2027-02-01  cases/REG-1-old" in capsys.readouterr().out


def test_a_bad_date_or_a_missing_folder_is_an_error(data_dir, capsys):
    assert intake_retention.main(["--data-dir", str(data_dir / "none")], today=TODAY) == 2
    (data_dir / "cases" / "REG-1-old" / "case.yaml").write_text("delete_after: soon\n", encoding="utf-8")
    assert intake_retention.main(["--data-dir", str(data_dir)], today=TODAY) == 2
    assert "delete_after" in capsys.readouterr().err
