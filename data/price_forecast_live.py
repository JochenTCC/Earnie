"""Live-Vorbereitung: Preisprognose für fehlende Day-Ahead-Slots."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

from data.price_forecast_model import (
    PriceForecastModel,
    load_price_model,
    predict_prices,
)
from data.price_sources import (  # noqa: F401  (partly re-exported)
    PRICE_SOURCE_DAY_AHEAD,
    PRICE_SOURCE_MIRRORED,
    PRICE_SOURCE_PREDICTED,
    is_extrapolated_source,
)
from opendata.refresh import RefreshPolicy, refresh_due
from runtime_store.cycle_duration_stats import (
    EVENT_PRICE_FEATURE_REFRESH,
    record_event as record_cycle_event,
)
from runtime_store.persist_paths import resolve_runtime_prefixed_path
from runtime_store.planning_clock import cache_lookahead_sec, cache_needed_until, planning_now

MISSING_PRICE_STRATEGY_MIRROR = "mirror"
MISSING_PRICE_STRATEGY_FORECAST = "forecast"
DEFAULT_LIVE_BIAS_LOOKBACK_HOURS = 48
DEFAULT_LIVE_BIAS_CAP_CENT = 12.0
MIN_LIVE_BIAS_SAMPLES = 6
DEFAULT_LIVE_BIAS_SEAM_HOURS = 2
DEFAULT_LIVE_BIAS_SEAM_DECAY_HOURS = 8.0
DEFAULT_MODEL_PATH = Path("share/data/price_model_coefficients.json")
LEGACY_MODEL_PATH = Path("data/cache/price_model_coefficients.json")
KIND_FORECAST_WEATHER = "forecast_weather"
KIND_ARCHIVE_WEATHER = "archive_weather"
KIND_ARCHIVE_POWER = "archive_power"
_ARCHIVE_POLICY = RefreshPolicy(
    max_age_s=45 * 60.0, max_fallback_age_s=0.0, retry_ahead_s=0.0, retry_in_use_s=0.0
)
FEATURE_INPUT_POLICIES = {
    KIND_FORECAST_WEATHER: RefreshPolicy(
        max_age_s=3 * 3600.0,
        max_fallback_age_s=6 * 3600.0,
        retry_ahead_s=600.0,
        retry_in_use_s=1800.0,
    ),
    KIND_ARCHIVE_WEATHER: _ARCHIVE_POLICY,
    KIND_ARCHIVE_POWER: _ARCHIVE_POLICY,
}
LIVE_FEATURE_FAILURE_BACKOFF_SEC = 60 * 60

logger = logging.getLogger(__name__)

_model_fallback_warned = False


@dataclass
class _StoredInput:
    fetched_at: float
    frame: pd.DataFrame
    failed_at: float | None = None


# (kind, start date, end date) -> stored input
_feature_input_cache: dict[tuple[str, date, date], _StoredInput] = {}
# reference day -> (EU power, stood-in countries, epoch fetch time)
_power_day_cache: dict[date, tuple[pd.DataFrame, tuple[str, ...], float]] = {}
# frame attribute: stood-in countries
EU_POWER_STAND_IN_ATTR = "eu_power_stand_in"
# mode (archive / live_forecast) -> monotonic time [s] until which no retry
_feature_failure_until: dict[str, float] = {}
_feature_failure_clock = time.monotonic


def _feature_load_error_summary(exc: BaseException) -> str:
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"HTTP {exc.response.status_code}"
    detail = type(exc).__name__
    msg = str(exc).strip()
    if not msg:
        return detail
    compact = msg.split("?")[0]
    if len(compact) > 180:
        compact = compact[:177] + "..."
    return f"{detail}: {compact}"


def get_missing_price_strategy() -> str:
    """``market_prices.missing_price_strategy``: mirror oder forecast (Standard); sonst ValueError."""
    import config

    block = config.Config._read_json_dict(str(config.CONFIG_JSON_PATH)).get("market_prices")
    if not isinstance(block, dict):
        return MISSING_PRICE_STRATEGY_FORECAST
    strategy = str(block.get("missing_price_strategy", MISSING_PRICE_STRATEGY_FORECAST)).strip()
    if strategy not in (MISSING_PRICE_STRATEGY_MIRROR, MISSING_PRICE_STRATEGY_FORECAST):
        raise ValueError(
            "market_prices.missing_price_strategy muss 'mirror' oder 'forecast' sein."
        )
    return strategy


def get_live_bias_enabled() -> bool:
    """``market_prices.live_bias_enabled`` (default True)."""
    import config

    block = config.Config._read_json_dict(str(config.CONFIG_JSON_PATH)).get(
        "market_prices"
    )
    if not isinstance(block, dict):
        return True
    if "live_bias_enabled" not in block:
        return True
    return bool(block.get("live_bias_enabled"))


def get_live_bias_lookback_hours() -> int:
    import config

    block = config.Config._read_json_dict(str(config.CONFIG_JSON_PATH)).get(
        "market_prices"
    )
    raw = (
        block.get("live_bias_lookback_hours", DEFAULT_LIVE_BIAS_LOOKBACK_HOURS)
        if isinstance(block, dict)
        else DEFAULT_LIVE_BIAS_LOOKBACK_HOURS
    )
    hours = int(raw)
    if hours < 1:
        raise ValueError(
            "market_prices.live_bias_lookback_hours muss >= 1 sein."
        )
    return hours


def get_live_bias_cap_cent_kwh() -> float:
    import config

    block = config.Config._read_json_dict(str(config.CONFIG_JSON_PATH)).get(
        "market_prices"
    )
    raw = (
        block.get("live_bias_cap_cent_kwh", DEFAULT_LIVE_BIAS_CAP_CENT)
        if isinstance(block, dict)
        else DEFAULT_LIVE_BIAS_CAP_CENT
    )
    cap = float(raw)
    if cap <= 0:
        raise ValueError("market_prices.live_bias_cap_cent_kwh muss > 0 sein.")
    return cap


def _market_prices_block() -> dict:
    import config

    block = config.Config._read_json_dict(str(config.CONFIG_JSON_PATH)).get("market_prices")
    return block if isinstance(block, dict) else {}


def get_live_bias_seam_hours() -> int:
    """``market_prices.live_bias_seam_hours`` [h], integer ≥ 1; invalid raises."""
    raw = _market_prices_block().get("live_bias_seam_hours", DEFAULT_LIVE_BIAS_SEAM_HOURS)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError("market_prices.live_bias_seam_hours muss eine ganze Zahl >= 1 sein.")
    return raw


def get_live_bias_seam_decay_hours() -> float:
    """``market_prices.live_bias_seam_decay_hours`` [h], ≥ 0 (0 = no seam); invalid raises."""
    import math

    raw = _market_prices_block().get(
        "live_bias_seam_decay_hours", DEFAULT_LIVE_BIAS_SEAM_DECAY_HOURS
    )
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw) or raw < 0:
        raise ValueError("market_prices.live_bias_seam_decay_hours muss eine Zahl >= 0 sein.")
    return float(raw)


def get_forecast_model_path() -> Path:
    global _model_fallback_warned
    import config

    block = config.Config._read_json_dict(str(config.CONFIG_JSON_PATH)).get("market_prices")
    if isinstance(block, dict) and block.get("forecast_model_path"):
        configured = Path(resolve_runtime_prefixed_path(str(block["forecast_model_path"])))
        if configured.exists():
            return configured
        for fallback in (DEFAULT_MODEL_PATH, LEGACY_MODEL_PATH):
            if fallback.exists():
                if not _model_fallback_warned:
                    logger.warning(
                        "Preisprognose: konfiguriertes Modell fehlt (%s) — nutze %s.",
                        configured,
                        fallback,
                    )
                    _model_fallback_warned = True
                return fallback
        return configured
    if DEFAULT_MODEL_PATH.exists():
        return DEFAULT_MODEL_PATH
    return LEGACY_MODEL_PATH


def load_configured_model() -> PriceForecastModel | None:
    path = get_forecast_model_path()
    if not path.exists():
        return None
    return load_price_model(path)


def _align_live_feature_index(frame: pd.DataFrame) -> pd.DataFrame:
    import config

    tz_name = config.get_planning_timezone()
    idx = frame.index
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    localized = idx.tz_convert(tz_name).tz_localize(None)
    aligned = frame.copy()
    aligned.index = localized
    return aligned


def _archive_latest_complete_day() -> date:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(_archive_timezone_name())
    return datetime.now(tz).date() - timedelta(days=1)


def _archive_timezone_name() -> str:
    import sys

    tz_name = "UTC"
    cfg = sys.modules.get("config")
    if (
        cfg is not None
        and getattr(cfg, "CONFIG", None) is not None
        and callable(getattr(cfg, "get_planning_timezone", None))
    ):
        try:
            tz_name = str(cfg.get_planning_timezone())
        except Exception:
            tz_name = "UTC"
    return tz_name


def _day_length_hours(day: date, tz_name: str) -> float:
    from datetime import timezone
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(tz_name)
    start = datetime.combine(day, datetime.min.time(), tz).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), datetime.min.time(), tz).astimezone(
        timezone.utc
    )
    return (end - start).total_seconds() / 3600.0


def _power_reference_day() -> date:
    tz_name = _archive_timezone_name()
    latest = _archive_latest_complete_day()
    day = latest
    while _day_length_hours(day, tz_name) < 24.0:
        day -= timedelta(days=1)
    if day != latest:
        logger.info(
            "Preisprognose: EU-Leistungs-Referenztag %s statt %s (%s hat wegen der "
            "Zeitumstellung keine 24 Stunden).",
            day.isoformat(),
            latest.isoformat(),
            latest.isoformat(),
        )
    return day


def _archive_covers_slot_range(slot_datetimes: list) -> bool:
    from data.market_prices import normalize_price_slot

    if not slot_datetimes:
        return False
    latest_archive_day = _archive_latest_complete_day()
    slots = [normalize_price_slot(dt) for dt in slot_datetimes]
    return max(slot.date() for slot in slots) <= latest_archive_day


def _enrich_merged_features(merged: pd.DataFrame) -> pd.DataFrame | None:
    from data.price_forecast_model import enrich_model_features

    if merged.empty:
        return None
    return enrich_model_features(_align_live_feature_index(merged))


def _cached_eu_power_day(ref_day: date) -> tuple[pd.DataFrame, tuple[str, ...]]:
    from data.eu_market_features import fetch_eu_power_hourly_with_stand_in, load_country_shares
    from runtime_store.planning_clock import cache_entry_fresh

    cached = _power_day_cache.get(ref_day)
    if cached is not None:
        frame, stand_in, fetched_at = cached
        if not stand_in or cache_entry_fresh(fetched_at, LIVE_FEATURE_FAILURE_BACKOFF_SEC):
            return frame, stand_in
    logger.info(
        "Preisprognose: lade EU-Leistungs-Archiv für %s (gecacht)…",
        ref_day.isoformat(),
    )
    record_cycle_event(EVENT_PRICE_FEATURE_REFRESH)
    frame, stand_in = fetch_eu_power_hourly_with_stand_in(
        ref_day, ref_day + timedelta(days=1), load_country_shares()
    )
    _power_day_cache[ref_day] = (frame, stand_in, time.time())
    return frame, stand_in


def _drop_outdated_inputs(now: float) -> None:
    for key, stored in list(_feature_input_cache.items()):
        policy = FEATURE_INPUT_POLICIES[key[0]]
        if now - stored.fetched_at >= max(policy.max_age_s, policy.max_fallback_age_s):
            _feature_input_cache.pop(key, None)


def _stored_stand_in(
    kind: str, start: date, end: date, now: float
) -> tuple[_StoredInput, pd.DataFrame] | None:
    policy = FEATURE_INPUT_POLICIES[kind]
    exact = _feature_input_cache.get((kind, start, end))
    if exact is not None and policy.usable_after_failure(exact.fetched_at, now):
        return exact, exact.frame
    covering = [
        stored
        for (stored_kind, first, stop), stored in _feature_input_cache.items()
        if stored_kind == kind
        and first <= start
        and end <= stop
        and policy.usable_after_failure(stored.fetched_at, now)
    ]
    if not covering:
        return None
    newest = max(covering, key=lambda stored: stored.fetched_at)
    days = newest.frame.index.date
    return newest, newest.frame.loc[(days >= start) & (days < end)]


def _cached_feature_input(kind: str, start: date, end: date, fetch) -> pd.DataFrame:
    policy = FEATURE_INPUT_POLICIES[kind]
    key = (kind, start, end)
    now = time.time()
    needed_until = cache_needed_until()
    stored = _feature_input_cache.get(key)
    if stored is not None and (
        refresh_due(stored.fetched_at, now, policy, needed_until=needed_until) is None
    ):
        return stored.frame
    stand_in = _stored_stand_in(kind, start, end, now)
    if stand_in is not None and policy.retry_pending(
        stand_in[0].failed_at, now, ahead=needed_until is not None
    ):
        return stand_in[1]
    record_cycle_event(EVENT_PRICE_FEATURE_REFRESH)
    try:
        frame = fetch()
    except (OSError, ValueError, RuntimeError) as exc:
        if stand_in is None:
            raise
        stand_in[0].failed_at = now
        logger.warning(
            "Preisprognose: EU-Wetter nicht ladbar (%s), gespeicherte Prognose von vor "
            "%.0f min wird verwendet.",
            _feature_load_error_summary(exc),
            (now - stand_in[0].fetched_at) / 60,
        )
        return stand_in[1]
    now = time.time()
    _drop_outdated_inputs(now)
    _feature_input_cache[key] = _StoredInput(now, frame)
    return frame


def _build_archive_feature_frame(slots: list[datetime]) -> pd.DataFrame | None:
    from data.eu_market_features import fetch_eu_power_hourly, fetch_eu_weather_hourly

    start = min(slot.date() for slot in slots)
    end = max(slot.date() for slot in slots) + timedelta(days=1)
    weather = _cached_feature_input(
        KIND_ARCHIVE_WEATHER, start, end, lambda: fetch_eu_weather_hourly(start, end)
    )
    power = _cached_feature_input(
        KIND_ARCHIVE_POWER, start, end, lambda: fetch_eu_power_hourly(start, end)
    )
    return _enrich_merged_features(power.join(weather, how="inner"))


def _build_forecast_feature_frame(slots: list[datetime]) -> pd.DataFrame | None:
    import time

    from data.eu_market_features import (
        fetch_eu_weather_forecast_hourly,
        remap_power_by_hour_of_day,
    )

    start = min(slot.date() for slot in slots)
    end = max(slot.date() for slot in slots) + timedelta(days=1)
    t0 = time.perf_counter()
    logger.debug(
        "Preisprognose: Live-Features %s..%s (%d Stunden-Slots)…",
        start.isoformat(),
        (end - timedelta(days=1)).isoformat(),
        len(slots),
    )
    weather = _cached_feature_input(
        KIND_FORECAST_WEATHER, start, end, lambda: fetch_eu_weather_forecast_hourly(start, end)
    )
    t_weather = time.perf_counter() - t0
    ref_day = _power_reference_day()
    power_ref, stand_in = _cached_eu_power_day(ref_day)
    power = remap_power_by_hour_of_day(power_ref, slots)
    merged = power.join(weather, how="inner")
    frame = _enrich_merged_features(merged)
    if frame is not None and stand_in:
        frame.attrs[EU_POWER_STAND_IN_ATTR] = stand_in
    elapsed = time.perf_counter() - t0
    logger.log(
        logging.INFO if elapsed >= 1.0 else logging.DEBUG,
        "Preisprognose: Live-Features %s..%s fertig in %.1fs (Wetter %.1fs, rows=%s).",
        start.isoformat(),
        (end - timedelta(days=1)).isoformat(),
        elapsed,
        t_weather,
        0 if frame is None else len(frame),
    )
    return frame


def build_live_feature_frame_for_slots(slot_datetimes: list) -> pd.DataFrame | None:
    """EU-Features für OLS-Prognose fehlender Day-Ahead-Slots (ohne AT-Preise)."""
    from data.market_prices import normalize_price_slot

    if not slot_datetimes:
        return None

    slots = [normalize_price_slot(dt) for dt in slot_datetimes]
    hour_slots = sorted({s.replace(minute=0, second=0, microsecond=0) for s in slots})
    use_archive = _archive_covers_slot_range(slot_datetimes)
    mode = "archive" if use_archive else "live_forecast"
    retry_at = _feature_failure_until.get(mode)
    if retry_at is not None and _feature_failure_clock() + cache_lookahead_sec() < retry_at:
        logger.debug(
            "Preisprognose: EU-Features (mode=%s) nach Fehler pausiert, nächster Versuch in %.0f min.",
            mode,
            (retry_at - _feature_failure_clock()) / 60,
        )
        return None
    try:
        frame = (
            _build_archive_feature_frame(hour_slots)
            if use_archive
            else _build_forecast_feature_frame(hour_slots)
        )
        _feature_failure_until.pop(mode, None)
        if frame is None or frame.empty:
            return None
        return frame
    except (OSError, ValueError, requests.HTTPError, RuntimeError) as exc:
        _feature_failure_until[mode] = (
            _feature_failure_clock() + LIVE_FEATURE_FAILURE_BACKOFF_SEC
        )
        logger.warning(
            "Preisprognose: EU-Features nicht ladbar (%s, mode=%s) — "
            "Spiegelung als Fallback für fehlende Slots; nächster Versuch in %d min.",
            _feature_load_error_summary(exc),
            mode,
            LIVE_FEATURE_FAILURE_BACKOFF_SEC // 60,
        )
        return None


def compute_rolling_epex_bias_cent(
    day_ahead_by_slot: dict[datetime, float],
    *,
    forecast_model: PriceForecastModel,
    reference_slot: datetime,
    lookback_hours: int,
    cap_cent_kwh: float = DEFAULT_LIVE_BIAS_CAP_CENT,
    min_samples: int = MIN_LIVE_BIAS_SAMPLES,
    feature_frame: pd.DataFrame | None = None,
) -> tuple[float | None, int]:
    """(Capped bias [ct/kWh], positive = above model, or None; sample count) before ``reference_slot``."""
    lookback_slots = lookback_hour_slots(reference_slot, lookback_hours)
    if feature_frame is None:
        feature_frame = build_live_feature_frame_for_slots(lookback_slots)
    if feature_frame is None or feature_frame.empty:
        logger.warning(
            "Preisprognose: live bias — keine Features für Lookback."
        )
        return None, 0

    residuals = hourly_residuals_cent(
        day_ahead_by_slot, forecast_model=forecast_model, hour_slots=lookback_slots, feature_frame=feature_frame
    )

    if len(residuals) < min_samples:
        logger.warning(
            "Preisprognose: live bias — zu wenige Samples (%d < %d).",
            len(residuals),
            min_samples,
        )
        return None, len(residuals)

    bias = sum(residuals) / len(residuals)
    capped = max(-cap_cent_kwh, min(cap_cent_kwh, bias))
    logger.info(
        "Preisprognose: live bias %.3f Cent/kWh (raw %.3f, n=%d, cap=±%.1f).",
        capped,
        bias,
        len(residuals),
        cap_cent_kwh,
    )
    return capped, len(residuals)


def lookback_hour_slots(reference_slot: datetime, hours: int) -> list[datetime]:
    """The ``hours`` clock hours before ``reference_slot`` (newest first), as slot keys."""
    from data.market_prices import normalize_price_slot
    from optimizer.slot_duration import fixed_offset_local, floor_to_hour_slot, slot_zone

    ref = floor_to_hour_slot(normalize_price_slot(reference_slot))
    zone = slot_zone(ref)
    return [fixed_offset_local(ref - timedelta(hours=back), zone) for back in range(1, hours + 1)]


def _hour_actual_cent(day_ahead_by_slot: dict[datetime, float], hour_slot: datetime) -> float | None:
    prices = [
        day_ahead_by_slot[slot]
        for slot in (hour_slot + timedelta(minutes=minutes) for minutes in (0, 15, 30, 45))
        if slot in day_ahead_by_slot
    ]
    return sum(prices) / len(prices) if prices else None


def hourly_residuals_cent(
    day_ahead_by_slot: dict[datetime, float],
    *,
    forecast_model: PriceForecastModel,
    hour_slots: list[datetime],
    feature_frame: pd.DataFrame,
) -> list[float]:
    """Price residuals [ct/kWh], positive = above model, of the hours with price and features."""
    from optimizer.slot_duration import floor_to_hour_slot

    residuals: list[float] = []
    for slot in hour_slots:
        actual = _hour_actual_cent(day_ahead_by_slot, floor_to_hour_slot(slot))
        if actual is None:
            continue
        lookup = slot.replace(tzinfo=None) if feature_frame.index.tz is None else slot
        if lookup not in feature_frame.index:
            parent = floor_to_hour_slot(lookup)
            if parent not in feature_frame.index:
                continue
            lookup = parent
        predicted = float(predict_prices(forecast_model, feature_frame.loc[[lookup]])[0])
        residuals.append(float(actual) - predicted)
    return residuals


def compute_seam_anchor_cent(
    day_ahead_by_slot: dict[datetime, float],
    *,
    forecast_model: PriceForecastModel,
    seam_slot: datetime,
    seam_hours: int,
    cap_cent_kwh: float,
    feature_frame: pd.DataFrame,
) -> float | None:
    """Capped mean residual [ct/kWh] of the ``seam_hours`` before ``seam_slot``; None if one is missing."""
    residuals = hourly_residuals_cent(
        day_ahead_by_slot,
        forecast_model=forecast_model,
        hour_slots=lookback_hour_slots(seam_slot, seam_hours),
        feature_frame=feature_frame,
    )
    if len(residuals) < seam_hours:
        logger.warning(
            "Preisprognose: Anschluss an %s ohne Werte (%d von %d Stunden) — nur live bias.",
            seam_slot,
            len(residuals),
            seam_hours,
        )
        return None
    anchor = sum(residuals) / len(residuals)
    return max(-cap_cent_kwh, min(cap_cent_kwh, anchor))


def live_lookback_feature_frame(
    lookback_slots: list[datetime],
    *,
    planning_start: datetime,
    forecast_feature_frame: pd.DataFrame | None,
) -> pd.DataFrame | None:
    """Feature frame for the bias window; None when past hours fail to load or there is nothing."""
    from optimizer.slot_duration import floor_to_hour_slot

    start_hour = floor_to_hour_slot(planning_start)
    past = [slot for slot in lookback_slots if slot < start_hour]
    frames: list[pd.DataFrame] = []
    if forecast_feature_frame is not None and not forecast_feature_frame.empty:
        frames.append(forecast_feature_frame)
    if past:
        past_frame = build_live_feature_frame_for_slots(past)
        if past_frame is None or past_frame.empty:
            logger.warning(
                "Preisprognose: live bias — keine Features für die %d Lookback-Stunden vor %s.",
                len(past),
                start_hour,
            )
            return None
        frames.append(past_frame)
    if not frames:
        return None
    if len({frame.index.tz is None for frame in frames}) > 1:
        frames = [_naive_planning_index(frame) for frame in frames]
    merged = pd.concat(frames)
    return merged[~merged.index.duplicated(keep="first")].sort_index()


def _naive_planning_index(frame: pd.DataFrame) -> pd.DataFrame:
    if frame.index.tz is None:
        return frame
    import config

    out = frame.copy()
    out.index = frame.index.tz_convert(config.get_planning_timezone()).tz_localize(None)
    return out


def resolve_market_slots_kwargs(target_hours: list) -> dict:
    """Kwargs für market_prices.resolve_market_slots aus config.json."""
    strategy = get_missing_price_strategy()
    kwargs: dict = {"missing_price_strategy": strategy}
    if strategy != MISSING_PRICE_STRATEGY_FORECAST:
        return kwargs

    model_path = get_forecast_model_path()
    model = load_configured_model()
    if model is None:
        logger.warning(
            "Preisprognose: Modell nicht gefunden (%s) — Fallback Spiegelung.",
            model_path,
        )
        kwargs["missing_price_strategy"] = MISSING_PRICE_STRATEGY_MIRROR
        return kwargs

    kwargs["forecast_model"] = model
    kwargs["forecast_model_path"] = model_path
    feature_frame = build_live_feature_frame_for_slots(target_hours)
    if feature_frame is not None and not feature_frame.empty:
        kwargs["forecast_feature_frame"] = feature_frame
        stand_in = feature_frame.attrs.get(EU_POWER_STAND_IN_ATTR)
        if stand_in:
            kwargs["eu_power_stand_in"] = tuple(stand_in)
        kwargs["live_bias_enabled"] = get_live_bias_enabled()
        if kwargs["live_bias_enabled"]:
            kwargs["live_bias_lookback_hours"] = get_live_bias_lookback_hours()
            kwargs["live_bias_cap_cent_kwh"] = get_live_bias_cap_cent_kwh()
            kwargs["live_bias_seam_hours"] = get_live_bias_seam_hours()
            kwargs["live_bias_seam_decay_hours"] = get_live_bias_seam_decay_hours()
        return kwargs

    kwargs["missing_price_strategy"] = MISSING_PRICE_STRATEGY_MIRROR
    kwargs.pop("forecast_model", None)
    kwargs.pop("forecast_model_path", None)
    return kwargs
