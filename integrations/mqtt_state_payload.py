"""Documents of the MQTT topics ``plan`` and ``state/…`` (internal doc ``mqtt-backend``)."""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta
from typing import Any

import config
from ehal.flex_fields import flex_ehal_slug
from ehal.qualified_ids import consumer_namespace
from optimizer.battery import (
    MODE_AUTOMATIK,
    MODE_ENTLADESPERRE,
    MODE_ZWANGS_ENTLADEN,
    MODE_ZWANGS_LADEN,
)
from optimizer.charge_immediate import shown_immediate_charge_kw
from optimizer.sim_chart_rows import (
    COL_BATTERIE_AKTION,
    COL_NETZBEZUG,
    COL_PV_PROGNOSE,
    COL_SOC,
    COL_VERBRAUCH_PROGNOSE,
    flexible_consumer_power_kw,
)
from optimizer.targets import consumer_column_name
from runtime_store import savings_ledger as sl
from runtime_store import savings_ledger_store as store
from runtime_store.live_optimization_debug import NO_PLAN_AUTOMATIK

logger = logging.getLogger(__name__)

SLOT_MINUTES = 15
# [kW]
ROUNDING_KW = 0.05
BASELINE = "same_plant_without_earnie"
_BATTERY_MODES = {
    MODE_AUTOMATIK: "automatic",
    MODE_ZWANGS_LADEN: "charge",
    MODE_ENTLADESPERRE: "hold",
    MODE_ZWANGS_ENTLADEN: "discharge",
}
_TARGET_SIGN = {MODE_ZWANGS_LADEN: -1.0, MODE_ZWANGS_ENTLADEN: 1.0}


def iso(moment: datetime) -> str:
    """ISO 8601 in seconds; ``ValueError`` without a time zone."""
    if moment.tzinfo is None:
        raise ValueError(f"time without time zone: {moment}")
    return moment.isoformat(timespec="seconds")


def _watts(kw: Any) -> int:
    return round(float(kw) * 1000.0)


def _percent(value: Any) -> float:
    percent = round(float(value), 1)
    if not math.isfinite(percent):
        raise ValueError(f"plan has no valid charge level: {value}")
    return percent


def consumer_key(consumer: dict) -> str:
    """First two parts of the EHAL IDs of a consumer, e.g. ``ev.car``."""
    consumer_id = str(consumer["id"])
    namespace = consumer_namespace(consumer_id, str(consumer.get("type") or ""))
    return f"{namespace}.{flex_ehal_slug(consumer_id)}"


def _house_batteries() -> list[dict]:
    from optimizer.sim_horizon_chart_soc import house_balance_batteries

    return house_balance_batteries(config.get_battery_params_list())


def _first_start(rows: list[dict]) -> datetime:
    starts = [datetime.fromisoformat(str(row["slot_datetime"])) for row in rows]
    for index, start in enumerate(starts):
        if start - starts[0] != timedelta(minutes=SLOT_MINUTES * index):
            raise ValueError(f"plan has a gap before {start}")
    return starts[0]


def _base_load_kw(row: dict, planned_columns: set[str]) -> float:
    planned_kw = sum(float(row.get(column, 0.0)) for column in planned_columns)
    base_kw = float(row[COL_VERBRAUCH_PROGNOSE]) + flexible_consumer_power_kw(row) - planned_kw
    if base_kw < -ROUNDING_KW:
        raise ValueError(f"plan has a negative base load at {row['slot_datetime']}: {base_kw:.2f} kW")
    return max(0.0, base_kw)


def build_plan(rows: list[dict], consumers: list[dict], *, with_battery: bool) -> dict[str, Any]:
    """Series of the plan rows, without ``schema``, ``status`` and times of the run."""

    def watts(column: str, sign: float = 1.0) -> list[int]:
        return [_watts(sign * float(row[column])) for row in rows]

    columns = {consumer_key(consumer): consumer_column_name(consumer) for consumer in consumers}
    planned = {key: column for key, column in columns.items() if any(column in row for row in rows)}
    plan: dict[str, Any] = {
        "start": iso(_first_start(rows)),
        "slot_minutes": SLOT_MINUTES,
        "slot_count": len(rows),
        "grid_w": watts(COL_NETZBEZUG),
        "pv_w": watts(COL_PV_PROGNOSE),
        "base_load_w": [_watts(_base_load_kw(row, set(planned.values()))) for row in rows],
        "consumers_w": {
            key: [_watts(row.get(column, 0.0)) for row in rows] for key, column in planned.items()
        },
    }
    if with_battery:
        plan["battery_w"] = watts(COL_BATTERIE_AKTION, sign=-1.0)
        plan["battery_soc_percent"] = [_percent(row[COL_SOC]) for row in rows]
    return plan


def _battery_decision(run: dict[str, Any]) -> dict[str, Any]:
    mode = int(run["mode"])
    sign = _TARGET_SIGN.get(mode)
    return {
        "mode": _BATTERY_MODES[mode],
        "target_power_w": None if sign is None else _watts(sign * abs(float(run["target_power_kw"]))),
        "planned_power_w": _watts(-float(run["battery_plan_kw"])),
    }


def _immediate_charge_kw(run: dict[str, Any], consumers: list[dict]) -> dict[str, float]:
    powers = {
        str(consumer["id"]): shown_immediate_charge_kw(
            consumer, 0, run["charging_contexts"], flex_live_kw=run["flex_live_kw"]
        )
        for consumer in consumers
    }
    return {consumer_id: round(kw, 2) for consumer_id, kw in powers.items() if kw > 0.0}


def build_decision(
    run: dict[str, Any], consumers: list[dict], *, with_battery: bool
) -> dict[str, Any]:
    """Decisions of one run payload, without ``schema``, ``status`` and times of the run."""
    by_id = {str(consumer["id"]): consumer for consumer in consumers}
    pv_follow = run["consumer_pv_follow"]
    immediate = _immediate_charge_kw(run, consumers)
    powers = {**run["consumer_powers_kw"], **immediate}
    return {
        "sent": run["ehal_writes"] is not None,
        "battery": _battery_decision(run) if with_battery else None,
        "consumers": [
            {
                "id": consumer_key(by_id[consumer_id]),
                "power_w": _watts(power_kw),
                "pv_follow": bool(pv_follow.get(consumer_id, 0)),
                "immediate_charge": consumer_id in immediate,
            }
            for consumer_id, power_kw in powers.items()
        ],
    }


def documents_of_run(
    run: dict[str, Any], snapshot: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any] | str]:
    """``(decision, plan)`` of a finished run; instead of a missing plan the reason."""
    consumers = config.get_flexible_consumers()
    with_battery = bool(_house_batteries())
    decision = build_decision(run, consumers, with_battery=with_battery)
    no_plan = snapshot.get("no_plan")
    if no_plan:
        return decision, "no_solution" if no_plan == NO_PLAN_AUTOMATIK else "not_available"
    try:
        return decision, build_plan(snapshot["simulation_rows"], consumers, with_battery=with_battery)
    except ValueError as exc:
        logger.warning("MQTT: Plan nicht veröffentlicht: %s", exc)
        return decision, "not_available"


def _total(state: sl.LedgerState, rows: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None]:
    summary = sl.lifetime_summary(rows, state.chain_start)
    if summary["days"] == 0:
        return "no_closed_day", None
    if not summary["slots_present"]:
        return "no_data", None
    ends = [
        datetime.fromisoformat(str(row["day_end"]))
        for row in rows
        if row.get("chain_start") == summary["chain_start"] and row.get("savings_v") == sl.SAVINGS_V
    ]
    return "ok", {
        "saving_eur": round(summary["saving_adjusted_eur"], 2),
        "from": iso(state.chain_start),
        "until": iso(max(ends)),
        "days": summary["days"],
        "incomplete_days": summary["incomplete_days"],
    }


def _today(state: sl.LedgerState, now: datetime) -> dict[str, Any] | None:
    if not state.slots or not state.day_start <= now < state.day_end:
        return None
    batteries = _house_batteries()
    battery = sl.shadow_battery_params(batteries) if batteries else None
    saving, soc_correction = sl.open_day_figures(state, battery)
    return {
        "saving_eur": round(saving, 2),
        "soc_correction_eur": round(soc_correction, 2),
        "from": iso(state.day_start),
        "until": iso(state.day_end),
    }


def _savings_figures(now: datetime) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
    loaded = store.peek_state()
    if loaded.restart_reason == sl.CHAIN_STATE_UNREADABLE:
        return "unreadable", None, None
    if loaded.state is None:
        return "not_started", None, None
    status, total = _total(loaded.state, store.read_rows())
    return status, total, _today(loaded.state, now)


def build_savings(now: datetime) -> dict[str, Any]:
    """Savings document from the ledger files; without figures ``status`` names the reason."""
    try:
        status, total, today = _savings_figures(now)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning("savings ledger: not readable for the MQTT topic (%s).", exc)
        status, total, today = "unreadable", None, None
    return {
        "schema": "earnie/savings/1",
        "status": status,
        "currency": "EUR",
        "baseline": BASELINE,
        "total": total,
        "today": today,
    }
