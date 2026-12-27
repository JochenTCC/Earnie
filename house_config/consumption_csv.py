"""CSV-Format für historische Verbrauchsprofile: timestamp;power_kw (stündlich).

Import facade of ``profile_csv_read`` and ``profile_csv_normalize``. Patch points here for imports
inside functions of the package: ``consumer_uses_profile_csv``, ``estimate_annual_kwh_from_profile_csv``,
``load_hourly_profile_csv``; calls within a sibling: patch the sibling.
"""
from __future__ import annotations

import csv
import logging
import os
import shutil
from pathlib import Path

import pandas as pd

from house_config.profile_csv_normalize import (  # noqa: F401
    _DECLARED_KW_ATTR,
    MIN_HOURS_IMPORT,
    _normalize_consumption_sign,
    _normalize_power_unit,
    is_digital_on_off_series,
    normalize_hourly_power_kw,
)
from house_config.profile_csv_read import (  # noqa: F401
    _read_canonical_csv,
    detect_and_load_grid_raw_series,
    detect_and_load_raw_series,
)

logger = logging.getLogger(__name__)

MIN_HOURS_FULL_YEAR = 8760


def consumer_uses_profile_csv(consumer: dict) -> bool:
    """True when the consumer has a profile CSV that is in use."""
    path = str(consumer.get("profile_csv", "") or "").strip()
    if not path:
        return False
    return bool(consumer.get("use_profile_csv"))


_REFERENCE_MONTHS = 12


def latest_full_12_month_window(
    rows: list[tuple[str, float]],
    *,
    source: str = "",
) -> tuple[pd.Timestamp, pd.Timestamp]:
    """``(start, end_exclusive)`` of the most recent 12 whole months; ``ValueError`` for a shorter file."""
    bounds = profile_rows_bounds(rows)
    if bounds is None:
        raise ValueError(f"Profil-CSV '{source}' enthält keine auswertbaren Zeitstempel.")
    first, last = bounds
    first_month = first.to_period("M")
    if first > first_month.start_time:
        first_month += 1
    last_month = last.to_period("M")
    if last < last_month.end_time.floor("h"):
        last_month -= 1
    if (last_month - first_month).n + 1 < _REFERENCE_MONTHS:
        raise ValueError(
            f"Profil-CSV '{source}' deckt keine 12 vollständigen Kalendermonate ab "
            f"({first:%Y-%m-%d %H:%M} – {last:%Y-%m-%d %H:%M}); für den "
            "Jahresverbrauch werden die jüngsten 12 vollen Monate benötigt."
        )
    start = (last_month - (_REFERENCE_MONTHS - 1)).start_time
    end_exclusive = (last_month + 1).start_time
    return start, end_exclusive


def estimate_annual_kwh_from_profile_csv(path: str) -> float:
    """kWh over the most recent 12 whole months; ``ValueError`` for a shorter file."""
    rows = load_hourly_profile_csv(path)
    start, end_exclusive = latest_full_12_month_window(rows, source=path)
    stamps = pd.to_datetime([ts.replace(" ", "T", 1)[:19] for ts, _ in rows])
    values = pd.Series([float(kw) for _, kw in rows], index=stamps)
    return float(values[(values.index >= start) & (values.index < end_exclusive)].sum())


def load_hourly_profile_csv(path: str) -> list[tuple[str, float]]:
    """Liest bereits kanonisches stündliches Profil; liefert (ISO-timestamp, kW)-Paare."""
    rows, _declared_kw = _read_canonical_csv(path)
    return rows


def load_and_normalize_profile_csv(
    path: str,
    *,
    min_hours: int = MIN_HOURS_IMPORT,
    digital_scale_kw: float | None = None,
    timezone_name: str,
) -> list[tuple[str, float]]:
    """(timestamp, kW) per hour, consumption positive; ``timezone_name`` is the zone of the CSV's wall clock."""
    series = detect_and_load_raw_series(path, timezone_name=timezone_name)
    return normalize_hourly_power_kw(
        series,
        min_hours=min_hours,
        source=path,
        digital_scale_kw=digital_scale_kw,
        timezone_name=timezone_name,
    )


def normalize_profile_csv_file(
    path: str,
    *,
    min_hours: int = MIN_HOURS_IMPORT,
    digital_scale_kw: float | None = None,
    timezone_name: str,
) -> list[tuple[str, float]]:
    """Hourly (timestamp, kW) rows; the file is rewritten in canonical form."""
    rows = load_and_normalize_profile_csv(
        path,
        min_hours=min_hours,
        digital_scale_kw=digital_scale_kw,
        timezone_name=timezone_name,
    )
    write_canonical_hourly_csv(path, rows)
    return rows


def profile_rows_bounds(
    rows: list[tuple[str, float]],
) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """Return (min_ts, max_ts) for canonical profile rows, or None if empty."""
    if not rows:
        return None
    stamps = pd.to_datetime(
        [ts.replace(" ", "T", 1)[:19] for ts, _ in rows],
        errors="coerce",
    )
    valid = stamps[~stamps.isna()]
    if valid.empty:
        return None
    return pd.Timestamp(valid.min()), pd.Timestamp(valid.max())


def profile_span_hours(rows: list[tuple[str, float]]) -> int:
    """Inclusive hour count from first to last timestamp (0 if empty/invalid)."""
    bounds = profile_rows_bounds(rows)
    if bounds is None:
        return 0
    start, end = bounds
    return int((end - start).total_seconds() // 3600) + 1


def shared_import_span_hours(
    verbrauch_rows: list[tuple[str, float]] | None,
    pv_rows: list[tuple[str, float]] | None,
) -> int:
    """Common hours of both series, or the hours of the only one; 0 without data or overlap."""
    v_bounds = profile_rows_bounds(verbrauch_rows or [])
    p_bounds = profile_rows_bounds(pv_rows or [])
    if v_bounds is None and p_bounds is None:
        return 0
    if v_bounds is None:
        return profile_span_hours(pv_rows or [])
    if p_bounds is None:
        return profile_span_hours(verbrauch_rows or [])
    start = max(v_bounds[0], p_bounds[0])
    end = min(v_bounds[1], p_bounds[1])
    if start > end:
        return 0
    return int((end - start).total_seconds() // 3600) + 1


def import_span_adequate_for_se(
    verbrauch_rows: list[tuple[str, float]] | None = None,
    pv_rows: list[tuple[str, float]] | None = None,
    *,
    min_hours: int = MIN_HOURS_FULL_YEAR,
) -> bool:
    """True when shared import span is long enough for SE meter/import paths."""
    return shared_import_span_hours(verbrauch_rows, pv_rows) >= min_hours


def profile_csv_adequate_for_se(
    path: str,
    *,
    min_hours: int = MIN_HOURS_FULL_YEAR,
) -> bool:
    """True when a single profile CSV spans at least ``min_hours`` (SE gate)."""
    try:
        rows = load_hourly_profile_csv(path)
    except (OSError, ValueError):
        return False
    return profile_span_hours(rows) >= min_hours


def profile_csv_looks_digital(path: str, *, timezone_name: str) -> bool:
    """True if raw profile looks digital after unit/sign normalization."""
    series = detect_and_load_raw_series(path, timezone_name=timezone_name)
    if series.empty:
        return False
    declared_kw = bool(series.attrs.get(_DECLARED_KW_ATTR, False))
    cleaned = series.dropna().sort_index(kind="stable")
    cleaned = cleaned[~cleaned.index.duplicated(keep="last")]
    if cleaned.empty:
        return False
    scaled = _normalize_power_unit(cleaned, source=path, declared_kw=declared_kw)
    signed = _normalize_consumption_sign(scaled, source=path)
    return is_digital_on_off_series(signed)


def write_canonical_hourly_csv(path: str, rows: list[tuple[str, float]]) -> None:
    """Write canonical hourly CSV (UTF-8, semicolon)."""
    from runtime_store.persist_paths import resolve_config_prefixed_path

    target = Path(resolve_config_prefixed_path(path))
    target.parent.mkdir(parents=True, exist_ok=True)
    _write_canonical_rows(target, rows)


def _write_canonical_rows(target: Path, rows: list[tuple[str, float]]) -> None:
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["timestamp", "power_kw"])
        for ts_raw, power_kw in rows:
            writer.writerow([ts_raw, f"{power_kw:.6f}".rstrip("0").rstrip(".")])


class PartialImportError(OSError):
    """Replacing a set of files failed and left a mixed state on disk."""


def _os_reason(exc: OSError) -> str:
    return str(exc.strerror or exc)


def replace_files_together(pairs: list[tuple[Path, Path]]) -> None:
    """Move each ``(staging, target)`` into place, all or none; ``PartialImportError`` when the rollback fails too."""
    backups: dict[Path, Path | None] = {}
    replaced: list[Path] = []
    keep: set[Path] = set()
    try:
        for _, target in pairs:
            backups[target] = _backup_target(target)
        for staging, target in pairs:
            try:
                os.replace(staging, target)
            except OSError as exc:
                _raise_replace_failure(exc, target, pairs, replaced, backups, keep)
            replaced.append(target)
    finally:
        for target, backup in backups.items():
            if backup is not None and target not in keep:
                backup.unlink(missing_ok=True)


def _backup_target(target: Path) -> Path | None:
    backup = target.with_name(f"{target.stem}.upload-bak.csv") if target.exists() else None
    if backup is not None:
        try:
            shutil.copy2(target, backup)
        except OSError as exc:
            raise OSError(
                f"Sicherung von '{target.name}' fehlgeschlagen ({_os_reason(exc)})."
            ) from exc
    return backup


def _raise_replace_failure(
    exc: OSError,
    target: Path,
    pairs: list[tuple[Path, Path]],
    replaced: list[Path],
    backups: dict[Path, Path | None],
    keep: set[Path],
) -> None:
    failed = _rollback_replaced(replaced, backups)
    if failed:
        keep.update(failed)
        kept = [b.name for t, b in backups.items() if b is not None and t in keep]
        raise PartialImportError(
            f"'{target.name}' konnte nicht ersetzt werden ({_os_reason(exc)}), und "
            "das Zurücksetzen ist fehlgeschlagen. Neu (nicht zurückgesetzt): "
            + ", ".join(f"'{p.name}'" for p in failed)
            + "; unverändert: "
            + ", ".join(f"'{t.name}'" for _, t in pairs if t not in keep)
            + "."
            + (
                " Sicherungen der bisherigen Dateien: "
                + ", ".join(f"'{name}'" for name in kept)
                + "."
                if kept
                else ""
            )
            + " Die Dateien passen nicht zusammen; bitte den Import wiederholen."
        ) from exc
    raise OSError(
        f"'{target.name}' konnte nicht ersetzt werden ({_os_reason(exc)}). "
        "Ist die Datei in einem anderen Programm geöffnet?"
    ) from exc


def _rollback_replaced(replaced: list[Path], backups: dict[Path, Path | None]) -> list[Path]:
    failed: list[Path] = []
    for target in replaced:
        backup = backups[target]
        try:
            if backup is None:
                target.unlink()
            else:
                shutil.copy2(backup, target)
        except OSError:
            logger.exception("Zurücksetzen von '%s' fehlgeschlagen", target)
            failed.append(target)
    return failed


def write_canonical_hourly_csv_set(
    writes: list[tuple[str, list[tuple[str, float]]]],
    *,
    also_replace: list[tuple[Path, Path]] | None = None,
) -> None:
    """Write several canonical CSVs together, with already staged ``also_replace`` files."""
    from runtime_store.persist_paths import resolve_config_prefixed_path

    staged: list[tuple[Path, Path]] = []
    try:
        for path, rows in writes:
            target = Path(resolve_config_prefixed_path(path))
            target.parent.mkdir(parents=True, exist_ok=True)
            staging = target.with_name(f"{target.stem}.upload-tmp.csv")
            staged.append((staging, target))
            try:
                _write_canonical_rows(staging, rows)
            except OSError as exc:
                raise OSError(
                    f"Zwischenkopie für '{target.name}' konnte nicht geschrieben werden "
                    f"({_os_reason(exc)})."
                ) from exc
        replace_files_together(staged + list(also_replace or []))
    finally:
        for staging, _ in staged:
            staging.unlink(missing_ok=True)


def import_energiemonitor_to_canonical(
    source_path: str,
    *,
    verbrauch_dest: str,
    produktion_dest: str | None = None,
    battery_dest: str | None = None,
    grid_dest: str | None = None,
    min_hours: int = MIN_HOURS_IMPORT,
    timezone_name: str,
    source_label: str | None = None,
    keep_source_as: str | None = None,
) -> dict[str, str]:
    """Paths of the written series files (``total_profile_csv``, optional PV, battery, grid)."""
    from data.energiemonitor_csv import load_energiemonitor_hourly

    if not str(verbrauch_dest or "").strip():
        raise ValueError(
            "Energiemonitor-Import: kein Zielpfad für das Lastprofil (Verbrauch) angegeben."
        )
    label = source_label or source_path
    series_map = load_energiemonitor_hourly(
        source_path, timezone_name=timezone_name, source_label=label
    )
    # (series key, column label, destination, result key, preserve_sign)
    columns = [
        ("verbrauch", "Verbrauch", verbrauch_dest, "total_profile_csv", False),
        ("produktion", "Produktion", produktion_dest, "pv_profile_csv", False),
        ("batterie", "Batterie", battery_dest, "battery_profile_csv", True),
        ("energieversorger", "Energieversorger", grid_dest, "grid_profile_csv", True),
    ]
    writes: list[tuple[str, list[tuple[str, float]]]] = []
    result: dict[str, str] = {}
    for key, column, dest, result_key, preserve_sign in columns:
        if key not in series_map or not dest:
            continue
        rows = normalize_hourly_power_kw(
            series_map[key],
            min_hours=min_hours,
            source=f"{label}#{column}",
            preserve_sign=preserve_sign,
            timezone_name=timezone_name,
        )
        writes.append((dest, rows))
        result[result_key] = dest
    also_replace = [(Path(source_path), Path(keep_source_as))] if keep_source_as else None
    write_canonical_hourly_csv_set(writes, also_replace=also_replace)
    return result


def import_energiemonitor_balance_to_canonical(
    source_path: str,
    *,
    verbrauch_dest: str,
    pv_dest: str,
    battery_dest: str,
    grid_dest: str,
    min_hours: int = MIN_HOURS_IMPORT,
    invert_battery: bool = False,
    invert_grid: bool = False,
    timezone_name: str,
) -> dict[str, object]:
    """Paths of the written series and ``clipped_hours``; house load from the balance."""
    from data.energiemonitor_csv import load_energiemonitor_hourly

    series_map = load_energiemonitor_hourly(
        source_path, require_verbrauch=False, timezone_name=timezone_name
    )
    missing = [
        name
        for name, key in (
            ("Leistung Produktion", "produktion"),
            ("Leistung Batterie", "batterie"),
            ("Leistung Energieversorger", "energieversorger"),
        )
        if key not in series_map
    ]
    if missing:
        raise ValueError(
            f"Energiemonitor-Bilanz '{source_path}': fehlende Spalten: "
            + ", ".join(missing)
        )
    pv_rows = normalize_hourly_power_kw(
        series_map["produktion"],
        min_hours=min_hours,
        source=f"{source_path}#Produktion",
        timezone_name=timezone_name,
    )
    batt_rows = normalize_hourly_power_kw(
        series_map["batterie"],
        min_hours=min_hours,
        source=f"{source_path}#Batterie",
        preserve_sign=True,
        timezone_name=timezone_name,
    )
    grid_rows = normalize_hourly_power_kw(
        series_map["energieversorger"],
        min_hours=min_hours,
        source=f"{source_path}#Energieversorger",
        preserve_sign=True,
        timezone_name=timezone_name,
    )
    total_rows, clipped = derive_total_from_balance(
        pv_rows,
        batt_rows,
        grid_rows,
        invert_battery=invert_battery,
        invert_grid=invert_grid,
    )
    if len(total_rows) < min_hours:
        raise ValueError(
            f"Energiemonitor-Bilanz '{source_path}': nach Schnittmenge nur "
            f"{len(total_rows)} Stunden (mindestens {min_hours} erforderlich)."
        )
    write_canonical_hourly_csv_set(
        [
            (pv_dest, pv_rows),
            (battery_dest, batt_rows),
            (grid_dest, grid_rows),
            (verbrauch_dest, total_rows),
        ]
    )
    return {
        "total_profile_csv": verbrauch_dest,
        "pv_profile_csv": pv_dest,
        "battery_profile_csv": battery_dest,
        "grid_profile_csv": grid_dest,
        "clipped_hours": clipped,
    }


def derive_and_write_balance_total(
    *,
    pv_path: str,
    battery_path: str,
    grid_path: str,
    total_dest: str,
    min_hours: int = MIN_HOURS_IMPORT,
    invert_battery: bool = False,
    invert_grid: bool = False,
    timezone_name: str,
) -> dict[str, object]:
    """Path of the written house load, ``clipped_hours`` and ``hours``; the input CSVs are rewritten too."""
    pv_rows = load_and_normalize_profile_csv(
        pv_path, min_hours=min_hours, timezone_name=timezone_name
    )
    grid_series = detect_and_load_raw_series(grid_path, timezone_name=timezone_name)
    grid_rows = normalize_hourly_power_kw(
        grid_series,
        min_hours=min_hours,
        source=grid_path,
        preserve_sign=True,
        timezone_name=timezone_name,
    )
    batt_rows: list[tuple[str, float]] = []
    batt = str(battery_path or "").strip()
    if batt:
        batt_series = detect_and_load_raw_series(batt, timezone_name=timezone_name)
        batt_rows = normalize_hourly_power_kw(
            batt_series,
            min_hours=min_hours,
            source=batt,
            preserve_sign=True,
            timezone_name=timezone_name,
        )
        write_canonical_hourly_csv(batt, batt_rows)
    write_canonical_hourly_csv(grid_path, grid_rows)
    write_canonical_hourly_csv(pv_path, pv_rows)
    total_rows, clipped = derive_total_from_balance(
        pv_rows,
        batt_rows,
        grid_rows,
        invert_battery=invert_battery,
        invert_grid=invert_grid,
    )
    if len(total_rows) < min_hours:
        raise ValueError(
            f"Bilanz-Import: nach Schnittmenge nur {len(total_rows)} Stunden "
            f"(mindestens {min_hours} erforderlich)."
        )
    write_canonical_hourly_csv(total_dest, total_rows)
    return {
        "total_profile_csv": total_dest,
        "clipped_hours": clipped,
        "hours": len(total_rows),
    }


def _rows_to_lookup(rows: list[tuple[str, float]]) -> dict[str, float]:
    return {ts: float(kw) for ts, kw in rows}


def derive_total_from_balance(
    pv_rows: list[tuple[str, float]],
    battery_rows: list[tuple[str, float]] | None,
    grid_rows: list[tuple[str, float]],
    *,
    invert_battery: bool = False,
    invert_grid: bool = False,
) -> tuple[list[tuple[str, float]], int]:
    """House load rows [kW] and the count of clipped negative hours; battery and grid positive into the system."""
    pv = _rows_to_lookup(pv_rows)
    grid = _rows_to_lookup(grid_rows)
    batt = _rows_to_lookup(battery_rows or [])
    if batt:
        common = sorted(set(pv) & set(batt) & set(grid))
        missing_msg = "PV-, Batterie- und Netz-Serie"
    else:
        common = sorted(set(pv) & set(grid))
        missing_msg = "PV- und Netz-Serie"
    if not common:
        raise ValueError(
            f"Bilanz-Import: keine gemeinsamen Zeitstempel zwischen {missing_msg}."
        )
    sign_batt = -1.0 if invert_battery else 1.0
    sign_grid = -1.0 if invert_grid else 1.0
    out: list[tuple[str, float]] = []
    clipped = 0
    for ts in common:
        total = (
            float(pv[ts])
            + sign_batt * float(batt.get(ts, 0.0))
            + sign_grid * float(grid[ts])
        )
        if total < 0.0:
            clipped += 1
            total = 0.0
        out.append((ts, round(total, 6)))
    return out, clipped
