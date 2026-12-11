"""Read profile CSVs: canonical ``timestamp;power_kw`` files and raw series (Loxone, energy counter)."""
from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path

import pandas as pd

from data.loxone_csv_timeseries import load_loxone_value_hourly
from house_config.profile_csv_normalize import _DECLARED_KW_ATTR

# Power column of a canonical CSV (header ``timestamp;<name>``). W names (``power_w``) declare
# the unit: divided by 1000 on read, no W/kW guess on import. kW names and ``leistung`` keep
# the import's W/kW heuristic (``_normalize_power_unit``): Earnie writes ``power_kw`` itself,
# and uploads with that header but W values are corrected by it.
_POWER_HEADER_NAMES_KW = frozenset({"power_kw", "kw", "leistung_kw"})
_POWER_HEADER_NAMES_W = frozenset({"power_w", "w", "leistung_w"})
_POWER_HEADER_NAMES = _POWER_HEADER_NAMES_KW | _POWER_HEADER_NAMES_W | frozenset({"leistung"})


def _read_canonical_csv(path: str) -> tuple[list[tuple[str, float]], bool]:
    """Rows in kW and whether the header declared the unit (W column name)."""
    from runtime_store.persist_paths import resolve_config_prefixed_path

    resolved = resolve_config_prefixed_path(path)
    file_path = Path(resolved)
    if not file_path.is_file():
        raise FileNotFoundError(f"Profil-CSV nicht gefunden: {path}")
    rows: list[tuple[str, float]] = []
    with file_path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, delimiter=";")
        header = next(reader, None)
        if header is None:
            return rows, False
        col_ts = 0
        col_kw = 1
        factor = 1.0
        declared_kw = False
        first_line = 1
        if header and header[0].strip().lower() == "timestamp":
            col_kw, factor, declared_kw = _canonical_power_column(header, path)
            first_line = 2
        else:
            handle.seek(0)
            reader = csv.reader(handle, delimiter=";")
        for line_no, row in enumerate(reader, start=first_line):
            parsed = _parse_canonical_row(row, col_ts, col_kw, path, line_no)
            if parsed is not None:
                rows.append((parsed[0], parsed[1] * factor))
    if not rows:
        raise ValueError(f"Profil-CSV '{path}' enthält keine Datenzeilen.")
    return rows, declared_kw


def _canonical_power_column(header: list[str], path: str) -> tuple[int, float, bool]:
    """(column, factor to kW, unit declared) of the power column; unknown header raises."""
    for index, name in enumerate(header):
        key = name.strip().lower()
        if key in _POWER_HEADER_NAMES_KW:
            return index, 1.0, False
        if key in _POWER_HEADER_NAMES_W:
            return index, 0.001, True
        if key in _POWER_HEADER_NAMES:
            return index, 1.0, False
    names = ", ".join(sorted(_POWER_HEADER_NAMES))
    shown = ";".join(header)
    raise ValueError(
        f"Profil-CSV '{path}': Kopfzeile {shown!r} nennt keine Leistungsspalte "
        f"(erlaubt nach timestamp: {names})."
    )


def _parse_canonical_row(
    row: list[str],
    col_ts: int,
    col_kw: int,
    path: str,
    line_no: int,
) -> tuple[str, float] | None:
    if not row or len(row) <= max(col_ts, col_kw):
        return None
    ts_raw = row[col_ts].strip()
    kw_raw = row[col_kw].strip().replace(",", ".")
    if not ts_raw or ts_raw.lower() == "timestamp":
        return None
    try:
        power_kw = float(kw_raw)
    except ValueError as exc:
        raise ValueError(
            f"{path} Zeile {line_no}: power_kw ungültig ({kw_raw!r})."
        ) from exc
    datetime.fromisoformat(ts_raw.replace(" ", "T", 1)[:19])
    _reject_timezone_offset(ts_raw, path, line_no)
    return ts_raw, power_kw


def _reject_timezone_offset(ts_raw: str, path: str, line_no: int) -> None:
    """Profile CSVs hold naive local time; an offset (``+00:00``, ``Z``) was cut off.

    Cutting ``2024-06-01T12:00:00+00:00`` to 12:00 shifted UTC exports (Home Assistant)
    by one to two hours without a word.
    """
    try:
        parsed = datetime.fromisoformat(ts_raw.replace(" ", "T", 1))
    except ValueError:
        return
    if parsed.tzinfo is not None:
        raise ValueError(
            f"{path} Zeile {line_no}: Zeitstempel {ts_raw!r} hat eine Zeitzone. "
            "Profil-CSVs brauchen Ortszeit ohne Zeitzonen-Angabe "
            "(z. B. 2024-06-01 14:00:00)."
        )


def detect_and_load_raw_series(path: str, *, timezone_name: str) -> pd.Series:
    """Load raw power series (any sampling); energy counter, Loxone, or canonical.

    ``timezone_name``: zone of the wall clock; the Loxone path is already hourly ZOH.
    """
    from house_config.energy_counter_csv import (
        load_energy_counter_as_power_kw,
        looks_like_energy_counter,
    )
    from runtime_store.persist_paths import resolve_config_prefixed_path

    resolved = resolve_config_prefixed_path(path)
    file_path = Path(resolved)
    if not file_path.is_file():
        raise FileNotFoundError(f"Profil-CSV nicht gefunden: {path}")
    # Energy counters also match Loxone layout — convert ΔE/Δt before ZOH path.
    if looks_like_energy_counter(file_path):
        return load_energy_counter_as_power_kw(str(file_path), timezone_name=timezone_name)
    if _looks_like_loxone_meter(file_path):
        return _load_loxone_raw_or_hourly(str(file_path), timezone_name=timezone_name)
    return _load_canonical_raw_series(path)


def detect_and_load_grid_raw_series(path: str, *, timezone_name: str) -> pd.Series:
    """Load Bilanz Netz series: bipolar kW, or dual cumulative kWh → signed power.

    First value column ``[kWh]`` requires a second ``[kWh]`` column
    (Bezug, then Einspeisung). Lone Netz energy counters are rejected.
    ``[kW]`` or unlabeled headers fall through to :func:`detect_and_load_raw_series`.
    """
    from house_config.energy_counter_csv import (
        first_value_column_unit_kind,
        load_grid_dual_energy_as_power_kw,
    )
    from runtime_store.persist_paths import resolve_config_prefixed_path

    resolved = resolve_config_prefixed_path(path)
    file_path = Path(resolved)
    if not file_path.is_file():
        raise FileNotFoundError(f"Profil-CSV nicht gefunden: {path}")
    try:
        first_unit = first_value_column_unit_kind(file_path)
    except ValueError:
        # Non-Loxone layout (e.g. canonical) — use generic path.
        return detect_and_load_raw_series(path, timezone_name=timezone_name)
    if first_unit == "energy":
        return load_grid_dual_energy_as_power_kw(str(file_path), timezone_name=timezone_name)
    return detect_and_load_raw_series(path, timezone_name=timezone_name)


def _looks_like_loxone_meter(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return False
    lines = text.splitlines()
    first = lines[0] if lines else ""
    if len(lines) > 1 and _cell_is_iso_timestamp(lines[1].split(";")[0]):
        # ISO data (``2024-01-02 00:00``) is canonical, whatever the header says: the
        # Loxone path reads day first and swapped day and month (review 2026-11-28 C1).
        return False
    lower = first.lower()
    if "datum" in lower and ("zeit" in lower or "uhrzeit" in lower):
        return True
    if "leistung" in lower and ";" in first:
        return True
    try:
        sample = pd.read_csv(path, sep=";", decimal=",", header=0, encoding="latin-1", nrows=3)
    except Exception:
        return False
    if sample.shape[1] < 2:
        return False
    col0 = str(sample.columns[0]).lower()
    if "datum" in col0:
        return True
    first_cell = sample.iloc[0, 0] if len(sample) else ""
    return _row_looks_like_loxone_date(first_cell)


def _cell_is_iso_timestamp(value: object) -> bool:
    text = str(value).strip().strip('"')
    if len(text) < 10 or text[4] != "-" or text[7] != "-":
        return False
    try:
        datetime.fromisoformat(text.replace(" ", "T", 1))
    except ValueError:
        return False
    return True


def _row_looks_like_loxone_date(value: object) -> bool:
    text = str(value).strip()
    if len(text) < 8 or "." not in text:
        return False
    try:
        datetime.strptime(text[:10], "%d.%m.%Y")
        return True
    except ValueError:
        return False


def _load_loxone_raw_or_hourly(path: str, *, timezone_name: str) -> pd.Series:
    """Loxone CSV via flexible loader (split/combined ts; already hourly mean)."""
    series = load_loxone_value_hourly(path, timezone_name=timezone_name)
    if series.empty:
        raise ValueError(f"Loxone-Profil-CSV '{path}' enthält keine Datenzeilen.")
    return series.astype(float)


def _load_canonical_raw_series(path: str) -> pd.Series:
    rows, declared_kw = _read_canonical_csv(path)
    index = pd.to_datetime(
        [ts.replace(" ", "T", 1)[:19] for ts, _ in rows],
        errors="coerce",
    )
    values = [kw for _, kw in rows]
    series = pd.Series(values, index=index, dtype=float)
    series = series[~series.index.isna()].sort_index(kind="stable")
    series = series[~series.index.duplicated(keep="last")]
    series.attrs[_DECLARED_KW_ATTR] = declared_kw
    return series
