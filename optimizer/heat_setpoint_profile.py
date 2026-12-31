"""Daily pattern of the controller's store setpoint. Spec: internal doc ``heat-setpoint-learning``."""
from __future__ import annotations

import statistics
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

SLOTS_PER_DAY = 96
KEEP_DAYS = 28
MIN_CLASS_DAYS = 3
MIN_KNOWN_SLOTS = 48
RAISED_SHARE = 0.5
RAISED_TOLERANCES = 2.0
RECENT_VALUES = 5
HALF_LIFE_DAYS = 7.0
CHECK_DAYS = 7
REPORT_DAYS = 14
FORECAST_DAYS = 3

CLASS_WORKDAY = "workday"
CLASS_FREE = "free"
DAY_CLASSES = (CLASS_WORKDAY, CLASS_FREE)

STATUS_ACTIVE = "active"
STATUS_LEARNING = "learning"
STATUS_NOT_BETTER = "not_better"
STATUS_ABSENT = "absent"

_EPS = 1e-9


@dataclass(frozen=True)
class CountedDay:
    day: date
    base_c: float
    tolerance_c: float
    values_c: list[float | None]
    raised: list[bool | None]


def slot_index(moment: datetime) -> int | None:
    """Local quarter hour 0..95 of an aware moment; ``None`` in an hour the clock change repeats or skips."""
    if moment.tzinfo is None:
        raise ValueError(f"heat_setpoint_profile: moment without time zone: {moment!r}")
    if moment.replace(fold=0).utcoffset() != moment.replace(fold=1).utcoffset():
        return None
    return moment.hour * 4 + moment.minute // 15


def counted_day(day: date, record: dict[str, Any]) -> CountedDay | None:
    """The day with its raised slots; ``None`` when absent or with too few known slots."""
    values = record["setpoint_c"]
    if len(values) != SLOTS_PER_DAY:
        raise ValueError(f"heat_setpoint_profile: {day} has {len(values)} slots, not {SLOTS_PER_DAY}.")
    known = sorted(v for v in values if v is not None)
    if record["absent"] or len(known) < MIN_KNOWN_SLOTS:
        return None
    base = known[(len(known) - 1) // 4]
    tolerance = float(record["tolerance_c"])
    limit = base + RAISED_TOLERANCES * tolerance + _EPS
    return CountedDay(
        day=day,
        base_c=base,
        tolerance_c=tolerance,
        values_c=list(values),
        raised=[None if v is None else v > limit for v in values],
    )


def counted_days(records: dict[str, dict[str, Any]]) -> list[CountedDay]:
    """All countable days, oldest first."""
    days = (counted_day(date.fromisoformat(key), records[key]) for key in sorted(records))
    return [day for day in days if day is not None]


def _history(
    days: list[CountedDay], target: date, day_class: str, class_of: Callable[[date], str]
) -> list[CountedDay]:
    oldest = target - timedelta(days=KEEP_DAYS)
    return [d for d in days if oldest <= d.day < target and class_of(d.day) == day_class]


def _raised_share(history: list[CountedDay], slot: int, target: date) -> float | None:
    known = [
        (0.5 ** ((target - d.day).days / HALF_LIFE_DAYS), d.raised[slot])
        for d in history
        if d.raised[slot] is not None
    ]
    if not known:
        return None
    return sum(weight for weight, raised in known if raised) / sum(weight for weight, _ in known)


def _raised_level_c(history: list[CountedDay], slot: int) -> float | None:
    raised = [d.values_c[slot] for d in history if d.raised[slot]]
    return round(max(raised[-RECENT_VALUES:]), 2) if raised else None


def _expected(share: float | None) -> bool | None:
    return None if share is None else share >= RAISED_SHARE - _EPS


def _class_profile(history: list[CountedDay], target: date) -> dict[str, Any]:
    if len(history) < MIN_CLASS_DAYS:
        return {"days": len(history), "raised": None, "share": None, "level_c": None}
    shares = [_raised_share(history, slot, target) for slot in range(SLOTS_PER_DAY)]
    return {
        "days": len(history),
        "raised": [_expected(share) for share in shares],
        "share": [None if share is None else round(share, 3) for share in shares],
        "level_c": [_raised_level_c(history, slot) for slot in range(SLOTS_PER_DAY)],
    }


def _day_check(
    day: CountedDay, days: list[CountedDay], class_of: Callable[[date], str]
) -> tuple[int, int, float] | None:
    history = _history(days, day.day, class_of(day.day), class_of)
    if len(history) < MIN_CLASS_DAYS:
        return None
    pairs = [
        (_expected(_raised_share(history, slot, day.day)), actual)
        for slot, actual in enumerate(day.raised)
    ]
    pairs = [(e, a) for e, a in pairs if e is not None and a is not None]
    count = len(pairs)
    if count < 2:
        return None
    raised = sum(actual for _, actual in pairs)
    wrong = sum(expected != actual for expected, actual in pairs)
    return count, wrong, 2.0 * raised * (count - raised) / (count - 1)


def check_forecasts(
    days: list[CountedDay], today: date, class_of: Callable[[date], str], *, window_days: int
) -> dict[str, Any]:
    """Slots checked and wrong over the last ``window_days``; ``hold_wrong``: with the present setpoint held."""
    oldest = today - timedelta(days=window_days)
    checks = [_day_check(d, days, class_of) for d in days if oldest <= d.day < today]
    done = [check for check in checks if check is not None]
    return {
        "days": len(done),
        "slots": sum(check[0] for check in done),
        "wrong": sum(check[1] for check in done),
        "hold_wrong": round(sum(check[2] for check in done), 1),
    }


def _status(profile_today: dict[str, Any], check: dict[str, Any], *, absent: bool) -> str:
    if absent:
        return STATUS_ABSENT
    if profile_today["raised"] is None:
        return STATUS_LEARNING
    if 0 < check["wrong"] >= check["hold_wrong"]:
        return STATUS_NOT_BETTER
    return STATUS_ACTIVE


def build_forecast(
    records: dict[str, dict[str, Any]],
    now: datetime,
    class_of: Callable[[date], str],
    *,
    absent: bool,
) -> dict[str, Any]:
    """Setpoint forecast per day class, the class of the next days and the check of the last days."""
    today = now.date()
    days = [d for d in counted_days(records) if d.day < today]
    profiles = {
        name: _class_profile(_history(days, today, name, class_of), today) for name in DAY_CLASSES
    }
    check = check_forecasts(days, today, class_of, window_days=CHECK_DAYS)
    recent = days[-RECENT_VALUES:]
    ahead = [today + timedelta(days=offset) for offset in range(FORECAST_DAYS)]
    return {
        "status": _status(profiles[class_of(today)], check, absent=absent),
        "at": now.isoformat(timespec="seconds"),
        "base_c": round(statistics.median(d.base_c for d in recent), 2) if recent else None,
        "tolerance_c": recent[-1].tolerance_c if recent else None,
        "day_classes": {day.isoformat(): class_of(day) for day in ahead},
        "profiles": profiles,
        "check": check,
        "check_report": check_forecasts(days, today, class_of, window_days=REPORT_DAYS),
    }


def _clock(slot: int) -> str:
    return f"{slot // 4:02d}:{slot % 4 * 15:02d}"


def raised_windows(profile: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Raised windows of a day profile as ``from``/``to`` [local time] and ``level_c``; ``None`` without a profile."""
    raised = profile["raised"]
    if raised is None:
        return None
    windows: list[dict[str, Any]] = []
    start: int | None = None
    for slot, flag in enumerate([*raised, False]):
        if flag and start is None:
            start = slot
        elif not flag and start is not None:
            levels = profile["level_c"][start:slot]
            windows.append(
                {"from": _clock(start), "to": _clock(slot), "level_c": round(statistics.median(levels), 2)}
            )
            start = None
    return windows


def forecast_summary(forecast: dict[str, Any]) -> dict[str, Any]:
    """Short form of a forecast for the history: status, windows of today and the checks."""
    if "profiles" not in forecast:
        return dict(forecast)
    day, day_class = next(iter(forecast["day_classes"].items()))
    profile = forecast["profiles"][day_class]
    return {
        "status": forecast["status"],
        "day": day,
        "day_class": day_class,
        "days": {name: item["days"] for name, item in forecast["profiles"].items()},
        "base_c": forecast["base_c"],
        "raised_today": raised_windows(profile),
        "check": forecast["check"],
        "check_report": forecast["check_report"],
    }
