"""Normalize raw power series to hourly kW: unit (W/kW), sign, digital 0/1 scaling, resampling."""
from __future__ import annotations

import logging

import pandas as pd

from data.loxone_csv_timeseries import resample_to_hourly_zoh

# Records keep the name they had before the split out of consumption_csv.
logger = logging.getLogger("house_config.consumption_csv")

# Soft floor for Hauskonfigurator import/normalize (short CSVs allowed for QC).
MIN_HOURS_IMPORT = 1
# Unit detection on the 99th percentile of |P|: above 100 it is W, up to 50 it is kW, in
# between it is unclear (fails loud).
_UNIT_QUANTILE = 0.99
_WATT_HIGH_THRESHOLD = 100.0
_KW_HIGH_LIMIT = 50.0
_DIGITAL_MATCH_FRACTION = 0.95
_DIGITAL_TOLERANCE = 1e-6
# ``pd.Series.attrs`` key: the canonical CSV declared W (values already converted to kW).
_DECLARED_KW_ATTR = "earnie_declared_kw"


def normalize_hourly_power_kw(
    series: pd.Series,
    *,
    min_hours: int = MIN_HOURS_IMPORT,
    source: str = "",
    digital_scale_kw: float | None = None,
    preserve_sign: bool = False,
    timezone_name: str,
) -> list[tuple[str, float]]:
    """Unit/sign/resample to 1h; require min_hours samples.

    ``preserve_sign=True`` keeps bipolar series (battery/grid: + into system).
    ``timezone_name``: zone of the naive wall clock; hours in its spring DST gap are dropped.
    """
    if series.empty:
        raise ValueError(f"Profil-CSV '{source}' enthält keine Datenzeilen.")
    declared_kw = bool(series.attrs.get(_DECLARED_KW_ATTR, False))
    cleaned = series.dropna().sort_index(kind="stable")
    cleaned = cleaned[~cleaned.index.duplicated(keep="last")]
    if cleaned.empty:
        raise ValueError(f"Profil-CSV '{source}' enthält keine gültigen Werte.")
    scaled = _normalize_power_unit(cleaned, source=source, declared_kw=declared_kw)
    if preserve_sign:
        signed = scaled
    else:
        signed = _normalize_consumption_sign(scaled, source=source)
    signed = _maybe_scale_digital(signed, digital_scale_kw, source=source)
    hourly = _resample_to_hourly(signed, timezone_name=timezone_name)
    if len(hourly) < min_hours:
        raise ValueError(
            f"Profil-CSV '{source}' hat nach Normalisierung nur {len(hourly)} Stunden "
            f"(mindestens {min_hours} erforderlich)."
        )
    return [
        (ts.strftime("%Y-%m-%d %H:%M:%S"), float(value))
        for ts, value in hourly.items()
    ]


def is_digital_on_off_series(series: pd.Series) -> bool:
    """True if ≥95% of finite samples are within tolerance of 0 or 1."""
    if series.empty:
        return False
    values = series.dropna().astype(float)
    if values.empty:
        return False
    near_zero = (values.abs() <= _DIGITAL_TOLERANCE).sum()
    near_one = ((values - 1.0).abs() <= _DIGITAL_TOLERANCE).sum()
    return float(near_zero + near_one) / float(len(values)) >= _DIGITAL_MATCH_FRACTION


def _maybe_scale_digital(
    series: pd.Series,
    digital_scale_kw: float | None,
    *,
    source: str,
) -> pd.Series:
    if digital_scale_kw is None:
        return series
    if digital_scale_kw <= 0.0:
        raise ValueError(
            f"Profil-CSV '{source}': Nennleistung für Digital-Skalierung muss > 0 sein "
            f"(got {digital_scale_kw})."
        )
    if not is_digital_on_off_series(series):
        raise ValueError(
            f"Profil-CSV '{source}' ist kein digitales 0/1-Signal — "
            "Skalierung mit Nennleistung nicht möglich."
        )
    logger.info(
        "Profil-CSV '%s': digitales Signal × Nennleistung %.3f kW.",
        source,
        digital_scale_kw,
    )
    return series * float(digital_scale_kw)


def _normalize_power_unit(
    series: pd.Series, *, source: str, declared_kw: bool = False
) -> pd.Series:
    """W or kW from the high end of |P|, not the median.

    The median of a PV series (night), an idle battery or a heat pump with short runtime is
    near 0 even in W, so it read W as kW (factor 1000). The 99th percentile sees the load
    itself. Between the two bounds the unit is unclear and the import fails.

    ``declared_kw``: the file named its unit (canonical header ``power_w``, already converted
    to kW). No guessing then, so a small device in W (p99 40 W) is not read as 40 kW; values
    still above the kW limit fail loud.
    """
    p99_abs = float(series.abs().quantile(_UNIT_QUANTILE))
    if declared_kw:
        if p99_abs > _KW_HIGH_LIMIT:
            raise ValueError(
                f"Profil-CSV '{source}': laut Kopfzeile Watt, umgerechnet ist der 99 %-Wert "
                f"|P| = {p99_abs:.1f} kW unplausibel hoch. Einheit der Spalte prüfen."
            )
        return series
    if p99_abs > _WATT_HIGH_THRESHOLD:
        logger.info(
            "Profil-CSV '%s': 99%%-Wert |P|=%.1f wirkt wie Watt — Division durch 1000.",
            source,
            p99_abs,
        )
        return series / 1000.0
    if p99_abs > _KW_HIGH_LIMIT:
        raise ValueError(
            f"Profil-CSV '{source}': Einheit unklar (99 %-Wert |P| = {p99_abs:.1f}). "
            f"Als Watt wären das höchstens {p99_abs / 1000.0:.3f} kW, als Kilowatt ein "
            "ungewöhnlich hoher Verbrauch. Die Werte bitte in kW (oder W mit größeren "
            "Werten) hochladen."
        )
    return series


def _normalize_consumption_sign(series: pd.Series, *, source: str) -> pd.Series:
    """Earnie convention: consumption is positive kW."""
    nonzero = series[series.ne(0.0)]
    if nonzero.empty:
        return series
    negative_share = float((nonzero < 0).mean())
    if negative_share > 0.5:
        logger.info(
            "Profil-CSV '%s': Mehrheit negativ — Vorzeichen invertiert (Verbrauch positiv).",
            source,
        )
        return -series
    return series


def _resample_to_hourly(series: pd.Series, *, timezone_name: str) -> pd.Series:
    """Zero-order hold to 1 min, then hourly mean (= ∫P dt / 1h)."""
    return resample_to_hourly_zoh(series, timezone_name=timezone_name)
