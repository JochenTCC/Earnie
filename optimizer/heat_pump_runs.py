"""Heat pump starts and run lengths per day, and the run state the Live plan needs."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Any

# Mean kW of a closed slot
HP_RUN_THRESHOLD_KW = 0.5

HOLD_MAX_MINUTES = 120.0


@dataclass(frozen=True)
class DaySummary:
    """Starts and run lengths of one heat pump on one day."""

    day: str
    starts: int
    run_minutes: tuple[float, ...]

    @property
    def median_run_minutes(self) -> float | None:
        return float(median(self.run_minutes)) if self.run_minutes else None

    def as_dict(self) -> dict[str, Any]:
        median_run = self.median_run_minutes
        return {
            "day": self.day,
            "starts": self.starts,
            "runs": len(self.run_minutes),
            "median_run_min": None if median_run is None else round(median_run, 1),
        }


@dataclass(frozen=True)
class PlanRunInputs:
    """What the Live plan of one heat pump takes from the run state."""

    starts_today: int
    running_now: bool
    held_target_c: float | None
    held_minutes: float


def is_running(power_kw: float | None) -> bool:
    return power_kw is not None and float(power_kw) > HP_RUN_THRESHOLD_KW


def new_entry(day: str) -> dict[str, Any]:
    return {
        "day": day,
        "starts": 0,
        "run_slots": [],
        "current_run_slots": 0,
        "last_closed_on": False,
        "running_now": False,
        "run_started_at": None,
        "sent_target_c": 0.0,
    }


def book_closed_slot(
    entry: dict[str, Any] | None,
    day: str,
    power_kw: float,
    slot_minutes: float,
    *,
    slot_end: datetime | None = None,
) -> tuple[dict[str, Any], DaySummary | None]:
    """Book one closed slot; returns the updated entry and the summary of a day it closed."""
    if slot_minutes <= 0:
        raise ValueError(f"Slotdauer muss positiv sein ({slot_minutes:g} min).")
    closed: DaySummary | None = None
    current = dict(entry) if entry else new_entry(day)
    if current["day"] != day:
        if str(day) < str(current["day"]):
            raise ValueError(
                f"Wärmepumpen-Läufe: Slot vom {day} nach einem Slot vom {current['day']}."
            )
        closed = day_summary(current, slot_minutes, include_current=False)
        current = {
            **new_entry(day),
            "current_run_slots": current["current_run_slots"],
            "last_closed_on": current["last_closed_on"],
            "running_now": current["running_now"],
            "run_started_at": current["run_started_at"],
            "sent_target_c": current["sent_target_c"],
        }
    if slot_end is not None:
        current["last_closed_end"] = slot_end.isoformat(timespec="seconds")
    on = is_running(power_kw)
    if on and not current["last_closed_on"]:
        current["starts"] = int(current["starts"]) + 1
        current["current_run_slots"] = 1
    elif on:
        current["current_run_slots"] = int(current["current_run_slots"]) + 1
    elif current["last_closed_on"]:
        current["run_slots"] = [*current["run_slots"], int(current["current_run_slots"])]
        current["current_run_slots"] = 0
    current["last_closed_on"] = on
    return current, closed


def day_summary(
    entry: dict[str, Any], slot_minutes: float, *, include_current: bool = True
) -> DaySummary:
    """Starts and run lengths of the entry's day; ``include_current`` adds the open run."""
    slots = [int(n) for n in entry.get("run_slots") or []]
    if include_current and int(entry.get("current_run_slots") or 0) > 0:
        slots.append(int(entry["current_run_slots"]))
    return DaySummary(
        day=str(entry["day"]),
        starts=int(entry.get("starts") or 0),
        run_minutes=tuple(n * float(slot_minutes) for n in slots),
    )


def mark_cycle_start(
    entry: dict[str, Any] | None, day: str, power_kw: float | None, now: datetime
) -> dict[str, Any]:
    """Updated run entry (``running_now``, ``run_started_at``) at the cycle start."""
    current = dict(entry) if entry else new_entry(day)
    running = is_running(power_kw)
    if running and not current.get("running_now"):
        current["run_started_at"] = now.isoformat(timespec="seconds")
    if not running:
        current["run_started_at"] = None
    current["running_now"] = running
    return current


def record_sent_target(entry: dict[str, Any] | None, day: str, target_c: float) -> dict[str, Any]:
    current = dict(entry) if entry else new_entry(day)
    current["sent_target_c"] = round(float(target_c), 1)
    return current


def plan_run_inputs(entry: dict[str, Any] | None, today: str, now: datetime) -> PlanRunInputs:
    """Starts so far today, whether a run is going, and the target that run is held to."""
    if not entry:
        return PlanRunInputs(0, False, None, 0.0)
    running = bool(entry.get("running_now"))
    starts = int(entry.get("starts") or 0) if str(entry.get("day")) == today else 0
    if running and not entry.get("last_closed_on"):
        closed_end = entry.get("last_closed_end")
        pending_day = (
            datetime.fromisoformat(str(closed_end)).date().isoformat() if closed_end else today
        )
        if pending_day == today:
            starts += 1
    held: float | None = None
    minutes = 0.0
    sent = float(entry.get("sent_target_c") or 0.0)
    if running and sent > 0.0:
        started = entry.get("run_started_at")
        if started:
            minutes = max(0.0, (now - datetime.fromisoformat(str(started))).total_seconds() / 60.0)
        held = sent
    return PlanRunInputs(starts, running, held, minutes)
