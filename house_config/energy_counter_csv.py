"""Cumulative energy-counter CSV (kWh) → interval-average power (kW)."""
from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np
import pandas as pd

from data.loxone_csv_timeseries import (
    load_loxone_raw_value_series,
    loxone_value_column_headers,
    require_timezone,
)

logger = logging.getLogger(__name__)

# Same magnitude as consumption_csv Watt heuristic — here means "too large for kW".
_COUNTER_MEDIAN_THRESHOLD = 50.0
_NEAR_ZERO_ABS = 1e-6
_NEAR_ZERO_MAX_SHARE = 0.01
_NEGATIVE_DIFF_MAX_SHARE = 0.01

_ENERGY_NAME_HINTS = ("zähler", "zaehler", "counter", "ertrag")
_POWER_NAME_HINTS = ("leistung", "power_kw", "power")


def looks_like_energy_counter(path: str | Path) -> bool:
    """True if CSV is a cumulative energy counter (kWh), not instantaneous power."""
    file_path = Path(path)
    if not file_path.is_file():
        return False
    header_kind = _header_series_kind(file_path)
    if header_kind == "power":
        return False
    if header_kind == "energy":
        _refuse_energy_per_interval(file_path)
        return True
    try:
        series = load_loxone_raw_value_series(str(file_path))
    except (OSError, ValueError):
        return False
    return _values_look_like_energy_counter(series)


def _refuse_energy_per_interval(path: Path) -> None:
    """A meter reading only rises; kWh per interval would be read as many counter resets."""
    try:
        values = load_loxone_raw_value_series(str(path), file_order=True).dropna()
    except (OSError, ValueError):
        return  # The import itself reports an unreadable file.
    steps = values.astype(float).diff().iloc[1:]
    if steps.empty or float((steps < 0.0).mean()) <= _NEGATIVE_DIFF_MAX_SHARE:
        return
    raise ValueError(
        f"Energiezähler-CSV '{path.name}': Die Werte fallen immer wieder, ein Zählerstand "
        "steigt nur. Vermutlich steht in der Datei die Energie je Intervall. Bitte den "
        "Zählerstand [kWh] oder die Leistung [kW] exportieren."
    )


def counter_kwh_to_power_kw(
    energy: pd.Series, *, source: str = "", timezone_name: str
) -> pd.Series:
    """Convert cumulative kWh samples to interval-average kW at left endpoints.

    P(t_i) = (E(t_{i+1}) - E(t_i)) / Δt_i [h]. Negative ΔE → warn and P=0.
    The last sample has no forward interval and is dropped.

    The index is a naive wall clock in ``timezone_name``, in the order the logger wrote it;
    Δt is the elapsed real time, so 01:00 → 03:00 on the spring DST day is one hour (the
    wall-clock difference of two hours halved the power of that hour). In the repeated autumn
    hour the file order tells the passes apart (see :func:`_real_instants`); sorting by the
    naive clock interleaved them and the counter jumped back and forth. A sample at a
    nonexistent time raises. The output index stays the naive left endpoint, so both passes
    of the autumn hour carry the stamp 02:00 (the hourly resampler merges them).
    """
    frame = _counter_power_frame(energy, source=source, timezone_name=timezone_name)
    return pd.Series(
        frame["power_kw"].values, index=pd.DatetimeIndex(frame["naive"]), dtype=float
    )


def _counter_power_frame(
    energy: pd.Series, *, source: str, timezone_name: str
) -> pd.DataFrame:
    """Interval powers keyed by the real instant of the left endpoint (unique, sorted),
    with the naive left endpoint in column ``naive``."""
    zone = require_timezone(timezone_name)
    raw = energy.dropna().astype(float)
    instants = _real_instants(raw.index, zone, source=source)
    frame = pd.DataFrame({"naive": raw.index, "energy": raw.values}, index=instants)
    frame = frame.sort_index(kind="stable")
    frame = frame[~frame.index.duplicated(keep="last")]
    if len(frame) < 2:
        raise ValueError(
            f"Energiezähler-CSV '{source}' braucht mindestens 2 Samples "
            f"(got {len(frame)})."
        )
    powers: list[float] = []
    indices: list[pd.Timestamp] = []
    starts: list[pd.Timestamp] = []
    times = pd.DatetimeIndex(frame["naive"])
    instants = frame.index
    cleaned = frame["energy"]
    for i in range(len(frame) - 1):
        t0 = times[i]
        t1 = times[i + 1]
        dt_h = (instants[i + 1] - instants[i]).total_seconds() / 3600.0
        if dt_h <= 0.0:
            logger.warning(
                "Energiezähler-CSV '%s': non-positive Δt between %s and %s — skip.",
                source,
                t0,
                t1,
            )
            continue
        e0 = float(cleaned.iloc[i])
        e1 = float(cleaned.iloc[i + 1])
        delta_e = e1 - e0
        if delta_e < 0.0:
            logger.warning(
                "Energiezähler-CSV '%s': counter drop %s → %s (ΔE=%.6f kWh) — "
                "ignore interval (P=0).",
                source,
                t0,
                t1,
                delta_e,
            )
            power_kw = 0.0
        else:
            power_kw = delta_e / dt_h
        powers.append(power_kw)
        indices.append(t0)
        starts.append(instants[i])
    if not powers:
        raise ValueError(
            f"Energiezähler-CSV '{source}': keine gültigen Intervalle nach ΔE/Δt."
        )
    return pd.DataFrame(
        {"naive": pd.DatetimeIndex(indices), "power_kw": powers},
        index=pd.DatetimeIndex(starts),
    )


def _real_instants(times: pd.DatetimeIndex, zone, *, source: str) -> pd.DatetimeIndex:
    """Naive wall-clock stamps in file order → aware instants.

    A logger writes the repeated autumn hour twice in a row: within one run of ambiguous
    stamps, the first step back on the clock (or a repeated stamp) starts the second pass.
    A run without such a step cannot be split; it counts as the later pass, as an exact
    duplicate keeps its last sample. A stamp in the spring gap raises (detected here, not
    from the exception type, which differs between pandas versions).
    """
    if times.tz is not None:
        raise ValueError(
            f"Energiezähler-CSV '{source}': Zeitstempel mit Zeitzonen-Angabe werden nicht "
            "unterstützt; Ortszeit ohne Zeitzone erwartet."
        )
    n = len(times)
    every_first = np.ones(n, dtype=bool)
    gap = np.asarray(
        times.tz_localize(zone, ambiguous=every_first, nonexistent="NaT").isna()
    )
    if gap.any():
        stamp = times[int(np.argmax(gap))]
        raise ValueError(
            f"Energiezähler-CSV '{source}': Zeitstempel {stamp} existiert in der Zeitzone "
            f"{zone.key} nicht (Sommerzeit-Umstellung)."
        )
    ambiguous = np.asarray(
        times.tz_localize(zone, ambiguous="NaT", nonexistent="NaT").isna()
    )
    first_pass = _first_pass_flags(times, ambiguous, source=source)
    return times.tz_localize(zone, ambiguous=first_pass, nonexistent="raise")


def _first_pass_flags(
    times: pd.DatetimeIndex, ambiguous: np.ndarray, *, source: str
) -> np.ndarray:
    """True for ambiguous stamps of the first (summer-time) pass, per run in file order."""
    flags = np.zeros(len(times), dtype=bool)
    i = 0
    while i < len(times):
        if not ambiguous[i]:
            i += 1
            continue
        end = i
        while end + 1 < len(times) and ambiguous[end + 1]:
            end += 1
        step_back = next(
            (k for k in range(i + 1, end + 1) if times[k] <= times[k - 1]), None
        )
        if step_back is not None:
            flags[i:step_back] = True
        else:
            logger.warning(
                "Energiezähler-CSV '%s': in der doppelten Herbststunde %s–%s springt die "
                "Uhrzeit nicht zurück; die Durchläufe sind nicht zu trennen, alle Werte "
                "zählen als zweiter Durchlauf (Winterzeit). Die Leistung dieser Stunde "
                "kann falsch sein.",
                source,
                times[i],
                times[end],
            )
        i = end + 1
    return flags


def load_energy_counter_as_power_kw(
    path: str, *, encoding: str = "latin-1", timezone_name: str
) -> pd.Series:
    """Load Loxone-style counter CSV and return interval-average power (kW)."""
    energy = load_loxone_raw_value_series(path, encoding=encoding, file_order=True)
    if energy.empty:
        raise ValueError(f"Energiezähler-CSV '{path}' enthält keine Datenzeilen.")
    return counter_kwh_to_power_kw(energy, source=path, timezone_name=timezone_name)


def column_header_unit_kind(header: str) -> str | None:
    """Return 'energy', 'power', or None from a single column header cell."""
    lower = str(header).strip().lower()
    # [kWh] before [kW] — "[kwh]" contains the letters of "[kw]".
    if "[kwh]" in lower:
        return "energy"
    if re.search(r"\[kw\]", lower):
        return "power"
    return None


def first_value_column_unit_kind(path: str | Path, *, encoding: str = "latin-1") -> str | None:
    """Unit kind of the first value column after the timestamp, or None."""
    _ts_width, headers = loxone_value_column_headers(str(path), encoding=encoding)
    if not headers:
        return None
    return column_header_unit_kind(headers[0])


def load_grid_dual_energy_as_power_kw(
    path: str, *, encoding: str = "latin-1", timezone_name: str
) -> pd.Series:
    """Netz: two cumulative kWh columns → bipolar power (Bezug − Einspeisung).

    First value column = import (positive), second = export (subtracted).
    Both must be labeled ``[kWh]``.
    """
    file_path = Path(path)
    ts_width, headers = loxone_value_column_headers(str(file_path), encoding=encoding)
    if len(headers) < 1 or column_header_unit_kind(headers[0]) != "energy":
        raise ValueError(
            f"Netz-CSV '{path}': erste Wertspalte muss [kWh] sein "
            "(Bezug-Energiezähler)."
        )
    if len(headers) < 2 or column_header_unit_kind(headers[1]) != "energy":
        raise ValueError(
            f"Netz-CSV '{path}' mit Energiezähler [kWh] ist ungültig: "
            "es werden zwei Spalten benötigt (Bezug [kWh], dann Einspeisung [kWh])."
        )
    e_import = load_loxone_raw_value_series(
        str(file_path), encoding=encoding, value_column=ts_width, file_order=True
    )
    e_export = load_loxone_raw_value_series(
        str(file_path), encoding=encoding, value_column=ts_width + 1, file_order=True
    )
    if e_import.empty or e_export.empty:
        raise ValueError(f"Netz-CSV '{path}' enthält keine Datenzeilen.")
    p_import = _counter_power_frame(
        e_import, source=f"{path}#bezug", timezone_name=timezone_name
    )
    p_export = _counter_power_frame(
        e_export, source=f"{path}#einspeisung", timezone_name=timezone_name
    )
    # Join on the real instant: both passes of the autumn hour share the naive stamp, and a
    # join on it failed with duplicate labels (review of 087c7add).
    aligned = pd.concat(
        [
            p_import["naive"],
            p_import["power_kw"].rename("bezug"),
            p_export["power_kw"].rename("einspeisung"),
        ],
        axis=1,
        join="inner",
    )
    if aligned.empty:
        raise ValueError(
            f"Netz-CSV '{path}': keine überlappenden Intervalle nach ΔE/Δt."
        )
    return pd.Series(
        (aligned["bezug"] - aligned["einspeisung"]).values,
        index=pd.DatetimeIndex(aligned["naive"]),
        dtype=float,
    )


def _header_series_kind(path: Path) -> str | None:
    """Return 'energy', 'power', or None if header is inconclusive."""
    first = _read_header_line(path)
    if not first:
        return None
    # Only the column that is read decides: another column's unit says nothing about it.
    value_header = _value_header_from_line(first.lower())

    # [kWh] before [kW] — "[kwh]" contains the letters of "[kw]".
    if "[kwh]" in value_header:
        return "energy"
    if re.search(r"\[kw\]", value_header):
        return "power"
    if any(hint in value_header for hint in _POWER_NAME_HINTS):
        return "power"
    if any(hint in value_header for hint in _ENERGY_NAME_HINTS):
        return "energy"
    if "energie" in value_header and "leistung" not in value_header:
        return "energy"
    return None


def _read_header_line(path: Path) -> str:
    """Read first CSV line; Loxone exports are typically latin-1."""
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            text = path.read_text(encoding=encoding)
        except (OSError, UnicodeDecodeError):
            continue
        if text:
            return text.splitlines()[0]
    return ""


def _value_header_from_line(lower_header: str) -> str:
    """Header of the column ``_resolve_value_column`` reads: „leistung“, else the last one."""
    parts = [p.strip().strip('"') for p in lower_header.split(";")]
    if "leistung" in parts:
        return "leistung"
    if len(parts) >= 3 and parts[0] in {"datum", "date"} and parts[1] in {
        "zeit",
        "time",
        "uhrzeit",
    }:
        return parts[-1]
    if len(parts) >= 2:
        return parts[-1]
    return lower_header


def _values_look_like_energy_counter(series: pd.Series) -> bool:
    cleaned = series.dropna().astype(float)
    if len(cleaned) < 2:
        return False
    near_zero_share = float((cleaned.abs() <= _NEAR_ZERO_ABS).mean())
    if near_zero_share > _NEAR_ZERO_MAX_SHARE:
        return False
    diffs = cleaned.diff().iloc[1:]
    if diffs.empty:
        return False
    neg_share = float((diffs < 0.0).mean())
    if neg_share > _NEGATIVE_DIFF_MAX_SHARE:
        return False
    median_abs = float(cleaned.abs().median())
    return median_abs > _COUNTER_MEDIAN_THRESHOLD
