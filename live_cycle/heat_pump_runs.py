"""Heat pump run state in the Live cycle (HeatControl § 8.7): the three bookings of a cycle.

``runtime_store.heat_pump_run_store`` keeps the state. A failed booking is logged as a warning
and never stops the cycle: the plan then sees the state of the cycle before (one start more or
less in the pulse limit, a run not held), which the warning names.
"""
from __future__ import annotations

import logging
from datetime import datetime

import config
from optimizer.thermal_flex_base import is_heating_rod_consumer, is_thermal_flex_consumer
from runtime_store import heat_pump_run_store
from settings.flexible_consumers import flex_kw_lookup

logger = logging.getLogger("main")

SLOT_MINUTES = 15.0


def _counts_starts(consumer: dict) -> bool:
    """Heat pumps and heating rods: both have a limit of starts per day."""
    return is_thermal_flex_consumer(consumer) or is_heating_rod_consumer(consumer)


def _heat_pump_ids(consumers: list) -> list[str]:
    return [str(c["id"]) for c in consumers if _counts_starts(c)]


def book_closed_interval(closed: dict | None) -> None:
    """Count starts and run lengths from the closed quarter hour (``flex_kw``)."""
    if not closed:
        return
    try:
        heat_pump_run_store.book_closed_interval(
            closed,
            _heat_pump_ids(config.get_flexible_consumers()),
            slot_minutes=SLOT_MINUTES,
        )
    except (OSError, ValueError, KeyError) as exc:
        logger.warning(
            "Wärmepumpen-Läufe: Slot %s nicht gezählt (Starts je Tag unvollständig): %s",
            closed.get("interval_start"),
            exc,
        )


def mark_cycle_start(live_consumers: list, flex_kw: dict | None, now: datetime) -> None:
    """Live power of each heat pump at the cycle start; before the recorder's start state."""
    # A heat pump without a reading is "not running" (None), loud in the run store: a stale
    # "running" would keep holding a run nobody measures.
    measured = {
        str(c["id"]): (
            flex_kw_lookup(flex_kw, c)
            if (flex_kw or {}).get(str(c["id"])) is not None
            else None
        )
        for c in live_consumers
        if _counts_starts(c)
    }
    try:
        heat_pump_run_store.mark_cycle_start(measured, now)
    except (OSError, ValueError) as exc:
        logger.warning(
            "Wärmepumpen-Läufe: Leistung beim Zyklusstart nicht gespeichert (der Plan sieht "
            "den Stand des letzten Zyklus): %s",
            exc,
        )


def record_sent_targets(targets_c: dict[str, float] | None, now: datetime) -> None:
    """Store target per heat pump sent this cycle (0 = none); the next cycle may hold it."""
    if targets_c is None:
        return
    try:
        heat_pump_run_store.record_sent_targets(dict(targets_c), now)
    except (OSError, ValueError) as exc:
        logger.warning(
            "Wärmepumpen-Läufe: gesendetes Ladeziel nicht gespeichert (der nächste Zyklus "
            "hält den Lauf nicht): %s",
            exc,
        )
