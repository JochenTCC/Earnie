"""Schedule-Logik für allgemeine Verbraucher (type generic)."""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta

WEEKS_PER_YEAR = 52
DEFAULT_START_HOUR = 12
MAX_START_SHIFT_H = 12.0
_EPS = 1e-9


def is_fixed_start(start_shift_h: float) -> bool:
    return float(start_shift_h) <= 0.0


def is_fully_flexible(start_shift_h: float) -> bool:
    return float(start_shift_h) >= MAX_START_SHIFT_H


def eligible_start_hours(start_hour: int, start_shift_h: float) -> frozenset[int]:
    """Erlaubte Startstunden pro Tag (mod 24). shift >= 12 → alle 24 h."""
    if is_fully_flexible(start_shift_h):
        return frozenset(range(24))
    center = int(start_hour) % 24
    shift = int(float(start_shift_h))
    return frozenset((center + offset) % 24 for offset in range(-shift, shift + 1))


def reject_legacy_start_flexibility(schedule: dict) -> None:
    """Reject legacy start_flexibility (use start_shift_h)."""
    if "start_flexibility" in schedule:
        raise ValueError(
            "schedule.start_flexibility ist nicht mehr unterstützt — "
            "bitte start_shift_h verwenden."
        )


def derive_duration_h(consumer: dict) -> float | None:
    """Rückrechnung duration_h aus annual_kwh wenn im Schedule fehlend."""
    schedule = consumer.get("schedule") or {}
    duration = float(schedule.get("duration_h", 0.0) or 0.0)
    if duration > 0:
        return duration
    runs = int(schedule.get("runs_per_week", 0) or 0)
    nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    annual = float(consumer.get("annual_kwh", 0.0) or 0.0)
    if runs <= 0 or nominal <= 0 or annual <= 0:
        return None
    denominator = nominal * runs * WEEKS_PER_YEAR
    if denominator <= 0:
        return None
    return annual / denominator


def validate_generic_schedule(
    schedule: dict, *, runs_per_week: int, may_cross_midnight: bool = False
) -> None:
    """Range checks on the stored values (before any normalization, fail loud).

    A run must end by midnight (``start_hour + duration_h <= 24``): the day profile, the day
    target and the allowed hours all book one run inside its calendar day. A continuous load
    (``duration_h >= 24``, see ``is_continuous_schedule``) is the exception, and so is the
    pool filter (``may_cross_midnight``): it plans through its own window, which handles runs
    past midnight (``optimizer/filter_context.py``; maintainer decision 2026-11-30).
    """
    if runs_per_week <= 0:
        return
    duration = _schedule_number(schedule, "duration_h", default=0.0)
    if duration <= 0:
        raise ValueError("schedule.duration_h muss > 0 sein wenn runs_per_week > 0.")
    if schedule.get("start_hour") is None:
        raise ValueError("schedule.start_hour ist Pflicht wenn runs_per_week > 0.")
    start_raw = schedule["start_hour"]
    start_hour = _schedule_number(schedule, "start_hour", default=0.0)
    if start_hour != int(start_hour) or start_hour < 0 or start_hour > 23:
        raise ValueError(
            f"schedule.start_hour muss eine ganze Stunde zwischen 0 und 23 sein "
            f"(ist {start_raw!r})."
        )
    shift = _schedule_number(schedule, "start_shift_h", default=0.0)
    if shift < 0 or shift > MAX_START_SHIFT_H:
        raise ValueError(
            f"schedule.start_shift_h muss zwischen 0 und {MAX_START_SHIFT_H:g} liegen "
            f"(ist {schedule.get('start_shift_h')!r})."
        )
    if not may_cross_midnight and duration < 24.0 - _EPS and start_hour + duration > 24.0 + _EPS:
        raise ValueError(
            f"schedule: Lauf ab {int(start_hour):02d}:00 Uhr mit {duration:g} h endet nach "
            "Mitternacht. Ein Lauf muss am selben Tag enden (start_hour + duration_h <= 24); "
            "Startzeit früher legen oder Dauer kürzen."
        )


def _schedule_number(schedule: dict, key: str, *, default: float) -> float:
    raw = schedule.get(key)
    if raw is None:
        return default
    if isinstance(raw, bool):
        raise ValueError(f"schedule.{key} muss eine Zahl sein (ist {raw!r}).")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"schedule.{key} muss eine Zahl sein (ist {raw!r}).") from None
    if not math.isfinite(value):
        raise ValueError(f"schedule.{key} muss eine endliche Zahl sein (ist {raw!r}).")
    return value


def normalize_generic_schedule(
    raw: dict | None, *, may_cross_midnight: bool = False
) -> dict | None:
    if not isinstance(raw, dict):
        return None
    runs = int(raw.get("runs_per_week", 0) or 0)
    if runs <= 0:
        return None
    reject_legacy_start_flexibility(raw)
    # Validate the stored values first: clamping before would hide out-of-range input.
    validate_generic_schedule(raw, runs_per_week=runs, may_cross_midnight=may_cross_midnight)
    return {
        "runs_per_week": runs,
        "duration_h": _schedule_number(raw, "duration_h", default=0.0),
        "start_hour": int(_schedule_number(raw, "start_hour", default=0.0)),
        "start_shift_h": _schedule_number(raw, "start_shift_h", default=0.0),
    }


def is_continuous_schedule(consumer: dict) -> bool:
    """Dauerlast: generic mit Lauf >= 24 h an jedem Wochentag (z. B. Server, Dev-PC).

    Such a run never ends inside one book window, so it is no flex run: SE books it
    as fixed load in every slot (``optimizer.fixed_load``), the reference model
    already does (constant ``nominal_power_kw``).
    """
    if consumer.get("type") != "generic":
        return False
    schedule = consumer.get("schedule")
    if not isinstance(schedule, dict):
        return False
    duration_h = float(schedule.get("duration_h", 0.0) or 0.0)
    runs = int(schedule.get("runs_per_week", 0) or 0)
    nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    return duration_h >= 24.0 - _EPS and runs >= 7 and nominal > 0.0


def continuous_window_kwh(consumer: dict, slot_datetimes: list[datetime]) -> float:
    """Energie einer Dauerlast über die Slots (nominal × Slotdauer × Anzahl Slots)."""
    from optimizer.slot_duration import DEFAULT_DT_H

    nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    return round(nominal * float(DEFAULT_DT_H) * len(slot_datetimes), 3)


def generic_annual_kwh(consumer: dict) -> float:
    from house_config.consumption_csv import consumer_uses_profile_csv

    if consumer_uses_profile_csv(consumer):
        return float(consumer.get("annual_kwh", 0.0) or 0.0)
    schedule = consumer.get("schedule")
    if not schedule:
        return float(consumer.get("annual_kwh", 0.0) or 0.0)
    runs = int(schedule.get("runs_per_week", 0) or 0)
    if runs <= 0:
        return 0.0
    duration = float(schedule.get("duration_h", 0.0) or 0.0)
    nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    from house_config.profiles_consumers import ANNUAL_KWH_ENTERED_KEY, nominal_power_is_default

    entered = consumer.get(ANNUAL_KWH_ENTERED_KEY)
    if nominal_power_is_default(consumer) and entered is not None:
        # The planning default is no measured power: keep the entered annual energy.
        return float(entered)
    if duration <= 0 or nominal <= 0:
        return float(consumer.get("annual_kwh", 0.0) or 0.0)
    return nominal * duration * runs * WEEKS_PER_YEAR


def run_weekdays_for_day(day: date, runs_per_week: int) -> int:
    """Wie viele Läufe an diesem Kalendertag (gleichmäßige Verteilung über die Woche)."""
    if runs_per_week <= 0:
        return 0
    if runs_per_week >= 7:
        return runs_per_week // 7 + (1 if day.weekday() < runs_per_week % 7 else 0)
    step = 7 / runs_per_week
    for run_index in range(runs_per_week):
        weekday = int(run_index * step) % 7
        if weekday == day.weekday():
            return 1
    return 0


def _duration_hour_weights(duration_h: float) -> list[float]:
    """
    Anteil je Stundenslot für einen Lauf der Dauer ``duration_h``.

    Beispiel: 0.25 → [0.25]; 1.5 → [1.0, 0.5]; 2.0 → [1.0, 1.0].
    Summe der Gewichte = duration_h (Energie = nominal × Summe).
    """
    if duration_h <= _EPS:
        return []
    full_hours = int(math.floor(duration_h + _EPS))
    remainder = duration_h - full_hours
    weights = [1.0] * full_hours
    if remainder > _EPS:
        weights.append(remainder)
    return weights


def _apply_run_block(hourly: list[float], start_hour: int, duration_h: float, power_kw: float) -> None:
    """Schreibt mittlere Leistung (kW) so dass Summe(kW) = power_kw × duration_h."""
    for offset, weight in enumerate(_duration_hour_weights(duration_h)):
        hour = (start_hour + offset) % 24
        hourly[hour] += power_kw * weight


def generic_hourly_kw_for_day(consumer: dict, day: date) -> list[float]:
    """Baseline-Tagesprofil: Läufe an Referenz-start_hour."""
    hourly = [0.0] * 24
    schedule = consumer.get("schedule")
    if not schedule:
        return hourly
    runs = int(schedule.get("runs_per_week", 0) or 0)
    if runs <= 0:
        return hourly
    duration_h = float(schedule.get("duration_h", 0.0) or 0.0)
    nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    start_hour = int(schedule.get("start_hour", DEFAULT_START_HOUR)) % 24
    if duration_h <= 0 or nominal <= 0:
        return hourly
    run_count = run_weekdays_for_day(day, runs)
    for _ in range(run_count):
        _apply_run_block(hourly, start_hour, duration_h, nominal)
    return hourly


def generic_daily_target_kwh_for_day(consumer: dict, day: date) -> float:
    """Tagesenergie aus Anzahl Läufe an diesem Tag."""
    schedule = consumer.get("schedule")
    if not schedule:
        return 0.0
    duration_h = float(schedule.get("duration_h", 0.0) or 0.0)
    nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    runs = int(schedule.get("runs_per_week", 0) or 0)
    if duration_h <= 0 or nominal <= 0 or runs <= 0:
        return 0.0
    run_count = run_weekdays_for_day(day, runs)
    return nominal * duration_h * run_count


def generic_reference_run_end(day: date, start_hour: int, duration_h: float) -> datetime:
    """Ende des Referenz-Laufs (start_hour + duration_h) am Kalendertag."""
    start = datetime.combine(day, time(hour=int(start_hour) % 24))
    return start + timedelta(hours=max(0.0, float(duration_h)))


def generic_daily_target_kwh_for_window_day(
    consumer: dict,
    day: date,
    slot_datetimes: list[datetime],
    window_end: datetime,
) -> float:
    """
    Tagesenergie nur wenn der Referenz-Lauf vor window_end enden kann und
    mindestens eine erlaubte Stunde im Fenster liegt (07:00-Anker).
    """
    day_kwh = generic_daily_target_kwh_for_day(consumer, day)
    if day_kwh <= 0.0:
        return 0.0
    schedule = consumer.get("schedule") or {}
    duration_h = float(schedule.get("duration_h", 0.0) or 0.0)
    if duration_h <= 0.0:
        return 0.0
    start_hour = int(schedule.get("start_hour", DEFAULT_START_HOUR)) % 24
    start_shift_h = float(schedule.get("start_shift_h", 0.0) or 0.0)
    hours_in_window = {slot_dt.hour for slot_dt in slot_datetimes if slot_dt.date() == day}
    if not hours_in_window:
        return 0.0
    allowed = generic_allowed_slot_hours(start_hour, start_shift_h, duration_h)
    if not (hours_in_window & allowed):
        return 0.0
    if generic_reference_run_end(day, start_hour, duration_h) > window_end:
        return 0.0
    return day_kwh


def generic_flex_target_kwh_for_window(
    consumer: dict,
    slot_datetimes: list[datetime],
    window_end: datetime,
) -> float:
    """Summiert lieferbare Generic-Flex-kWh über alle Kalendertage im Fenster.

    A continuous load (``is_continuous_schedule``) is slot-aligned instead: its run
    never ends before ``window_end``, the energy is nominal × hours in the window.
    """
    if not slot_datetimes:
        return 0.0
    if is_continuous_schedule(consumer):
        return continuous_window_kwh(consumer, slot_datetimes)
    dates = {slot_dt.date() for slot_dt in slot_datetimes}
    total = sum(
        generic_daily_target_kwh_for_window_day(consumer, day, slot_datetimes, window_end)
        for day in dates
    )
    return round(total, 3)


def generic_allowed_slot_hours(
    start_hour: int,
    start_shift_h: float,
    duration_h: float,
) -> frozenset[int]:
    """Stunden 0–23, in denen der Lauf liegen darf (Start im Fenster, Dauer im selben Tag)."""
    weights = _duration_hour_weights(duration_h)
    if not weights:
        return frozenset()
    allowed: set[int] = set()
    for start in eligible_start_hours(start_hour, start_shift_h):
        for offset in range(len(weights)):
            hour = start + offset
            if hour < 24:
                allowed.add(hour)
    return frozenset(allowed)


def format_start_window_caption(start_hour: int, start_shift_h: float) -> str:
    if is_fully_flexible(start_shift_h):
        return "Startzeitpunkt vollständig frei (Verschiebung 12 h)."
    if is_fixed_start(start_shift_h):
        return f"Fixer Start um {start_hour:02d}:00 Uhr."
    # Same hours as eligible_start_hours, named from first to last start so a window past midnight
    # reads 22:00–02:00 and not as the sorted hours 00:00–23:00.
    center = int(start_hour) % 24
    shift = int(float(start_shift_h))
    if shift == 0:
        return f"Erlaubter Start: {center:02d}:00 Uhr."
    first, last = (center - shift) % 24, (center + shift) % 24
    return f"Erlaubter Start: {first:02d}:00–{last:02d}:00 Uhr."
