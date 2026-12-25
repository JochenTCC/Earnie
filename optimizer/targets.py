"""Zielenergie-Auflösung und UI-Detail-Builder für flexible Verbraucher."""
from __future__ import annotations

import logging
from datetime import date, datetime, time

import config
from settings.flexible_consumers import flex_kw_lookup
from .charging_context import (
    apply_horizon_charging_limits,
    charging_schedule_enabled,
    resolve_charging_contexts,
)
from runtime_store.planning_clock import planning_now


def consumer_column_name(consumer: dict) -> str:
    return f"{consumer['name']} (kW)"


def consumer_pv_follow_column_name(consumer: dict) -> str:
    return f"{consumer['name']} pv_follow"


def consumer_immediate_charge_column_name(consumer: dict) -> str:
    if _consumer_is_ev(consumer):
        return f"{consumer['name']} sofort_laden"
    return f"{consumer['name']} Aktiv"


def consumer_immediate_charge_hover_label(consumer: dict) -> str:
    return "sofort_laden" if _consumer_is_ev(consumer) else "Aktiv"


def _consumer_is_ev(consumer: dict) -> bool:
    if consumer.get("type") == "ev":
        return True
    return charging_schedule_enabled(consumer)


def min_delivery_kwh(consumer: dict, *, dt_h: float | None = None) -> float:
    """Mindest-Energie (kWh) für eine einzelne Einschaltperiode (min_on_quarterhours)."""
    from .slot_duration import DEFAULT_DT_H, validate_dt_h

    dt = validate_dt_h(DEFAULT_DT_H if dt_h is None else dt_h)
    min_slots = max(1, int(consumer["min_on_quarterhours"]))
    return consumer["nominal_power_kw"] * min_slots * dt


def feasible_target_kwh(
    consumer: dict,
    target: float,
    day_slots: int,
    *,
    dt_h: float | None = None,
) -> float:
    """Rundet das Ziel auf die kleinste mit min_on erreichbare Energiemenge."""
    from .slot_duration import DEFAULT_DT_H, validate_dt_h

    if target <= 0:
        return 0.0
    dt = validate_dt_h(DEFAULT_DT_H if dt_h is None else dt_h)
    power = consumer["nominal_power_kw"]
    min_slots = max(1, int(consumer["min_on_quarterhours"]))
    for slots in range(min_slots, day_slots + 1):
        energy = slots * power * dt
        if energy >= target - 1e-6:
            return energy
    return day_slots * power * dt


def max_delivery_cap_kwh(
    consumer: dict,
    target: float,
    day_hours: int,
    *,
    dt_h: float | None = None,
) -> float:
    """Obergrenze für Flex-Energie: Ziel plus höchstens eine Mindestperiode (min_on-Granularität)."""
    return feasible_target_kwh(consumer, target, day_hours, dt_h=dt_h)


def _override_daily_target_kwh(cid: str, targets_kwh: dict, row_date) -> float | None:
    """Override from ``consumer_daily_targets_kwh``: per day first, then flat; None if absent."""
    if row_date is not None and row_date in targets_kwh:
        day_targets = targets_kwh[row_date]
        if isinstance(day_targets, dict) and cid in day_targets:
            return float(day_targets[cid])
    if cid in targets_kwh:
        return float(targets_kwh[cid])
    return None


def _schedule_daily_target_kwh(consumer: dict, when: datetime) -> float | None:
    """Config target from an enabled charging schedule; None when it gives none."""
    if not (
        consumer.get("daily_target_source", "config") == "config"
        and consumer.get("charging_schedule", {}).get("enabled")
    ):
        return None
    from integrations import ehal_live

    capacity_kwh = ehal_live.resolve_consumer_battery_capacity_kwh(consumer)
    computed = config.Config.target_kwh_from_day_schedule(
        consumer, when, capacity_kwh=capacity_kwh
    )
    return None if computed is None else float(computed)


def resolve_daily_target_kwh(
    consumer: dict,
    consumer_daily_targets_kwh: dict | None,
    row_date=None,
    logged_targets_only: bool = False,
    ref_datetime: datetime | None = None,
    horizon_flex_kwh: float | None = None,
) -> float:
    """Tagesziel aus Overrides oder – je nach Modus – Logs bzw. daily_target_source."""
    cid = consumer["id"]
    if consumer_daily_targets_kwh is not None and logged_targets_only:
        override = _override_daily_target_kwh(cid, consumer_daily_targets_kwh, row_date)
        if override is not None:
            return override
    if logged_targets_only:
        from data import consumer_targets
        if row_date is None:
            return 0.0
        logged = consumer_targets.resolve_historical_consumer_daily_targets(row_date)
        return float(logged.get(cid, 0.0))
    if (
        consumer.get("daily_target_source", "config") == "historical"
        and horizon_flex_kwh is not None
    ):
        return float(horizon_flex_kwh)
    from data import consumer_targets
    day = row_date or planning_now().date()
    when = ref_datetime or datetime.combine(day, time(12, 0))
    scheduled = _schedule_daily_target_kwh(consumer, when)
    if scheduled is not None:
        return scheduled
    resolved = consumer_targets.resolve_consumer_daily_targets(target_date=day)
    return float(resolved.get(cid, consumer.get("daily_target_kwh", 0.0)))


def _live_heat_storage_horizon_need_kwh(
    source: dict,
    profile: dict,
    optimization_matrix: list,
) -> float | None:
    """Live + heat_storage: electricity the store can take over the horizon (HDD calendar sum is
    wrong here). Only gates whether the MILP plans the heat pump; the store level decides how
    much it runs (HeatControl P4)."""
    from optimizer.thermal_live_store import live_store_plan_for_matrix

    plan = live_store_plan_for_matrix(source, profile, optimization_matrix)
    if plan is None:
        return None
    return round(float(plan.charge_room_electric_kwh), 3)


def _live_house_horizon_need_kwh(
    source: dict,
    profile: dict,
    optimization_matrix: list,
) -> float:
    """Live without storage: WP electric of the house horizon plan over the matrix slots."""
    from optimizer.thermal_live_store import (
        hourly_electric_to_slot_energy_kwh,
        live_house_plan_for_matrix,
    )

    plan = live_house_plan_for_matrix(source, profile, optimization_matrix)
    if plan is None:
        raise ValueError(
            f"Live-Hausplan für '{source.get('id')}' fehlt (Wärmespeicher aktiv?)."
        )
    slot_energy = hourly_electric_to_slot_energy_kwh(
        optimization_matrix, plan.electric_by_hour
    )
    return round(sum(slot_energy), 3)


def resolve_thermal_annual_horizon_kwh(
    consumer: dict,
    optimization_matrix: list | None,
) -> float:
    """Horizon WP electric target for thermal_annual.

    Live + heat_storage: the store's room over the horizon (not full-calendar HDD).
    Live without storage: house horizon plan over the matrix slots (ThermalHorizon P4).
    Otherwise (SE / backtesting): sum of HDD day targets over calendar dates in the matrix.
    """
    if not optimization_matrix:
        return 0.0
    from optimizer.scenario_planning_scope import planning_runtime_settings

    profile = planning_runtime_settings().get("_house_profile")
    if not profile:
        return 0.0
    from house_config.planning_flex_bridge import _house_thermal_consumers
    from optimizer.absent_mode import (
        resolve_absent_status,
        thermal_source_with_live_absent,
    )
    from optimizer.live_cycle_scope import is_live_thermal_planning
    from optimizer.thermal_flex_context import thermal_daily_kwh_for_date

    thermal_by_id = {
        str(item["id"]): item for item in _house_thermal_consumers(profile)
    }
    source = thermal_by_id.get(str(consumer["id"]))
    if not source:
        return 0.0
    live_absent = False
    is_live = is_live_thermal_planning(optimization_matrix)
    if is_live:
        live_absent = bool(resolve_absent_status(profile)["effective"])
    source = thermal_source_with_live_absent(
        source, live_absent_active=live_absent
    )
    if is_live:
        live_need = _live_heat_storage_horizon_need_kwh(
            source, profile, optimization_matrix
        )
        if live_need is not None:
            return float(live_need)
        return _live_house_horizon_need_kwh(source, profile, optimization_matrix)
    total = 0.0
    dates = sorted(
        {
            row.get("date")
            for row in optimization_matrix
            if row.get("date") is not None
        }
    )
    for day in dates:
        if not isinstance(day, date):
            continue
        kwh = thermal_daily_kwh_for_date(source, profile, day)
        if kwh > 0.0:
            total += kwh
    return float(total)


def resolve_heating_rod_horizon_kwh(
    consumer: dict,
    optimization_matrix: list | None,
) -> float:
    """Upper bound [kWh] for a heating rod: the parent's heat demand over the matrix days.

    The rod has no delivery target; this only lets the MILP plan it (the store caps it, in the
    SE ``optimizer.rod_store``). Live: the store's free heat, 0 while a signal of the rod is
    missing. SE: the parent comes from the scenario's profile (``planning_scenario_scope``).
    """
    if not optimization_matrix:
        return 0.0
    from optimizer.live_cycle_scope import is_live_thermal_planning
    from optimizer.scenario_planning_scope import planning_runtime_settings

    # SE: the scenario's profile (heating-system variant, other house), not the Live one.
    profile = planning_runtime_settings().get("_house_profile")
    if not profile:
        return 0.0
    from house_config.planning_flex_bridge import _house_thermal_consumers
    from optimizer.thermal_flex_context import thermal_daily_heat_kwh_for_date

    parent = next(
        (
            item
            for item in _house_thermal_consumers(profile)
            if str(item["id"]) == str(consumer["parent_id"])
        ),
        None,
    )
    if parent is None:
        raise ValueError(
            f"Heizstab '{consumer['id']}': thermal_annual '{consumer['parent_id']}' fehlt "
            "im Hausprofil."
        )
    if is_live_thermal_planning(optimization_matrix):
        from optimizer.thermal_flex_context import live_rod_heat_cap_kwh, live_rod_ready

        if not live_rod_ready(consumer, parent):
            return 0.0
        return live_rod_heat_cap_kwh(parent, profile, optimization_matrix)
    dates = sorted(
        {row.get("date") for row in optimization_matrix if isinstance(row.get("date"), date)}
    )
    return float(
        sum(thermal_daily_heat_kwh_for_date(parent, profile, day) for day in dates)
    )


def is_measured_thermal_target(consumer: dict, optimization_matrix: list | None) -> bool:
    """True when the target is computed from a temperature that already holds today's heat.

    Pool: the measured water temperature. Heat pump and heating rod: the store temperature or
    the room / carried house temperature (``thermal_live_carry``). The delivered kWh must not be
    subtracted from such a target again (it would plan too little heat for the horizon).
    """
    from optimizer.live_cycle_scope import is_live_thermal_planning

    # Same condition as the Live store level (``thermal_rc_live``), so a measured target is
    # never squeezed into today's slots without its subtraction.
    if not is_live_thermal_planning(optimization_matrix):
        return False
    source = consumer.get("daily_target_source")
    if source == "thermal_annual":
        return _live_heat_need_from_temperature(str(consumer["id"]))
    return source in ("thermal", "heating_rod")


def _live_heat_need_from_temperature(consumer_id: str) -> bool:
    """A store or a living area; without both only hot water per day is planned, no temperature."""
    from house_config.planning_flex_bridge import _house_thermal_consumers
    from optimizer.scenario_planning_scope import planning_runtime_settings
    from optimizer.thermal_coupled import heat_storage_enabled

    profile = planning_runtime_settings().get("_house_profile")
    for item in _house_thermal_consumers(profile) if profile else []:
        if str(item["id"]) == consumer_id:
            thermal = item.get("thermal") or item
            return heat_storage_enabled(thermal.get("heat_storage")) or (
                float(thermal.get("living_area_m2", 0.0) or 0.0) > 0.0
            )
    return False


def resolve_horizon_target_kwh(
    consumer: dict,
    consumer_daily_targets_kwh: dict | None,
    row_date=None,
    logged_targets_only: bool = False,
    ref_datetime: datetime | None = None,
    horizon_flex_kwh: float | None = None,
    optimization_matrix: list | None = None,
) -> float:
    source = consumer.get("daily_target_source", "config")
    if source == "thermal" and not logged_targets_only:
        from optimizer.thermal_targets import (
            resolve_thermal_daily_target_kwh,
            thermal_rc_horizon_hours,
        )

        horizon = thermal_rc_horizon_hours(list(optimization_matrix or []))
        return float(resolve_thermal_daily_target_kwh(consumer, horizon=horizon))
    if source == "thermal_annual" and not logged_targets_only:
        return resolve_thermal_annual_horizon_kwh(consumer, optimization_matrix)
    if source == "heating_rod":
        # No logged or booked target exists for the rod (it only replaces heat).
        return resolve_heating_rod_horizon_kwh(consumer, optimization_matrix)
    return resolve_daily_target_kwh(
        consumer,
        consumer_daily_targets_kwh,
        row_date,
        logged_targets_only,
        ref_datetime=ref_datetime,
        horizon_flex_kwh=horizon_flex_kwh,
    )


def is_flat_target_override(consumer_daily_targets_kwh: dict | None) -> bool:
    """True, wenn das Dict flache Verbraucher-IDs enthält (nicht {date: {id: kwh}})."""
    if not consumer_daily_targets_kwh:
        return False
    return not any(isinstance(v, dict) for v in consumer_daily_targets_kwh.values())


def resolve_horizon_consumer_targets_kwh(
    optimization_matrix: list,
    consumer_daily_targets_kwh: dict | None = None,
    *,
    flexible_consumers: list | None = None,
) -> dict[str, float]:
    """
    Flex-Zielenergie je Verbraucher für den gesamten Planungshorizont (einmalig).
    Kein erneutes Zählen bei Kalendertagwechsel im rollierenden Horizont.
    """
    consumers_cfg = (
        flexible_consumers
        if flexible_consumers is not None
        else config.get_flexible_consumers(optimizer_only=True)
    )
    if not optimization_matrix:
        return {c["id"]: 0.0 for c in consumers_cfg}
    logged_targets_only = optimization_matrix[0].get("consumption_mode") in (
        "logged_day",
        "profile_spec",
    )
    ref_date = optimization_matrix[0].get("date")
    ref_dt = optimization_matrix[0].get("slot_datetime")
    if not isinstance(ref_dt, datetime):
        ref_dt = (
            datetime.combine(ref_date, time(12, 0))
            if ref_date is not None
            else planning_now()
        )
    if is_flat_target_override(consumer_daily_targets_kwh) and logged_targets_only:
        # The book has no rod entry: its bound is the parent's heat demand, not a target.
        return {
            c["id"]: round(
                resolve_heating_rod_horizon_kwh(c, optimization_matrix)
                if c.get("daily_target_source") == "heating_rod"
                else float(consumer_daily_targets_kwh.get(c["id"], 0.0)),
                3,
            )
            for c in consumers_cfg
        }
    horizon_flex_targets = None
    if not logged_targets_only:
        from data import consumer_targets
        horizon_flex_targets = consumer_targets.resolve_horizon_flex_targets_kwh(
            optimization_matrix
        )
    return {
        c["id"]: round(
            resolve_horizon_target_kwh(
                c,
                consumer_daily_targets_kwh,
                ref_date,
                logged_targets_only,
                ref_datetime=ref_dt,
                horizon_flex_kwh=(
                    horizon_flex_targets.get(c["id"])
                    if horizon_flex_targets is not None
                    else None
                ),
                optimization_matrix=optimization_matrix,
            ),
            3,
        )
        for c in consumers_cfg
    }


def resolve_matched_baseline_horizon_targets(
    optimization_matrix: list,
    consumer_daily_targets_kwh: dict | None = None,
    charging_contexts: dict[str, dict] | None = None,
    *,
    consumers: list | None = None,
    horizon_targets_kwh: dict[str, float] | None = None,
) -> dict[str, float]:
    """
    Horizont-Ziele für BL-Ziel-Simulation.

    ``consumers``: flex consumers of the window (default: the live scenario's).

    Verbraucher mit daily_target_source=config und daily_target_kwh=0, aber
    Profil-Energie im Horizont, erhalten die Profil-Summe als Ziel — sonst
    fehlt Flex-Konkurrenz in der Batterie-Simulation (inflated SoC BL Ziel).
    EV/Ladeplan und explizite Config-Ziele bleiben unverändert.

    ``horizon_targets_kwh``: the control solve's remaining energy (Live Chart 1). It replaces
    the daily-target base, so BL Ziel delivers what the shown plan delivers.
    """
    from data import consumer_targets

    consumers_cfg = (
        consumers
        if consumers is not None
        else config.get_flexible_consumers(optimizer_only=True)
    )
    if horizon_targets_kwh is not None:
        targets = remaining_horizon_targets(horizon_targets_kwh, consumers_cfg)
    else:
        targets = resolve_horizon_consumer_targets_kwh(
            optimization_matrix,
            consumer_daily_targets_kwh,
            flexible_consumers=consumers_cfg,
        )
        targets = apply_horizon_charging_limits(targets, charging_contexts or {})
    profile_totals = consumer_targets.resolve_horizon_flex_targets_kwh(
        optimization_matrix, consumers=consumers_cfg
    )
    _fill_profile_targets(targets, consumers_cfg, profile_totals)
    return targets


def _fill_profile_targets(targets: dict, consumers_cfg: list, profile_totals: dict) -> None:
    """Config consumers without a target but with profile energy get the profile sum."""
    for consumer in consumers_cfg:
        cid = consumer["id"]
        if (consumer.get("charging_schedule") or {}).get("enabled"):
            continue
        if consumer.get("daily_target_source", "config") != "config":
            continue
        explicit = float(consumer.get("daily_target_kwh", 0.0) or 0.0)
        profile_total = float(profile_totals.get(cid, 0.0) or 0.0)
        if explicit <= 0 and profile_total > 0 and float(targets.get(cid, 0.0) or 0.0) <= 0:
            targets[cid] = round(profile_total, 3)


def remaining_horizon_targets(
    horizon_targets_kwh: dict[str, float], consumers: list
) -> dict[str, float]:
    """The control solve's remaining energy per consumer of the window (0 when it has none)."""
    return {
        c["id"]: round(max(0.0, float(horizon_targets_kwh.get(c["id"], 0.0) or 0.0)), 3)
        for c in consumers
    }


def with_plan_energy_targets(
    horizon_targets_kwh: dict[str, float],
    horizon_schedule: list[dict],
    plan_energy_ids: list[str] | tuple[str, ...],
    n_slots: int,
) -> dict[str, float]:
    """Remaining energy with the plan's own energy for ``plan_energy_ids`` (Live).

    A heat pump on a Live store plan has no delivery in the MILP: it keeps the store in its
    band and reaches the terminal level, so its remaining kWh (daily target) is only a hint.
    BL Ziel delivers what the plan delivers for it, summed from the schedule's
    ``consumer_powers`` over the first ``n_slots`` slots (the chart rows' window).
    """
    from optimizer.slot_duration import DEFAULT_DT_H

    if len(horizon_schedule) < n_slots:
        raise ValueError(
            f"Plan-Energie: Plan hat {len(horizon_schedule)} Slots, Fenster {n_slots}."
        )
    out = dict(horizon_targets_kwh)
    for cid in plan_energy_ids:
        kw = sum(
            float((slot.get("consumer_powers") or {}).get(cid, 0.0) or 0.0)
            for slot in horizon_schedule[:n_slots]
        )
        out[cid] = round(kw * DEFAULT_DT_H, 3)
    return out


def resolve_applied_daily_targets(
    optimization_matrix: list,
    consumer_daily_targets_kwh: dict | None = None,
) -> dict[str, float]:
    """Ermittelt die Tagesziele, die die Simulation tatsächlich verwendet."""
    return resolve_horizon_consumer_targets_kwh(
        optimization_matrix,
        consumer_daily_targets_kwh,
    )


def _live_thermal_annual_label(consumer: dict, optimization_matrix: list | None) -> str | None:
    """Source label of a heat pump planned by a Live horizon plan; None outside Live.

    Same Live test as the planning (``is_live_thermal_planning``): a Live matrix whose first
    row stays ``forecast`` is still Live inside the cycle.
    """
    from optimizer.live_cycle_scope import is_live_thermal_planning

    if not is_live_thermal_planning(optimization_matrix):
        return None
    from house_config.planning_flex_bridge import _house_thermal_consumers
    from optimizer.scenario_planning_scope import planning_runtime_settings
    from optimizer.thermal_live_store import heat_storage_enabled

    profile = planning_runtime_settings().get("_house_profile") or {}
    source = next(
        (
            item
            for item in _house_thermal_consumers(profile)
            if str(item["id"]) == str(consumer["id"])
        ),
        None,
    )
    if source is None:
        # Planned in Live all the same; no store/house-plan detail without the house entry.
        logging.getLogger(__name__).warning(
            "Wärmeverbraucher %s: Live-Planung, aber kein passender Eintrag im Hausprofil.",
            consumer["id"],
        )
        return "thermal_annual (Live)"
    thermal = source.get("thermal") or source
    if heat_storage_enabled(thermal.get("heat_storage")):
        return "thermal_annual (Wärmespeicher Live)"
    return "thermal_annual (Hausplan Live)"


_SOURCE_LABELS = {
    "config": "config.json",
    "historical": "historical (Profil)",
    "loxone": "loxone",
    "loxone_remaining_hours": "loxone (Sollstunden)",
    "thermal": "thermal (RC-Modell)",
    "thermal_annual": "thermal_annual (HDD-Tagesziel)",
}


def _target_source_label(consumer: dict, ctx: dict | None, mode, matrix: list) -> str:
    """Source label of one consumer's target for the UI detail."""
    if ctx and ctx.get("source_label"):
        return ctx["source_label"]
    if mode == "profile_spec":
        return "Hausprofil (profile_spec)"
    if mode == "logged_day":
        return "geloggt (historischer Tag)"
    source_key = consumer.get("daily_target_source", "config")
    if source_key == "thermal_annual":
        live_thermal = _live_thermal_annual_label(consumer, matrix)
        if live_thermal is not None:
            return live_thermal
    return _SOURCE_LABELS.get(source_key, source_key)


def build_applied_targets_detail(
    optimization_matrix: list,
    consumer_daily_targets_kwh: dict | None = None,
    *,
    consumers: list | None = None,
    horizon_targets_kwh: dict[str, float] | None = None,
) -> list[dict]:
    """Bereitet die genutzten Tagesziele mit Verbrauchername und Quelle für die UI auf.

    ``horizon_targets_kwh``: the control solve's remaining energy (Live); it is the target shown.
    """
    consumption_mode = (
        optimization_matrix[0].get("consumption_mode") if optimization_matrix else None
    )
    targets = resolve_applied_daily_targets(optimization_matrix, consumer_daily_targets_kwh)
    active = consumers if consumers is not None else config.get_flexible_consumers(
        optimizer_only=True
    )
    charging_contexts = resolve_charging_contexts(
        optimization_matrix, consumer_daily_targets_kwh, consumers=active
    )
    targets = apply_horizon_charging_limits(targets, charging_contexts)
    if horizon_targets_kwh is not None:
        targets = remaining_horizon_targets(horizon_targets_kwh, active)
    details = []
    for consumer in active:
        cid = consumer["id"]
        source = _target_source_label(
            consumer, charging_contexts.get(cid), consumption_mode, optimization_matrix
        )
        details.append({
            "id": cid,
            "name": consumer["name"],
            "target_kwh": round(float(targets.get(cid, 0.0)), 3),
            "source": source,
        })
    return details


def build_baseline_targets_detail(
    optimization_matrix: list,
    *,
    consumers: list | None = None,
) -> list[dict]:
    """
    Ermittelt die pro Verbraucher in der Baseline enthaltene Tagesenergie.
    Historisch: geloggte Summen im Gesamtverbrauchs-Stundenprofil.
    Echtzeit: Summe der stündlichen Flex-Profile (flexible_consumer_profiles.csv).
    """
    if not optimization_matrix:
        return []
    consumption_mode = optimization_matrix[0].get("consumption_mode")
    logged_day = consumption_mode == "logged_day"
    profile_spec = consumption_mode == "profile_spec"
    active = consumers if consumers is not None else config.get_flexible_consumers(
        optimizer_only=True
    )
    details = []
    if logged_day or profile_spec:
        row_date = optimization_matrix[0].get("date")
        from data import consumer_targets
        totals = consumer_targets.resolve_historical_consumer_daily_targets(row_date)
        if profile_spec:
            source = "Hausprofil (profile_spec, cons_data Referenz)"
        else:
            source = "geloggt (Gesamtverbrauchs-Stundenprofil)"
        for consumer in active:
            cid = consumer["id"]
            details.append({
                "id": cid,
                "name": consumer["name"],
                "target_kwh": round(float(totals.get(cid, 0.0)), 3),
                "source": source,
            })
        return details
    flex_sums = {consumer["id"]: 0.0 for consumer in active}
    for row in optimization_matrix:
        flex = row.get("expected_flex_kw") or {}
        for consumer in active:
            flex_sums[consumer["id"]] += flex_kw_lookup(flex, consumer)
    from .slot_duration import DEFAULT_DT_H

    flex_sums = {
        cid: round(value * float(DEFAULT_DT_H), 3) for cid, value in flex_sums.items()
    }
    has_profile_flex = any(v > 0 for v in flex_sums.values())
    source = (
        "Verbrauchsprofil (flexible_consumer_profiles.csv)"
        if has_profile_flex
        else "Gesamtprofil (total_consumption_profiles.csv, nicht aufgeteilt)"
    )
    for consumer in active:
        cid = consumer["id"]
        details.append({
            "id": cid,
            "name": consumer["name"],
            "target_kwh": round(flex_sums.get(cid, 0.0), 3),
            "source": source,
        })
    return details


def resolve_baseload_kwh(optimization_matrix: list) -> float:
    """Summiert die Grundlast (kWh) über den Simulationshorizont."""
    if not optimization_matrix:
        return 0.0
    from .slot_duration import energy_kwh_from_kw

    return energy_kwh_from_kw(
        float(row.get("expected_p_act", 0.0) or 0.0) for row in optimization_matrix
    )


def build_energy_comparison_detail(
    optimization_matrix: list,
    consumer_daily_targets_kwh: dict | None = None,
    matched_flex_kwh: dict[str, float] | None = None,
    *,
    profile_fallback_kwh: dict[str, float] | None = None,
    consumers: list | None = None,
    horizon_targets_kwh: dict[str, float] | None = None,
) -> list[dict]:
    """Kombiniert Profil-Baseline, Ziel-Baseline und Optimierung je Verbraucher inkl. Grundlast.

    ``profile_fallback_kwh``: BL Ziel energy of config consumers with target 0 that the
    matched baseline simulates for the SoC only; it is not part of BL Ziel € / kWh.
    """
    baseload_kwh = resolve_baseload_kwh(optimization_matrix)
    consumption_mode = (
        optimization_matrix[0].get("consumption_mode") if optimization_matrix else None
    )
    if consumption_mode == "profile_spec":
        baseload_source = "Hausprofil (profile_spec)"
    elif consumption_mode == "logged_day":
        baseload_source = "geloggt (historischer Tag)"
    else:
        baseload_source = "Verbrauchsprofil (consumption_profiles.csv)"
    active = consumers if consumers is not None else config.get_flexible_consumers(
        optimizer_only=True
    )
    baseline_by_id = {
        item["id"]: item
        for item in build_baseline_targets_detail(
            optimization_matrix, consumers=active
        )
    }
    optimized_by_id = {
        item["id"]: item
        for item in build_applied_targets_detail(
            optimization_matrix,
            consumer_daily_targets_kwh,
            consumers=active,
            horizon_targets_kwh=horizon_targets_kwh,
        )
    }
    matched_flex = matched_flex_kwh or {}
    fallback = profile_fallback_kwh or {}
    rows = [{
        "name": "Grundlast",
        "baseline_kwh": baseload_kwh,
        "matched_baseline_kwh": baseload_kwh,
        "profile_fallback_kwh": 0.0,
        "optimization_kwh": baseload_kwh,
        "optimization_source": baseload_source,
    }]
    for consumer in active:
        cid = consumer["id"]
        base = baseline_by_id.get(cid, {})
        opt = optimized_by_id.get(cid, {})
        rows.append({
            "name": consumer["name"],
            "baseline_kwh": base.get("target_kwh", 0.0),
            "matched_baseline_kwh": matched_flex.get(cid, opt.get("target_kwh", 0.0)),
            "profile_fallback_kwh": float(fallback.get(cid, 0.0)),
            "optimization_kwh": opt.get("target_kwh", 0.0),
            "optimization_source": opt.get("source", ""),
        })
    return rows
