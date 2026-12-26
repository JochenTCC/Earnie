"""Daemon side of the Cockpit inputs E1–E3 (Cockpit P3, rule D4).

Once per cycle: read the bound smarthome values of every EV input, run
``optimizer.cockpit_inputs_resolve.observe``, save the file (merged onto a fresh read), and
install the winning Cockpit values as the overlay the resolvers consult. Design:
internal doc ``cockpit-inputs`` § 5, § 7, § 10.

A file that cannot be read is logged as an error and the cycle plans without any Cockpit
value (decided 2026-12-12, Q6); the file stays untouched so the Cockpit can show the error.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable

from optimizer import cockpit_inputs_resolve as rule
from optimizer.cockpit_inputs_resolve import Reading
from runtime_store import cockpit_inputs as store

logger = logging.getLogger("main")


def _read_ready_by(consumer: dict, now: datetime) -> Reading:
    from integrations import ehal_live
    from settings.ehal_marker_resolve import marker_get_evcs_ready_by_time

    io_name = marker_get_evcs_ready_by_time(consumer)
    if not io_name:
        return Reading(False)
    value = rule.normalize_ready_by(ehal_live.fetch_ready_by_time(io_name), now)
    if value is None and ehal_live.ready_by_time_is_off(io_name):
        return Reading(True, no_alarm=True)
    return Reading(True, value)


def _read_percent(marker: Callable[[dict], str]) -> Callable[[dict, datetime], Reading]:
    def _read(consumer: dict, now: datetime) -> Reading:
        from integrations import ehal_live

        del now
        io_name = marker(consumer)
        if not io_name:
            return Reading(False)
        return Reading(True, rule.normalize_percent(ehal_live.read_generic_value(io_name)))

    return _read


def _readers() -> dict[str, Callable[[dict, datetime], Reading]]:
    from settings.ehal_marker_resolve import (
        marker_get_evcs_limit_soc,
        marker_get_evcs_soc_min_immediate,
    )

    return {
        store.KIND_READY_BY: _read_ready_by,
        store.KIND_LIMIT_SOC: _read_percent(marker_get_evcs_limit_soc),
        store.KIND_SOC_MIN_IMMEDIATE: _read_percent(marker_get_evcs_soc_min_immediate),
    }


def ev_consumers(consumers: list[dict]) -> list[dict]:
    return [c for c in consumers if str(c.get("type") or "") == "ev" and c.get("id")]


def _in_range(qid: str, kind: str, reading: Reading) -> Reading:
    """E2 / E3 outside 0–100: E3 ≤ 0 is „off“ (0), anything else is a failed read (logged).

    The inputs file accepts 0–100 only; an unchecked value would make the save fail and the
    tick drop every Cockpit value.
    """
    value = reading.value
    if value is None or kind == store.KIND_READY_BY:
        return reading
    if kind == store.KIND_SOC_MIN_IMMEDIATE and value <= 0:
        return Reading(reading.bound, 0)
    if 0 <= value <= 100:
        return reading
    logger.warning(
        "Cockpit-Eingaben: %s = %r liegt außerhalb 0–100, gilt als nicht lesbar.", qid, value
    )
    return Reading(reading.bound, None)


def read_smarthome(consumers: list[dict], now: datetime) -> dict[str, Reading]:
    """This tick's readings of every EV input; a backend error is a failed read (logged)."""
    readings: dict[str, Reading] = {}
    for consumer in ev_consumers(consumers):
        for kind, read in _readers().items():
            qid = store.ev_qid(str(consumer["id"]), kind)
            try:
                readings[qid] = _in_range(qid, kind, read(consumer, now))
            except Exception as exc:  # noqa: BLE001 - one failed read must not stop the cycle
                logger.warning("Cockpit-Eingaben: %s nicht lesbar (%s).", qid, exc)
                readings[qid] = Reading(True, None)
    return readings


def run_daemon_tick(consumers: list[dict], now: datetime) -> dict[str, Any]:
    """Observe, save and install the overlay; returns the winning Cockpit values (for the log)."""
    # In the planning time zone, not a fixed offset: a text ready-by time read before and
    # after a DST switch must parse to the same instant (naive ``now`` is host-local time).
    import config
    from zoneinfo import ZoneInfo

    now = now.astimezone(ZoneInfo(config.get_planning_timezone()))
    try:
        base = store.load_state()
    except (ValueError, OSError) as exc:
        logger.error(
            "Cockpit-Eingaben nicht lesbar, Earnie plant ohne Cockpit-Werte: %s", exc
        )
        store.set_live_overlay({}, absence_until=None)
        return {}
    readings = read_smarthome(consumers, now)
    result, events = rule.observe(base, readings, now)
    for consumer in ev_consumers(consumers):
        ev_id = str(consumer["id"])
        ready = readings[store.ev_qid(ev_id, store.KIND_READY_BY)]
        planned_from_profile = not ready.bound or ready.no_alarm
        default = rule.default_ready_by(consumer, now) if planned_from_profile else None
        result, moved = rule.follow_ready_by(result, ev_id, now, default=default)
        events += moved
    for line in events:
        logger.info("Cockpit-Eingaben: %s", line)
    try:
        fresh = store.load_state()
        merged = store.merge_daemon_result(fresh, base, result)
        store.save_state(merged)
    except (ValueError, OSError) as exc:
        logger.error(
            "Cockpit-Eingaben nicht gespeichert, Earnie plant ohne Cockpit-Werte: %s", exc
        )
        store.set_live_overlay({}, absence_until=None)
        return {}
    winning = rule.overrides(merged, now)
    store.set_live_overlay(winning, absence_until=store.absence_until(merged, now))
    if winning:
        logger.info(
            "Cockpit-Eingaben aktiv: %s",
            ", ".join(f"{qid}={value}" for qid, value in sorted(winning.items())),
        )
    return winning
