"""Day-Ahead-Preise für das rollierende 24h-Fenster inkl. Spiegel-Extrapolation."""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
from tared import api

import config
from data.ols_forecaster import METHOD_OLS, OlsForecaster, SeamAnchor
from data.price_sources import (
    PRICE_SOURCE_DAY_AHEAD,
    PRICE_SOURCE_MIRRORED,
    PRICE_SOURCE_PREDICTED,
)

logger = logging.getLogger(__name__)

MAX_MIRROR_LOOKBACK_DAYS = 7  # as far back as Earnie-TarEd's MirrorForecaster looks
# Longest hole inside the price data that epex_prices_for_slots fills with the previous price
# (spring DST hour, a single missing archive value); a longer one raises.
MAX_PRICE_GAP = timedelta(minutes=60)
_HOUR = pd.Timedelta(hours=1)
MAX_FORECAST_HOURS = 72  # as Earnie-TarEd's publisher; tared.api does not export it
_SLOT = timedelta(minutes=15)
MISSING_PRICE_STRATEGY_MIRROR = "mirror"
MISSING_PRICE_STRATEGY_FORECAST = "forecast"
_PRICE_SOURCE_BY_METHOD = {
    api.METHOD_EXACT: PRICE_SOURCE_DAY_AHEAD,
    api.METHOD_MIRROR: PRICE_SOURCE_MIRRORED,
    METHOD_OLS: PRICE_SOURCE_PREDICTED,
}


def normalize_price_slot(dt: datetime) -> datetime:
    """Quarter-hour slot in planning timezone (config: runtime_settings.timezone_name).

    Returned with the fixed local offset of its instant (``fixed_offset_local``): the two
    occurrences of the repeated autumn hour are different keys, a ``ZoneInfo`` key would
    merge them. A naive ``dt`` is local wall clock (first occurrence when ambiguous).
    """
    from zoneinfo import ZoneInfo

    from optimizer.slot_duration import fixed_offset_local, normalize_quarter_hour_slot

    tz = ZoneInfo(config.get_planning_timezone())
    aware = dt.replace(tzinfo=tz) if dt.tzinfo is None else dt
    return normalize_quarter_hour_slot(fixed_offset_local(aware, tz))


def index_market_data_by_slot(market_data: list[dict[str, Any]]) -> dict[datetime, dict[str, Any]]:
    """Index raw market data by quarter-hour slot (mean on true duplicates)."""
    buckets: dict[datetime, list[float]] = {}
    for item in market_data:
        ts = item.get("timestamp")
        if ts is None:
            continue
        slot = normalize_price_slot(ts)
        try:
            price = float(item["price_buy"])
        except (KeyError, TypeError, ValueError):
            continue
        buckets.setdefault(slot, []).append(price)

    indexed: dict[datetime, dict[str, Any]] = {}
    for slot, prices in buckets.items():
        epex = sum(prices) / len(prices)
        indexed[slot] = {
            "timestamp": slot,
            "hour": slot.hour,
            "price_buy": round(epex, 4),
        }
    return indexed


def price_source_for_method(method: str) -> str:
    """Slot label (``price_source``) for an Earnie-TarEd price method; an unknown method is an error."""
    try:
        return _PRICE_SOURCE_BY_METHOD[method]
    except KeyError:
        raise ValueError(f"Unbekannte Preismethode {method!r}.") from None


def _known_quarter_hours(
    by_slot: dict[datetime, dict[str, Any]],
) -> dict[datetime, float]:
    """Known prices per quarter-hour (UTC keys); an hourly sample fills its missing quarter-hours."""
    from optimizer.slot_duration import floor_to_hour_slot

    known = {slot: float(row["price_buy"]) for slot, row in by_slot.items()}
    for slot, price in list(known.items()):
        if floor_to_hour_slot(slot) != slot:
            continue
        for minutes in (15, 30, 45):
            known.setdefault(slot + timedelta(minutes=minutes), price)
    return {slot.astimezone(UTC): price for slot, price in known.items()}


def _append_mirrored_slot(
    resolved: list[dict[str, Any]],
    slot: datetime,
    epex: float,
) -> None:
    resolved.append(
        {
            "slot_datetime": slot,
            "hour": slot.hour,
            "price_buy": epex,
            "price_source": price_source_for_method(api.METHOD_MIRROR),
        }
    )


def _append_predicted_slot(
    resolved: list[dict[str, Any]],
    slot: datetime,
    epex_cent: float,
    *,
    forecast_model_path: Path | None = None,
    eu_power_live_source: str | None = None,
    eu_power_stand_in: tuple[str, ...] | None = None,
    live_bias_cent_kwh: float | None = None,
) -> None:
    row: dict[str, Any] = {
        "slot_datetime": slot,
        "hour": slot.hour,
        "price_buy": round(float(epex_cent), 4),
        "price_source": price_source_for_method(METHOD_OLS),
    }
    if forecast_model_path is not None:
        row["forecast_model_path"] = str(forecast_model_path)
    if eu_power_live_source is not None:
        row["eu_power_live_source"] = eu_power_live_source
    if eu_power_stand_in:
        row["eu_power_stand_in"] = list(eu_power_stand_in)
    if live_bias_cent_kwh is not None:
        row["live_bias_cent_kwh"] = float(live_bias_cent_kwh)
    resolved.append(row)


def _day_ahead_epex_by_slot(
    by_slot: dict[datetime, dict[str, Any]],
) -> dict[datetime, float]:
    return {slot: float(row["price_buy"]) for slot, row in by_slot.items()}


def _missing_blocks(missing: list[datetime]) -> list[list[datetime]]:
    """Contiguous runs of missing UTC quarter-hours (sorted input)."""
    blocks: list[list[datetime]] = []
    for slot in missing:
        if blocks and slot - blocks[-1][-1] == _SLOT:
            blocks[-1].append(slot)
        else:
            blocks.append([slot])
    return blocks


def _resolve_live_corrections(
    by_slot: dict[datetime, dict[str, Any]],
    blocks: list[list[datetime]],
    *,
    planning_start: datetime,
    forecast_model: Any,
    forecast_feature_frame: pd.DataFrame | None,
    live_bias_enabled: bool,
    live_bias_lookback_hours: int,
    live_bias_cap_cent_kwh: float,
    live_bias_seam_hours: int,
    live_bias_seam_decay_hours: float,
    live_bias_feature_frame: pd.DataFrame | None,
) -> list[tuple[float | None, SeamAnchor | None]]:
    """Bias and seam anchor per contiguous block of missing slots.

    Each block gets its own window ending at its first slot, so a gap earlier in the horizon
    (one missing hour today) does not move the seam of tomorrow's block. The features of all
    windows are fetched once.
    """
    if not live_bias_enabled or forecast_model is None or not blocks:
        return [(None, None)] * len(blocks)
    from data.price_forecast_live import live_lookback_feature_frame, lookback_hour_slots

    feature_frame = live_bias_feature_frame
    if feature_frame is None:
        hours = max(live_bias_lookback_hours, live_bias_seam_hours)
        lookback = sorted(
            {slot for block in blocks for slot in lookback_hour_slots(normalize_price_slot(block[0]), hours)}
        )
        feature_frame = live_lookback_feature_frame(
            lookback,
            planning_start=planning_start,
            forecast_feature_frame=forecast_feature_frame,
        )
    if feature_frame is None or feature_frame.empty:
        logger.warning("Preisprognose: live bias — keine Features für Lookback.")
        return [(None, None)] * len(blocks)
    day_ahead = _day_ahead_epex_by_slot(by_slot)
    return [
        _resolve_block_correction(
            day_ahead,
            normalize_price_slot(block[0]),
            forecast_model=forecast_model,
            feature_frame=feature_frame,
            live_bias_lookback_hours=live_bias_lookback_hours,
            live_bias_cap_cent_kwh=live_bias_cap_cent_kwh,
            live_bias_seam_hours=live_bias_seam_hours,
            live_bias_seam_decay_hours=live_bias_seam_decay_hours,
        )
        for block in blocks
    ]


def _resolve_block_correction(
    day_ahead: dict[datetime, float],
    seam_slot: datetime,
    *,
    forecast_model: Any,
    feature_frame: pd.DataFrame,
    live_bias_lookback_hours: int,
    live_bias_cap_cent_kwh: float,
    live_bias_seam_hours: int,
    live_bias_seam_decay_hours: float,
) -> tuple[float | None, SeamAnchor | None]:
    """Rolling bias over the hours before ``seam_slot``, and the seam anchor there.

    The window ends at the block's first predicted slot, so it includes the known prices of the
    horizon itself (e.g. the rest of today before tomorrow's Day-Ahead is published).
    """
    from data.price_forecast_live import compute_rolling_epex_bias_cent, compute_seam_anchor_cent

    bias, _n = compute_rolling_epex_bias_cent(
        day_ahead,
        forecast_model=forecast_model,
        reference_slot=seam_slot,
        lookback_hours=live_bias_lookback_hours,
        cap_cent_kwh=live_bias_cap_cent_kwh,
        feature_frame=feature_frame,
    )
    if bias is None or live_bias_seam_decay_hours <= 0:
        return bias, None
    anchor = compute_seam_anchor_cent(
        day_ahead,
        forecast_model=forecast_model,
        seam_slot=seam_slot,
        seam_hours=live_bias_seam_hours,
        cap_cent_kwh=live_bias_cap_cent_kwh,
        feature_frame=feature_frame,
    )
    if anchor is None:
        return bias, None
    logger.info(
        "Preisprognose: Anschluss ab %s mit %.3f Cent/kWh, nach %.1f h live bias %.3f.",
        seam_slot,
        anchor,
        live_bias_seam_decay_hours,
        bias,
    )
    return bias, SeamAnchor(
        start=seam_slot.astimezone(UTC),
        anchor_cent=anchor,
        decay_hours=live_bias_seam_decay_hours,
    )


def _check_forecast_span(start: datetime, end: datetime) -> None:
    if end - start > timedelta(hours=MAX_FORECAST_HOURS):
        raise ValueError(
            f"Prognosezeitraum {start.astimezone(UTC):%Y-%m-%d %H:%M} bis "
            f"{end.astimezone(UTC):%Y-%m-%d %H:%M} UTC ist länger als {MAX_FORECAST_HOURS} h."
        )


def _forecast_missing_slots(
    missing: list[datetime],
    known: dict[datetime, float],
    tz: ZoneInfo,
    *,
    ols_blocks: list[tuple[list[datetime], OlsForecaster]],
) -> dict[datetime, tuple[float, str]]:
    """Price and method per missing UTC slot: OLS where it has features, else Earnie-TarEd's mirror.

    ``ols_blocks`` pairs each contiguous block of missing slots with its forecaster (own bias
    and seam); empty without OLS.
    """
    if not missing:
        return {}
    start, end = min(missing), max(missing) + _SLOT
    _check_forecast_span(start, end)
    filled: dict[datetime, tuple[float, str]] = {}
    for block, ols in ols_blocks:
        predicted = ols.forecast(known, block[0], block[-1] + _SLOT)
        filled.update({slot: (predicted[slot], METHOD_OLS) for slot in block if slot in predicted})
    rest = [slot for slot in missing if slot not in filled]
    if not rest:
        return filled
    mirror = api.builtin_forecaster(api.METHOD_MIRROR, tz)
    mirrored = mirror.forecast(known, min(rest), max(rest) + _SLOT)
    for slot in rest:
        if slot not in mirrored:
            local = slot.astimezone(tz)
            raise ValueError(
                f"Kein Day-Ahead-Preis für {local:%Y-%m-%d %H:%M} und keine Spiegelquelle "
                f"innerhalb von {MAX_MIRROR_LOOKBACK_DAYS} Tagen verfügbar. "
                "Abrufzeitraum erweitern oder später erneut versuchen."
            )
        filled[slot] = (float(mirrored[slot]), api.METHOD_MIRROR)
    return filled


def resolve_market_slots(
    market_data: list[dict[str, Any]],
    target_hours: list[datetime],
    *,
    missing_price_strategy: str = MISSING_PRICE_STRATEGY_MIRROR,
    forecast_model: Any | None = None,
    forecast_feature_frame: pd.DataFrame | None = None,
    forecast_model_path: Path | None = None,
    eu_power_live_source: str | None = None,
    eu_power_stand_in: tuple[str, ...] | None = None,
    live_bias_enabled: bool = False,
    live_bias_lookback_hours: int = 48,
    live_bias_cap_cent_kwh: float = 12.0,
    live_bias_seam_hours: int = 2,
    live_bias_seam_decay_hours: float = 8.0,
    live_bias_feature_frame: pd.DataFrame | None = None,
) -> list[dict[str, Any]]:
    """
    Liefert Börsenpreis-Slots (``price_buy``) für target_hours (beliebige Länge >= 1).

    Endkundenpreise (``k_act``) kommen danach für die ganze Liste aus dem Tarif
    (``data.backtesting_prices.enrich_slots_import_prices``, Earnie-TarEd).

    Fehlende Day-Ahead-Stunden: Spiegelung (Standard, Earnie-TarEd ``MirrorForecaster``) oder
    OLS-Prognose bei missing_price_strategy='forecast' (``OlsForecaster``, ein Earnie-TarEd-Forecaster;
    Slots ohne Features: Spiegelung). Stündliche Werte gelten für alle vier Viertelstunden ihrer
    Stunde. Der Prognosezeitraum (erster bis letzter fehlender Slot) ist höchstens
    ``MAX_FORECAST_HOURS`` lang, sonst ``ValueError``.

    Live bias (only with ``live_bias_enabled``), per contiguous block of missing slots: rolling
    Day-Ahead−OLS residual over the ``live_bias_lookback_hours`` before the block, capped by
    ``live_bias_cap_cent_kwh`` (default ±12 Cent/kWh). Seam: the first predicted slot starts at
    the residual of the last ``live_bias_seam_hours`` known hours, which decays linearly into the
    bias over ``live_bias_seam_decay_hours`` (0 = no seam). The lookback features come from
    ``live_bias_feature_frame`` (SE: the training CSV), else from the live Energy-Charts /
    Open-Meteo fetch (hours before the planning start) and ``forecast_feature_frame``.
    """
    if not target_hours:
        raise ValueError("resolve_market_slots erfordert mindestens eine Zielstunde.")
    if missing_price_strategy not in (
        MISSING_PRICE_STRATEGY_MIRROR,
        MISSING_PRICE_STRATEGY_FORECAST,
    ):
        raise ValueError(
            "missing_price_strategy muss 'mirror' oder 'forecast' sein."
        )

    by_slot = index_market_data_by_slot(market_data)
    known = _known_quarter_hours(by_slot)
    tz = ZoneInfo(config.get_planning_timezone())
    slots = [normalize_price_slot(target_dt) for target_dt in target_hours]
    missing = sorted({slot.astimezone(UTC) for slot in slots} - known.keys())
    use_ols = (
        missing_price_strategy == MISSING_PRICE_STRATEGY_FORECAST
        and forecast_model is not None
        and forecast_feature_frame is not None
    )
    blocks = _missing_blocks(missing) if use_ols else []
    corrections = _resolve_live_corrections(
        by_slot,
        blocks,
        planning_start=min(slots),
        forecast_model=forecast_model,
        forecast_feature_frame=forecast_feature_frame,
        live_bias_enabled=live_bias_enabled,
        live_bias_lookback_hours=live_bias_lookback_hours,
        live_bias_cap_cent_kwh=live_bias_cap_cent_kwh,
        live_bias_seam_hours=live_bias_seam_hours,
        live_bias_seam_decay_hours=live_bias_seam_decay_hours,
        live_bias_feature_frame=live_bias_feature_frame,
    )
    ols_blocks = [
        (block, OlsForecaster(forecast_model, forecast_feature_frame, tz=tz, bias_cent=bias, seam=seam))
        for block, (bias, seam) in zip(blocks, corrections, strict=True)
    ]
    ols_by_slot = {slot: ols for block, ols in ols_blocks for slot in block}
    forecast = _forecast_missing_slots(missing, known, tz, ols_blocks=ols_blocks)
    resolved: list[dict[str, Any]] = []

    for slot in slots:
        slot_utc = slot.astimezone(UTC)
        epex = known.get(slot_utc)
        if epex is not None:
            resolved.append(
                {
                    "slot_datetime": slot,
                    "hour": slot.hour,
                    "price_buy": epex,
                    "price_source": price_source_for_method(api.METHOD_EXACT),
                }
            )
            continue
        epex, method = forecast[slot_utc]
        if method == METHOD_OLS:
            _append_predicted_slot(
                resolved,
                slot,
                epex,
                forecast_model_path=forecast_model_path,
                eu_power_live_source=eu_power_live_source,
                eu_power_stand_in=eu_power_stand_in,
                live_bias_cent_kwh=ols_by_slot[slot_utc].offset_cent(slot_utc),
            )
        else:
            _append_mirrored_slot(resolved, slot, epex)

    return resolved


def resolve_24h_market_slots(
    market_data: list[dict[str, Any]],
    target_hours: list[datetime],
) -> list[dict[str, Any]]:
    """Kompatibilitäts-Wrapper; bevorzugt resolve_market_slots direkt."""
    return resolve_market_slots(market_data, target_hours)


def mirrored_price_share(resolved_slots: list[dict[str, Any]]) -> float:
    """Anteil gespiegelter Preise (0.0–1.0)."""
    if not resolved_slots:
        return 0.0
    mirrored = sum(
        1 for slot in resolved_slots if slot.get("price_source") == PRICE_SOURCE_MIRRORED
    )
    return mirrored / len(resolved_slots)


def epex_prices_for_slots(
    prices_df: pd.DataFrame,
    slot_datetimes: list[datetime],
) -> list[float]:
    """EPEX Cent/kWh je Planungs-Slot; native QH kept, hourly series expanded.

    A slot takes its own price, or the price of its hour when the series is hourly. A hole
    inside the data of at most ``MAX_PRICE_GAP`` (spring DST hour, a single missing archive
    value) takes the previous price and logs a warning. Every other missing slot raises:
    before the first price, after the last one, or inside a longer hole.
    """
    from optimizer.slot_duration import floor_to_hour_slot

    series = prices_df["price_cent_kwh"]
    if not isinstance(series.index, pd.DatetimeIndex):
        raise ValueError("prices_df index must be DatetimeIndex for epex_prices_for_slots.")
    # Drop tz for naive slot_datetimes used in SE; keep aligned lookup keys.
    idx = series.index
    if getattr(idx, "tz", None) is not None:
        series = series.copy()
        series.index = idx.tz_localize(None)
    if series.empty and slot_datetimes:
        raise ValueError("Keine Börsenpreise geladen; die Slots lassen sich nicht bepreisen.")

    out: list[float] = []
    filled: list[datetime] = []
    for slot in slot_datetimes:
        key = pd.Timestamp(slot).to_pydatetime().replace(tzinfo=None)
        if key in series.index:
            out.append(float(series.loc[key]))
            continue
        parent = pd.Timestamp(floor_to_hour_slot(key))
        if parent in series.index and _sample_step(series, parent) == _HOUR:
            out.append(float(series.loc[parent]))
            continue
        out.append(_bounded_gap_price(series, key))
        filled.append(key)
    if filled:
        logger.warning(
            "Börsenpreise: %d Slot(s) ohne Preis mit dem vorherigen Preis gefüllt "
            "(Lücke ≤ %d min, erster %s).",
            len(filled),
            int(MAX_PRICE_GAP.total_seconds() // 60),
            f"{filled[0]:%Y-%m-%d %H:%M}",
        )
    return out


def _bounded_gap_price(series: pd.Series, key: datetime) -> float:
    """Previous price for a slot inside a hole of at most ``MAX_PRICE_GAP``; else raise."""
    loaded = f"geladen: {series.index.min():%Y-%m-%d %H:%M} – {series.index.max():%Y-%m-%d %H:%M}"
    prior = series.loc[:key]
    later = series.loc[key:]
    if prior.empty:
        raise ValueError(f"Kein Börsenpreis für {key:%Y-%m-%d %H:%M}: liegt vor den Preisdaten ({loaded}).")
    if later.empty:
        raise ValueError(f"Kein Börsenpreis für {key:%Y-%m-%d %H:%M}: liegt nach den Preisdaten ({loaded}).")
    hole = later.index[0] - prior.index[-1] - _sample_step(series, prior.index[-1])
    if hole > MAX_PRICE_GAP:
        raise ValueError(
            f"Kein Börsenpreis für {key:%Y-%m-%d %H:%M}: Lücke von {int(hole.total_seconds() // 60)} min "
            f"in den Preisdaten (erlaubt ≤ {int(MAX_PRICE_GAP.total_seconds() // 60)} min; {loaded})."
        )
    return float(prior.iloc[-1])


def _sample_step(series: pd.Series, stamp: pd.Timestamp) -> pd.Timedelta:
    """Duration the sample at ``stamp`` covers: the shorter distance to a neighbouring sample
    (a hole next to it is longer than the series' cadence); one hour for a single sample."""
    pos = series.index.get_loc(stamp)
    index = series.index
    steps = [index[pos + 1] - stamp] if pos + 1 < len(index) else []
    if pos > 0:
        steps.append(stamp - index[pos - 1])
    return min(steps) if steps else _HOUR
