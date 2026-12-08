"""Einlesen stündlicher Loxone-CSV-Zeitreihen (Datum;Zeit;Wert oder kombiniert)."""
from __future__ import annotations

import re
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import pandas as pd

_TIME_HEADER_NAMES = frozenset({"zeit", "uhrzeit"})
_DATE_HEADER_NAMES = frozenset({"datum"})
_COMBINED_TS_HINTS = ("datum/uhrzeit", "datum_uhrzeit", "timestamp")
# Excel/DE export: field sep `,` and decimal `,` → values quoted as "0,03".
_QUOTED_DECIMAL_COMMA = re.compile(r'"-?\d+,\d+"')
_GERMAN_DECIMAL_TOKEN = re.compile(r"^-?\d+,\d+$")
_SEP_SNIFF_LINES = 500


def load_hourly_series(
    filepath: str,
    *,
    value_column: int = 2,
    encoding: str = "latin-1",
    timezone_name: str,
) -> pd.Series:
    """Lädt eine Loxone-CSV (Datum;Zeit;…) und liefert eine stündliche Float-Serie.

    ``timezone_name``: zone of the naive wall clock (see :func:`resample_to_hourly_zoh`).
    """
    path = Path(filepath)
    if not path.is_file():
        raise FileNotFoundError(f"Loxone-CSV nicht gefunden: {filepath}")

    df = _read_loxone_frame(path, encoding=encoding)
    if df.shape[1] < value_column + 1:
        raise ValueError(
            f"Loxone-CSV '{filepath}' hat zu wenige Spalten "
            f"(erwartet mindestens {value_column + 1})."
        )
    timestamps = _parse_split_timestamps(df)
    return _series_to_hourly(df, timestamps, value_column, timezone_name=timezone_name)


def load_power_hourly(
    filepath: str, *, encoding: str = "latin-1", timezone_name: str
) -> pd.Series:
    """Loxone-Leistungs-/Wert-CSV: flexible Zeitstempel- und Wertspalte."""
    return load_loxone_value_hourly(filepath, encoding=encoding, timezone_name=timezone_name)


def load_loxone_value_hourly(
    filepath: str, *, encoding: str = "latin-1", timezone_name: str
) -> pd.Series:
    """Loxone-CSV → stündliche Serie: split oder kombiniert; Leistung oder letzte Spalte."""
    series = load_loxone_raw_value_series(filepath, encoding=encoding)
    return resample_to_hourly_zoh(series, timezone_name=timezone_name)


def load_loxone_raw_value_series(
    filepath: str,
    *,
    encoding: str = "latin-1",
    value_column: int | None = None,
    file_order: bool = False,
) -> pd.Series:
    """Loxone-CSV → Rohserie (Sample-Zeitstempel, ohne stündliches ZOH).

    ``value_column`` selects a specific column index; default resolves
    ``leistung`` or the last column. ``file_order``: rows as written (unsorted, duplicates
    kept), for readers that tell the two passes of the repeated autumn hour apart.
    """
    path = Path(filepath)
    if not path.is_file():
        raise FileNotFoundError(f"Loxone-CSV nicht gefunden: {filepath}")

    df = _read_loxone_frame(path, encoding=encoding)
    ts_width = _resolve_timestamp_width(df, filepath)
    if value_column is None:
        resolved = _resolve_value_column(df, ts_width=ts_width, filepath=filepath)
    else:
        resolved = value_column
        if resolved < ts_width or resolved >= df.shape[1]:
            raise ValueError(
                f"Loxone-CSV '{filepath}': value_column={resolved} ungültig "
                f"(ts_width={ts_width}, Spalten={df.shape[1]})."
            )
    if ts_width == 2:
        timestamps = _parse_split_timestamps(df)
    else:
        timestamps = _parse_combined_timestamps(df)
    values = _to_numeric_power(df.iloc[:, resolved])
    series = pd.Series(
        values.values,
        index=timestamps,
        name=str(df.columns[resolved]),
    )
    # Stable: equal stamps (the repeated autumn hour) keep file order, so ``keep="last"`` is
    # the later pass; the default sort picked either pass (review of e2668b12).
    series = series[~series.index.isna()]
    if file_order:
        return series
    series = series.sort_index(kind="stable")
    return series[~series.index.duplicated(keep="last")]


def loxone_value_column_headers(
    filepath: str, *, encoding: str = "latin-1"
) -> tuple[int, list[str]]:
    """Return ``(ts_width, headers of value columns after the timestamp).``"""
    path = Path(filepath)
    if not path.is_file():
        raise FileNotFoundError(f"Loxone-CSV nicht gefunden: {filepath}")
    df = _read_loxone_frame(path, encoding=encoding)
    ts_width = _resolve_timestamp_width(df, filepath)
    headers = [str(c) for c in df.columns[ts_width:]]
    return ts_width, headers


def _detect_loxone_csv_sep(path: Path, *, encoding: str) -> tuple[str, str]:
    """Return (sep, decimal) for Loxone/Excel exports.

    Variants:
    - ``;`` + decimal ``,`` (classic Loxone)
    - ``,`` + decimal ``.`` (Excel EN)
    - ``,`` + decimal ``,`` with quoted values (``"0,03"``, Excel DE)
    """
    try:
        with path.open("r", encoding=encoding, errors="replace") as handle:
            header = handle.readline()
            sample = "".join(handle.readline() for _ in range(_SEP_SNIFF_LINES))
    except OSError:
        return ";", ","
    if ";" in header:
        return ";", ","
    if "," not in header:
        return ";", ","
    if _QUOTED_DECIMAL_COMMA.search(sample):
        return ",", ","
    return ",", "."


def _to_numeric_power(values: pd.Series | object) -> pd.Series:
    """Parse power cells; recover German decimal commas left as strings."""
    series = values if isinstance(values, pd.Series) else pd.Series(values)
    numeric = pd.to_numeric(series, errors="coerce")
    if not numeric.isna().any():
        return numeric
    as_str = series.astype(str).str.strip()
    needs_fix = numeric.isna() & as_str.str.match(_GERMAN_DECIMAL_TOKEN.pattern)
    if not bool(needs_fix.any()):
        return numeric
    rewritten = as_str.where(~needs_fix, as_str.str.replace(",", ".", regex=False))
    return pd.to_numeric(rewritten, errors="coerce")


def _read_loxone_frame(path: Path, *, encoding: str) -> pd.DataFrame:
    sep, decimal = _detect_loxone_csv_sep(path, encoding=encoding)
    return pd.read_csv(path, sep=sep, decimal=decimal, header=0, encoding=encoding)


def _resolve_timestamp_width(df: pd.DataFrame, filepath: str) -> int:
    """Return 2 for Datum+Zeit, 1 for combined timestamp in column 0."""
    if df.shape[1] < 2:
        raise ValueError(
            f"Loxone-CSV '{filepath}' hat zu wenige Spalten (erwartet mindestens 2)."
        )
    headers = [str(c).strip().lower() for c in df.columns]
    if headers[0] in _DATE_HEADER_NAMES and headers[1] in _TIME_HEADER_NAMES:
        if df.shape[1] < 3:
            raise ValueError(
                f"Loxone-CSV '{filepath}' hat zu wenige Spalten "
                "(Datum;Zeit plus Wert erwartet)."
            )
        return 2
    if any(hint in headers[0] for hint in _COMBINED_TS_HINTS):
        return 1
    sample = str(df.iloc[0, 0]).strip() if len(df) else ""
    if " " in sample and _looks_like_loxone_date_prefix(sample):
        return 1
    if df.shape[1] >= 3 and _looks_like_date_only(sample):
        time_sample = str(df.iloc[0, 1]).strip()
        if _looks_like_time(time_sample):
            return 2
    if _looks_like_loxone_date_prefix(sample):
        return 1
    raise ValueError(
        f"Loxone-CSV '{filepath}': Zeitstempel nicht erkennbar "
        "(erwartet Datum;Zeit oder kombiniertes Datum/Uhrzeit)."
    )


def _resolve_value_column(df: pd.DataFrame, *, ts_width: int, filepath: str) -> int:
    for index, name in enumerate(df.columns):
        if str(name).strip().lower() == "leistung":
            return index
    value_column = df.shape[1] - 1
    if value_column < ts_width:
        raise ValueError(
            f"Loxone-CSV '{filepath}' hat zu wenige Spalten "
            f"(erwartet mindestens {ts_width + 1})."
        )
    return value_column


def _parse_split_timestamps(df: pd.DataFrame) -> pd.DatetimeIndex:
    combined = df.iloc[:, 0].astype(str) + " " + df.iloc[:, 1].astype(str)
    timestamps = pd.to_datetime(combined, format="%d.%m.%Y %H:%M:%S", errors="coerce")
    if timestamps.isna().all():
        timestamps = pd.to_datetime(combined, format="%d.%m.%Y %H:%M", errors="coerce")
    return timestamps


def _parse_combined_timestamps(df: pd.DataFrame) -> pd.DatetimeIndex:
    raw = df.iloc[:, 0].astype(str)
    iso = raw.str.strip().str.match(_ISO_DATE_PREFIX) & df.iloc[:, 0].notna()
    other = ~iso & df.iloc[:, 0].notna()
    if iso.any() and not other.any():
        # Never ``dayfirst`` on ISO strings: 2024-01-02 became 1 Feb (review 2026-11-28 C1).
        return pd.to_datetime(raw.str.strip(), format="ISO8601", errors="coerce")
    if iso.any():
        raise ValueError(
            "Loxone-CSV: Zeitstempel mischen ISO-Format (JJJJ-MM-TT) und andere Formate "
            f"(z. B. {raw[iso].iloc[0]!r} und {raw[other].iloc[0]!r})."
        )
    timestamps = pd.to_datetime(raw, format="%d.%m.%Y %H:%M:%S", errors="coerce")
    if timestamps.isna().all():
        timestamps = pd.to_datetime(raw, format="%d.%m.%Y %H:%M", errors="coerce")
    if timestamps.isna().all():
        timestamps = pd.to_datetime(raw, dayfirst=True, errors="coerce")
    return timestamps


_ISO_DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2}")


def resample_to_hourly_zoh(series: pd.Series, *, timezone_name: str) -> pd.Series:
    """Zero-order hold to 1 min, then hourly mean (= ∫P dt / 1h).

    Each sample holds until the next one; the last sample holds to the end of its hour (as
    every other value holds until the next change). The hour of the first sample is dropped
    unless the sample is on the full hour: the value before it is unknown, so its mean would
    be no hourly value.

    The index is a naive wall clock in ``timezone_name``; the output stays naive local time.
    Hours that do not exist in that zone (spring DST gap, e.g. 02:00 in Europe/Vienna on the
    last Sunday of March) are dropped, so that day has 23 hours. The repeated autumn hour is
    one naive row fed by both passes (the loaders sort and merge the samples).
    """
    zone = require_timezone(timezone_name)
    cleaned = series.dropna().sort_index(kind="stable")
    cleaned = cleaned[~cleaned.index.duplicated(keep="last")]
    if cleaned.empty:
        return cleaned
    first, last = cleaned.index[0], cleaned.index[-1]
    grid = pd.date_range(
        first.floor("min"),
        last.floor("h") + pd.Timedelta(minutes=59),
        freq="1min",
    )
    minutely = cleaned.resample("1min").ffill().reindex(grid).ffill()
    hourly = minutely.resample("1h").mean().dropna()
    hourly = hourly[hourly.index >= first.floor("min")]
    return hourly[~_nonexistent_local_hours(hourly.index, zone)]


def require_timezone(timezone_name: str) -> ZoneInfo:
    """``ZoneInfo`` for ``timezone_name``; an empty or unknown name raises ``ValueError``."""
    name = str(timezone_name or "").strip()
    if not name:
        raise ValueError("Stündliche Umrechnung: keine Zeitzone angegeben.")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Stündliche Umrechnung: unbekannte Zeitzone '{name}'.") from exc


def _nonexistent_local_hours(index: pd.DatetimeIndex, zone: ZoneInfo) -> np.ndarray:
    """True where the naive wall-clock time does not exist in ``zone`` (spring gap)."""
    if len(index) == 0:
        return np.zeros(0, dtype=bool)
    localized = index.tz_localize(
        zone, ambiguous=np.ones(len(index), dtype=bool), nonexistent="NaT"
    )
    return np.asarray(localized.isna())


def _series_to_hourly(
    df: pd.DataFrame,
    timestamps: pd.Series | pd.DatetimeIndex,
    value_column: int,
    *,
    timezone_name: str,
) -> pd.Series:
    values = _to_numeric_power(df.iloc[:, value_column])
    series = pd.Series(
        values.values,
        index=timestamps,
        name=str(df.columns[value_column]),
    )
    series = series[~series.index.isna()].sort_index(kind="stable")
    return resample_to_hourly_zoh(series, timezone_name=timezone_name)


def _looks_like_date_only(text: str) -> bool:
    if len(text) < 8 or "." not in text or " " in text:
        return False
    try:
        pd.to_datetime(text[:10], format="%d.%m.%Y")
        return True
    except (TypeError, ValueError):
        return False


def _looks_like_loxone_date_prefix(text: str) -> bool:
    if len(text) < 8 or "." not in text:
        return False
    try:
        pd.to_datetime(text[:10], format="%d.%m.%Y")
        return True
    except (TypeError, ValueError):
        return False


def _looks_like_time(text: str) -> bool:
    parts = text.split(":")
    if len(parts) not in (2, 3):
        return False
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        return 0 <= hour <= 23 and 0 <= minute <= 59
    except ValueError:
        return False
