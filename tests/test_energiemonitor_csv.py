"""Tests for Loxone Energiemonitor multi-column CSV import."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from data.energiemonitor_csv import load_energiemonitor_hourly, looks_like_energiemonitor
from house_config.consumption_csv import (
    MIN_HOURS_FULL_YEAR,
    import_energiemonitor_to_canonical,
    load_hourly_profile_csv,
)

# Wall-clock zone of the test CSVs (hourly ZOH drops its spring DST gap).
TZ = "Europe/Vienna"


_HEADER = (
    "Datum;Zeit;Leistung Produktion [kW];Leistung Verbrauch [kW];"
    "Leistung Energieversorger [kW];Leistung Batterie;Ladestand Batterie [%%];"
    "Zähler Produktion [kWh];Zähler Verbrauch [kWh]"
)


def _write_energiemonitor(
    path: Path,
    *,
    hours: int,
    step_minutes: int = 60,
    verbrauch: float = 0.5,
    produktion: float = 1.2,
    include_produktion: bool = True,
) -> None:
    start = datetime(2023, 1, 1)
    if include_produktion:
        lines = [_HEADER]
    else:
        lines = [
            "Datum;Zeit;Leistung Verbrauch [kW];Leistung Energieversorger [kW];"
            "Leistung Batterie;Ladestand Batterie [%%]"
        ]
    samples = hours * (60 // step_minutes)
    for i in range(samples):
        ts = start + timedelta(minutes=step_minutes * i)
        date_s = ts.strftime("%d.%m.%Y")
        time_s = ts.strftime("%H:%M:%S")
        v = f"{verbrauch:.3f}".replace(".", ",")
        if include_produktion:
            p = f"{produktion:.3f}".replace(".", ",")
            lines.append(f"{date_s};{time_s};{p};{v};0,000;0,000;50,000;0,000;0,000")
        else:
            lines.append(f"{date_s};{time_s};{v};0,000;0,000;50,000")
    path.write_text("\n".join(lines) + "\n", encoding="latin-1")


def test_looks_like_energiemonitor(tmp_path: Path) -> None:
    path = tmp_path / "em.csv"
    _write_energiemonitor(path, hours=24)
    assert looks_like_energiemonitor(path)


def test_load_energiemonitor_hourly_both_series(tmp_path: Path) -> None:
    path = tmp_path / "em.csv"
    _write_energiemonitor(path, hours=48, step_minutes=10)
    series = load_energiemonitor_hourly(str(path), timezone_name=TZ)
    assert "verbrauch" in series
    assert "produktion" in series
    assert len(series["verbrauch"]) >= 48
    assert series["verbrauch"].iloc[0] == pytest.approx(0.5)
    assert series["produktion"].iloc[0] == pytest.approx(1.2)


def test_load_energiemonitor_without_produktion(tmp_path: Path) -> None:
    path = tmp_path / "em_no_pv.csv"
    _write_energiemonitor(path, hours=24, include_produktion=False)
    series = load_energiemonitor_hourly(str(path), timezone_name=TZ)
    assert "verbrauch" in series
    assert "produktion" not in series


def test_load_energiemonitor_missing_verbrauch_raises(tmp_path: Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text(
        "Datum;Zeit;Leistung Produktion [kW]\n01.01.2023;00:00:00;1,000\n",
        encoding="latin-1",
    )
    with pytest.raises(ValueError, match="Verbrauch"):
        load_energiemonitor_hourly(str(path), timezone_name=TZ)


def test_import_energiemonitor_to_canonical(tmp_path: Path) -> None:
    source = tmp_path / "em.csv"
    _write_energiemonitor(source, hours=MIN_HOURS_FULL_YEAR)
    verbrauch_dest = tmp_path / "verbrauch.csv"
    produktion_dest = tmp_path / "pv.csv"
    battery_dest = tmp_path / "battery.csv"
    grid_dest = tmp_path / "grid.csv"
    result = import_energiemonitor_to_canonical(
        str(source),
        verbrauch_dest=str(verbrauch_dest),
        produktion_dest=str(produktion_dest),
        battery_dest=str(battery_dest),
        grid_dest=str(grid_dest),
        timezone_name=TZ,
    )
    assert result["total_profile_csv"] == str(verbrauch_dest)
    assert result["pv_profile_csv"] == str(produktion_dest)
    assert result["battery_profile_csv"] == str(battery_dest)
    assert result["grid_profile_csv"] == str(grid_dest)
    rows_v = load_hourly_profile_csv(str(verbrauch_dest))
    rows_p = load_hourly_profile_csv(str(produktion_dest))
    rows_b = load_hourly_profile_csv(str(battery_dest))
    rows_g = load_hourly_profile_csv(str(grid_dest))
    # 2023-03-26 02:00 does not exist in TZ: one row less than the naive hours.
    assert len(rows_v) >= MIN_HOURS_FULL_YEAR - 1
    assert len(rows_p) >= MIN_HOURS_FULL_YEAR - 1
    assert len(rows_b) >= MIN_HOURS_FULL_YEAR - 1
    assert len(rows_g) >= MIN_HOURS_FULL_YEAR - 1
    assert rows_v[0][1] == pytest.approx(0.5)
    assert rows_p[0][1] == pytest.approx(1.2)
    assert rows_b[0][1] == pytest.approx(0.0)
    assert rows_g[0][1] == pytest.approx(0.0)


def test_import_energiemonitor_too_short_raises_when_full_year_required(
    tmp_path: Path,
) -> None:
    source = tmp_path / "em_short.csv"
    _write_energiemonitor(source, hours=100)
    with pytest.raises(ValueError, match="Stunden"):
        import_energiemonitor_to_canonical(
            str(source),
            verbrauch_dest=str(tmp_path / "v.csv"),
            produktion_dest=str(tmp_path / "p.csv"),
            min_hours=MIN_HOURS_FULL_YEAR,
            timezone_name=TZ,
        )


def test_import_energiemonitor_short_allowed_by_default(tmp_path: Path) -> None:
    source = tmp_path / "em_short_ok.csv"
    _write_energiemonitor(source, hours=100)
    verbrauch_dest = tmp_path / "v.csv"
    result = import_energiemonitor_to_canonical(
        str(source),
        verbrauch_dest=str(verbrauch_dest),
        produktion_dest=str(tmp_path / "p.csv"),
        timezone_name=TZ,
    )
    rows_v = load_hourly_profile_csv(result["total_profile_csv"])
    assert len(rows_v) == 100


def test_import_energiemonitor_invalid_later_column_changes_no_file(tmp_path: Path) -> None:
    """Verbrauch passes, Produktion fails: no destination of the previous import changes."""
    dests = {
        "verbrauch_dest": tmp_path / "verbrauch.csv",
        "produktion_dest": tmp_path / "pv.csv",
        "battery_dest": tmp_path / "battery.csv",
        "grid_dest": tmp_path / "grid.csv",
    }
    good = tmp_path / "em_good.csv"
    _write_energiemonitor(good, hours=48)
    import_energiemonitor_to_canonical(
        str(good), **{k: str(v) for k, v in dests.items()}, timezone_name=TZ
    )
    before = {k: v.read_bytes() for k, v in dests.items()}

    # New Verbrauch is valid (and differs); Produktion 75 has an unclear unit (W or kW).
    bad = tmp_path / "em_bad.csv"
    _write_energiemonitor(bad, hours=48, verbrauch=0.7, produktion=75.0)
    with pytest.raises(ValueError, match="Einheit unklar"):
        import_energiemonitor_to_canonical(
            str(bad), **{k: str(v) for k, v in dests.items()}, timezone_name=TZ
        )

    assert {k: v.read_bytes() for k, v in dests.items()} == before
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        ["em_good.csv", "em_bad.csv", "verbrauch.csv", "pv.csv", "battery.csv", "grid.csv"]
    )


def test_write_canonical_set_failing_write_keeps_all_targets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Disk error on the second staged file: no target replaced, no staged copy left."""
    import house_config.consumption_csv as mod

    first, second = tmp_path / "a.csv", tmp_path / "b.csv"
    first.write_text("old a\n", encoding="utf-8")
    second.write_text("old b\n", encoding="utf-8")
    real_write = mod._write_canonical_rows
    calls: list[Path] = []

    def failing_write(target: Path, rows: list[tuple[str, float]]) -> None:
        calls.append(target)
        if len(calls) == 2:
            raise OSError("disk full")
        real_write(target, rows)

    monkeypatch.setattr(mod, "_write_canonical_rows", failing_write)
    rows = [("2024-01-01 00:00:00", 1.0)]
    with pytest.raises(OSError, match="disk full"):
        mod.write_canonical_hourly_csv_set([(str(first), rows), (str(second), rows)])

    assert first.read_text(encoding="utf-8") == "old a\n"
    assert second.read_text(encoding="utf-8") == "old b\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "b.csv"]


def _fail_replace_onto(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """``os.replace`` onto ``name`` fails like a file held open by Excel on Windows."""
    import os

    real_replace = os.replace

    def fake_replace(src, dst) -> None:
        if Path(dst).name == name:
            raise PermissionError(13, "Zugriff verweigert", str(src), None, str(dst))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", fake_replace)


def test_write_canonical_set_failing_replace_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replace of the third target fails: the two already replaced are rolled back."""
    import house_config.consumption_csv as mod

    new, first, locked = tmp_path / "new.csv", tmp_path / "a.csv", tmp_path / "b.csv"
    first.write_text("old a\n", encoding="utf-8")
    locked.write_text("old b\n", encoding="utf-8")
    _fail_replace_onto(monkeypatch, "b.csv")
    rows = [("2024-01-01 00:00:00", 1.0)]
    with pytest.raises(OSError) as excinfo:
        mod.write_canonical_hourly_csv_set(
            [(str(new), rows), (str(first), rows), (str(locked), rows)]
        )

    assert not isinstance(excinfo.value, mod.PartialImportError)
    message = str(excinfo.value)
    assert message.startswith("'b.csv' konnte nicht ersetzt werden (Zugriff verweigert).")
    assert "upload-tmp" not in message
    assert first.read_text(encoding="utf-8") == "old a\n"
    assert locked.read_text(encoding="utf-8") == "old b\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "b.csv"]


def test_write_canonical_set_failed_rollback_names_mixed_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replace fails and restoring the first target fails too: loud error, backup kept."""
    import shutil

    import house_config.consumption_csv as mod

    first, locked = tmp_path / "a.csv", tmp_path / "b.csv"
    first.write_text("old a\n", encoding="utf-8")
    locked.write_text("old b\n", encoding="utf-8")
    _fail_replace_onto(monkeypatch, "b.csv")
    real_copy = shutil.copy2

    def fake_copy(src, dst):
        if Path(dst) == first:  # the restore of a.csv from its backup
            raise PermissionError(13, "Zugriff verweigert")
        return real_copy(src, dst)

    monkeypatch.setattr(shutil, "copy2", fake_copy)
    rows = [("2024-01-01 00:00:00", 1.0)]
    with pytest.raises(mod.PartialImportError) as excinfo:
        mod.write_canonical_hourly_csv_set([(str(first), rows), (str(locked), rows)])

    message = str(excinfo.value)
    assert "Neu (nicht zurückgesetzt): 'a.csv'; unverändert: 'b.csv'." in message
    assert "Sicherungen der bisherigen Dateien: 'a.upload-bak.csv'." in message
    assert "upload-tmp" not in message
    assert (tmp_path / "a.upload-bak.csv").read_text(encoding="utf-8") == "old a\n"
    assert locked.read_text(encoding="utf-8") == "old b\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.csv", "a.upload-bak.csv", "b.csv"]


def test_import_energiemonitor_without_verbrauch_dest_raises(tmp_path: Path) -> None:
    source = tmp_path / "em.csv"
    _write_energiemonitor(source, hours=24)
    with pytest.raises(ValueError, match="kein Zielpfad für das Lastprofil"):
        import_energiemonitor_to_canonical(
            str(source),
            verbrauch_dest="",
            produktion_dest=str(tmp_path / "p.csv"),
            timezone_name=TZ,
        )
    assert [p.name for p in tmp_path.iterdir()] == ["em.csv"]
