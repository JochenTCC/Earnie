"""Zeitfenster, Deadlines und Schedule-Hilfen für Ladekontexte."""
from __future__ import annotations

from datetime import datetime, timedelta, time, timezone

from integrations import ehal_live
from settings.ehal_marker_resolve import marker_get_evcs_ready_by_time
from runtime_store.planning_clock import planning_now

_LOXONE_WEEKDAY_NAMES = {
    "montag": 0,
    "dienstag": 1,
    "mittwoch": 2,
    "donnerstag": 3,
    "freitag": 4,
    "samstag": 5,
    "sonntag": 6,
}

def _wall_time_like(reference: datetime, wall: datetime) -> datetime:
    """Local clock time ``wall`` as an instant.

    Matrix slots carry the fixed UTC offset of their own instant. Another day can have another
    one (clock change), so the time zone of the plan decides, not the offset of ``reference``.
    """
    from data.eu_market_time import planning_timezone
    from optimizer.slot_duration import fixed_offset_local

    zone = planning_timezone()
    in_plan_zone = reference.utcoffset() == reference.astimezone(zone).utcoffset()
    if isinstance(reference.tzinfo, timezone) and in_plan_zone:
        return fixed_offset_local(wall.replace(tzinfo=zone), zone)
    return wall.replace(tzinfo=reference.tzinfo)


def _align_like(reference: datetime, dt: datetime) -> datetime:
    """Vergleichbare Datetimes: naive Config-Zeiten an reference (z. B. Matrix-Slot) anpassen."""
    if reference.tzinfo is None:
        if dt.tzinfo is None:
            return dt
        return dt.replace(tzinfo=None)
    if dt.tzinfo is None:
        return _wall_time_like(reference, dt)
    if dt.tzinfo != reference.tzinfo:
        return dt.astimezone(reference.tzinfo)
    return dt


def matrix_slot_start(matrix: list, index: int) -> datetime:
    """Start time of a matrix slot, to the quarter hour.

    For every comparison with a moment (deadline, arrival, latest start). A row without
    ``slot_datetime`` knows only its hour.
    """
    slot = matrix[index].get("slot_datetime")
    if isinstance(slot, datetime):
        return slot
    return matrix_slot_datetime(matrix, index)


def matrix_slot_datetime(matrix: list, index: int) -> datetime:
    """Full hour of a matrix slot: the plan hour of thermal plans and hourly windows.

    Not for comparisons with a deadline or an arrival: use ``matrix_slot_start``.
    """
    row = matrix[index]
    slot = row.get("slot_datetime")
    if isinstance(slot, datetime):
        return slot.replace(minute=0, second=0, microsecond=0)
    row_date = row.get("date")
    hour = int(row.get("hour", 0)) % 24
    if row_date is not None:
        if isinstance(row_date, datetime):
            row_date = row_date.date()
        return datetime.combine(row_date, time(hour=hour))
    return planning_now().replace(hour=hour, minute=0, second=0, microsecond=0)


def matrix_charging_anchor(matrix: list) -> datetime | None:
    """Expliziter Abfahrt-/Fertig-Zeitpunkt (Backtesting-Fenster-Ende), falls gesetzt."""
    if not matrix:
        return None
    anchor = matrix[0].get("charging_anchor")
    if isinstance(anchor, datetime):
        return anchor.replace(minute=0, second=0, microsecond=0)
    return None


def charging_schedule_enabled(consumer: dict) -> bool:
    sched = consumer.get("charging_schedule")
    return bool(sched and sched.get("enabled"))


def schedule_day_key(dt: datetime) -> str:
    return "weekend" if dt.weekday() >= 5 else "weekday"


def config_day_schedule(consumer: dict, dt: datetime) -> dict:
    sched = consumer.get("charging_schedule") or {}
    return sched.get(schedule_day_key(dt), {}) or {}


def parse_loxone_time_hm(text: str) -> time | None:
    for fmt in ("%H:%M", "%H:%M:%S"):
        try:
            parsed = datetime.strptime(text.strip(), fmt)
            return parsed.time().replace(second=0, microsecond=0)
        except ValueError:
            continue
    return None


def parse_loxone_relative_ready_by(text: str, from_dt: datetime) -> datetime | None:
    """Parst Loxone-Relative wie 'Heute, 23:30', 'Morgen, 06:00', 'Montag, 12:30'."""
    if ", " not in text:
        return None
    label, time_part = text.split(", ", 1)
    label = label.strip().lower()
    clock = parse_loxone_time_hm(time_part)
    if clock is None:
        return None

    if label == "heute":
        candidate = _align_like(from_dt, datetime.combine(from_dt.date(), clock))
        if candidate <= from_dt:
            tomorrow = from_dt.date() + timedelta(days=1)
            candidate = _align_like(from_dt, datetime.combine(tomorrow, clock))
        return candidate

    if label == "morgen":
        return _align_like(
            from_dt, datetime.combine(from_dt.date() + timedelta(days=1), clock)
        )

    target_weekday = _LOXONE_WEEKDAY_NAMES.get(label)
    if target_weekday is not None:
        for offset in range(8):
            day = from_dt.date() + timedelta(days=offset)
            if day.weekday() != target_weekday:
                continue
            candidate = _align_like(from_dt, datetime.combine(day, clock))
            if candidate > from_dt:
                return candidate
        return None

    return None


def _deadline_from_unix(unix_ts: float, from_dt: datetime) -> datetime:
    tz = from_dt.tzinfo
    if tz is None:
        import config
        from zoneinfo import ZoneInfo

        tz = ZoneInfo(config.get_planning_timezone())
    parsed = datetime.fromtimestamp(unix_ts, tz=tz).replace(second=0, microsecond=0)
    if from_dt.tzinfo is None:
        parsed = parsed.replace(tzinfo=None)
    return _align_like(from_dt, parsed)


# Numbers from here up to the Unix range are Loxone time (seconds since 2009-01-01; the bound is
# early 2012). Smaller ones above HHMM name no time.
_LOXONE_SECONDS_MIN = 100_000_000


def _unix_from_epoch_seconds(v: float) -> float | None:
    """Unix time of a Unix or Loxone timestamp, ``None`` for any other number."""
    return ehal_live.normalize_loxone_time_to_unix(v) if v >= _LOXONE_SECONDS_MIN else None


def _strip_short_weekday_prefix(text: str) -> str:
    """Legacy 'Mo, 12:34' → '12:34' when the prefix isn't a full weekday/heute/morgen token."""
    if ", " not in text:
        return text
    prefix, remainder = text.split(", ", 1)
    low = prefix.strip().lower()
    if low in _LOXONE_WEEKDAY_NAMES or low in ("heute", "morgen"):
        return text
    if len(prefix) <= 3 and remainder.strip():
        return remainder.strip()
    return text


def _parse_loxone_ready_by_text(text: str, from_dt: datetime) -> datetime | None:
    # Prefer a numeric timestamp (SpecialState10 path may arrive as str).
    try:
        as_num = float(text.replace(",", "."))
    except ValueError:
        as_num = None
    unix = None if as_num is None else _unix_from_epoch_seconds(as_num)
    if unix is not None:
        return _deadline_from_unix(unix, from_dt)

    # Backup: AlarmClock Tna relative/absolute text (Heute/Morgen/Wochentag).
    relative = parse_loxone_relative_ready_by(text, from_dt)
    if relative is not None:
        return relative

    parse_text = _strip_short_weekday_prefix(text)
    for fmt in (
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
    ):
        try:
            parsed = datetime.strptime(parse_text, fmt).replace(second=0, microsecond=0)
            return _align_like(from_dt, parsed)
        except ValueError:
            continue
    return None


def _parse_loxone_ready_by_number(v: float, from_dt: datetime) -> datetime | None:
    unix = _unix_from_epoch_seconds(v)
    if unix is not None:
        return _deadline_from_unix(unix, from_dt)
    if 0 <= v < 24:
        hour = int(v)
        minute = int(round((v - hour) * 60)) % 60
    elif 0 <= v < 2400 and abs(v - int(v)) < 1e-6:
        hour = int(v) // 100
        minute = int(v) % 100
    else:
        return None
    hour %= 24
    minute %= 60
    clock = time(hour, minute)
    candidate = _align_like(from_dt, datetime.combine(from_dt.date(), clock))
    if candidate <= from_dt:
        tomorrow = from_dt.date() + timedelta(days=1)
        candidate = _align_like(from_dt, datetime.combine(tomorrow, clock))
    return candidate


def parse_loxone_ready_by_time(value: str | float | None, from_dt: datetime) -> datetime | None:
    """Wandelt Loxone FertigUm (Unix, Loxone-Zeit, Tna-Text-Backup, Legacy-Zahl) in eine Deadline um."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        return _parse_loxone_ready_by_text(text, from_dt)
    return _parse_loxone_ready_by_number(float(value), from_dt)


def charging_deadline_after(available_from: datetime, consumer: dict) -> datetime | None:
    """Next ready-by time of the house profile after ``available_from``.

    ``ready_by_hour`` belongs to the day of the departure: on a Sunday evening the weekday time
    of Monday counts. A departure day without a ready-by time uses the one of the day of
    ``available_from``; ``None`` if that day has none either (no plan on this day type).
    """
    own_hour = config_day_schedule(consumer, available_from).get("ready_by_hour")
    if own_hour is None:
        return None
    for offset in range(8):
        midnight = datetime.combine(available_from.date() + timedelta(days=offset), time())
        hour = config_day_schedule(consumer, midnight).get("ready_by_hour")
        ready_h = int(own_hour if hour is None else hour) % 24
        deadline = _align_like(available_from, midnight.replace(hour=ready_h))
        if deadline > available_from:
            return deadline
    return None


def _loxone_ready_raw(consumer: dict) -> str | float | None:
    """Fertig-Uhrzeit roh: Unix (SpecialState10) oder Tna-/Merker-Text.

    A Cockpit exception that wins this tick (rule D4, ``runtime_store.cockpit_inputs``) comes
    first, as a Unix time, so every path that parses the raw value sees it; also without a
    binding.
    """
    from runtime_store.cockpit_inputs import KIND_READY_BY, ev_override

    override = ev_override(consumer, KIND_READY_BY)
    if override is not None:
        return float(override.timestamp())
    io_name = marker_get_evcs_ready_by_time(consumer)
    if not io_name:
        return None
    return ehal_live.fetch_ready_by_time(io_name)



def _facade_loxone_ready_raw(consumer: dict) -> str | float | None:
    """Lookup via charging_context so tests can patch cc._loxone_ready_raw."""
    from optimizer import charging_context as cc

    return cc._loxone_ready_raw(consumer)


def _loxone_ready_deadline(
    consumer: dict,
    parse_reference: datetime,
    *,
    ready_raw: str | float | None = None,
) -> datetime | None:
    """Fertig-Uhrzeit aus Loxone, falls konfiguriert und parsebar."""
    if ready_raw is None:
        ready_raw = _facade_loxone_ready_raw(consumer)
    return parse_loxone_ready_by_time(ready_raw, parse_reference)


def resolve_charging_deadline(
    consumer: dict,
    parse_reference: datetime,
    available_from: datetime,
    *,
    ready_raw: str | float | None = None,
) -> tuple[datetime | None, bool]:
    """
    Deadline für einen Ladezyklus: Loxone FertigUm vor Config ready_by_hour.

    parse_reference: Bezugszeitpunkt zum Parsen von FertigUm (z. B. Horizont- oder Fensterstart).

    Returns:
        (deadline, from_loxone) — from_loxone=True wenn FertigUm verwendet wurde.
    """
    loxone_deadline = _loxone_ready_deadline(
        consumer, parse_reference, ready_raw=ready_raw
    )
    if loxone_deadline is not None and loxone_deadline > available_from:
        return loxone_deadline, True
    return charging_deadline_after(available_from, consumer), False


def _window_start_for_day(
    consumer: dict, day, *, reference: datetime | None = None
) -> datetime | None:
    day_sched = config_day_schedule(consumer, datetime.combine(day, time(12, 0)))
    from_h = day_sched.get("car_available_from_hour")
    if from_h is None:
        return None
    window = datetime.combine(day, time(hour=int(from_h) % 24))
    if reference is not None:
        return _align_like(reference, window)
    return window


def next_scheduled_availability(horizon_start: datetime, consumer: dict) -> datetime | None:
    """Nächster car_available_from_hour strikt nach horizon_start."""
    for offset in range(8):
        day = horizon_start.date() + timedelta(days=offset)
        candidate = _window_start_for_day(consumer, day, reference=horizon_start)
        if candidate is not None and candidate > horizon_start:
            return candidate
    return None


def hour_in_charging_window(hour: int, available_from_h: int, ready_by_h: int) -> bool:
    """Prüft Ladezeitfenster: ab car_available_from_hour bis ready_by_hour (exklusiv, Mitternacht-Sprung)."""
    available_from_h %= 24
    ready_by_h %= 24
    if available_from_h == ready_by_h:
        return True
    if available_from_h < ready_by_h:
        return available_from_h <= hour < ready_by_h
    return hour >= available_from_h or hour < ready_by_h


def _slot_in_day_window(slot_dt: datetime, consumer: dict, deadline: datetime | None) -> bool:
    """Window of the slot's own day: the evening opens with the arrival day, the morning closes
    with the departure day.

    A departure day with an arrival but no ready-by time closes at ``deadline``, which then comes
    from the previous day type (:func:`charging_deadline_after`).
    """
    day_sched = config_day_schedule(consumer, slot_dt)
    from_h = day_sched.get("car_available_from_hour")
    until_h = day_sched.get("ready_by_hour")
    if from_h is None and until_h is None:
        return True
    if until_h is None and deadline is not None and slot_dt.date() == deadline.date():
        return True  # the caller already closed the slots from the deadline on
    from_h = int(from_h) if from_h is not None else 0
    until_h = int(until_h) if until_h is not None else 24
    return hour_in_charging_window(slot_dt.hour, from_h, until_h)


def _is_slot_charging_eligible(
    t: int,
    matrix: list,
    consumer: dict,
    ctx: dict,
    *,
    deadline: datetime | None,
    available_from: datetime | None,
    use_time_window: bool,
) -> bool:
    slot_dt = matrix_slot_start(matrix, t)
    if available_from is not None and slot_dt < available_from:
        return False
    if deadline is not None and slot_dt >= deadline:
        return False
    # Unplugged anticipated plan may reserve future slots, but never the live
    # current slot — the car is not here to take charge now.
    if (
        t == 0
        and ctx.get("anticipated")
        and ctx.get("plugged_in") is not True
    ):
        return False
    if not use_time_window:
        return True
    return _slot_in_day_window(slot_dt, consumer, deadline)


def _immediate_minimum_slots(
    matrix: list, consumer: dict, ctx: dict, deadline: datetime | None
) -> set[int]:
    """Slots of the immediate minimum charge: open regardless of the house profile's window.

    The car is plugged in, so its usual arrival time does not matter. Without these slots the
    immediate energy would not count towards the charge target and be planned twice.
    """
    urgent_min_kwh = float(ctx.get("urgent_min_kwh") or 0.0)
    if urgent_min_kwh <= 1e-9:
        return set()
    from optimizer.charging_urgent import asap_indices_for_urgent_min
    from optimizer.consumer_power import power_limits_kw

    return set(
        asap_indices_for_urgent_min(
            matrix,
            horizon=len(matrix),
            urgent_min_kwh=urgent_min_kwh,
            max_kw=power_limits_kw(consumer)[1],
            deadline=deadline,
        )
    )


def consumer_charging_eligible_indices(
    matrix: list,
    consumer: dict,
    schedule_indices: list[int],
    charging_context: dict | None = None,
) -> list[int]:
    """Stunden im Horizont, in denen der Verbraucher laden darf (vor Deadline / im Zeitfenster)."""
    if not schedule_indices:
        return []
    if charging_context is not None and not charging_context.get("active", True):
        return []
    if charging_context is None and not charging_schedule_enabled(consumer):
        return list(schedule_indices)
    ctx = charging_context or {}
    deadline = ctx.get("deadline")
    if deadline is None and charging_schedule_enabled(consumer):
        deadline = charging_deadline_after(matrix_slot_start(matrix, 0), consumer)
    use_time_window = bool(ctx.get("use_time_window"))
    available_from = ctx.get("available_from")
    immediate = (
        _immediate_minimum_slots(matrix, consumer, ctx, deadline)
        if use_time_window
        else set()
    )
    return [
        t
        for t in schedule_indices
        if _is_slot_charging_eligible(
            t,
            matrix,
            consumer,
            ctx,
            deadline=deadline,
            available_from=available_from,
            use_time_window=use_time_window and t not in immediate,
        )
    ]


def apply_charging_window_constraints(
    prob,
    consumer_on: dict[str, list],
    matrix: list,
    consumer: dict,
    schedule_indices: list[int],
    charging_context: dict | None = None,
    consumer_power_vars: dict[str, list] | None = None,
    consumer_pv_follow_vars: dict[str, list] | None = None,
) -> list[int]:
    """Setzt MILP-Nebenbedingungen für Ladezeitfenster; liefert die zulässigen Stunden."""
    cid = consumer["id"]
    eligible = consumer_charging_eligible_indices(
        matrix, consumer, schedule_indices, charging_context
    )
    blocked = set(schedule_indices) - set(eligible)
    for t in blocked:
        prob += consumer_on[cid][t] == 0
        if consumer_power_vars and cid in consumer_power_vars:
            prob += consumer_power_vars[cid][t] == 0
        if consumer_pv_follow_vars and cid in consumer_pv_follow_vars:
            prob += consumer_pv_follow_vars[cid][t] == 0
    return eligible


BOOK_INDICES_KEY = "book_indices"


def contexts_within_book(
    charging_contexts: dict[str, dict],
    book_indices: list[int] | None,
) -> dict[str, dict]:
    """Bind deadline consumers to an explicit book slice (SE sunrise [SA₁, SA₂)).

    Without it a deadline (EV ready_by) opens every horizon slot before the
    deadline, including the SA₀→SA₁ part of the SE MILP that is never booked.
    ``book_indices=None`` (Live: no explicit flex slice) leaves contexts as-is.
    """
    if book_indices is None:
        return charging_contexts
    allowed = list(book_indices)
    return {
        cid: {**ctx, BOOK_INDICES_KEY: allowed}
        for cid, ctx in charging_contexts.items()
    }


def schedule_indices_for_consumer(
    matrix: list,
    horizon: int,
    default_indices: list[int],
    consumer: dict,
    charging_context: dict | None,
) -> list[int]:
    """Tages- oder Deadline-Horizont: bei Fertigstellungszeit alle Slots bis Deadline.

    With ``BOOK_INDICES_KEY`` in the context only book slots are candidates.
    """
    ctx = charging_context or {}
    deadline = ctx.get("deadline")
    if ctx.get("active", True) and isinstance(deadline, datetime):
        book = ctx.get(BOOK_INDICES_KEY)
        candidates = list(range(horizon)) if book is None else list(book)
        return consumer_charging_eligible_indices(matrix, consumer, candidates, ctx)
    return default_indices
