"""Chart-row helpers for horizon / baseline simulation."""
from __future__ import annotations

from datetime import datetime

from data.price_sources import is_extrapolated_source
from optimizer import battery as bat
from optimizer.consumer_power import uses_pv_follow
from optimizer.ess_min_soc import planned_mode_as_sent
from optimizer.import_cap_report import SLOT_CAUSE_KEY, SLOT_LIMIT_KEY
from optimizer.reserve_price_floor import BASE_MIN_SOC_KEY
from optimizer.slot_duration import DEFAULT_DT_H
from optimizer.targets import consumer_column_name, consumer_pv_follow_column_name

COL_EINSPEISEVERGUETUNG = "Einspeisevergütung (Cent/kWh)"
COL_PV_PROGNOSE = "PV-Prognose (kW)"
COL_PV_IST = "PV-Ist (kW)"
COL_VERBRAUCH_PROGNOSE = "Verbrauch-Prognose (kW)"
COL_BATTERIE_AKTION = "Geplante Batterie-Aktion (kW)"
COL_NETZBEZUG = "Netzbezug (kW)"
COL_SOC = "Simulierter SoC (%)"
# Raised SoC floor of the plan in this slot (virtual reserve); empty where it is min_soc.
COL_RESERVE_FLOOR_SOC = "Reserve-Boden SoC (%)"
# Automatik discharge limit of the slot (import cap); popped by ``finalize_chart_row_energy``.
AUTOMATIK_DISCHARGE_CAP_KEY = "_automatik_discharge_cap_kw"


def ess_soc_column_name(label: str) -> str:
    """Chart column for one ESS SoC series (multi-battery Chart1)."""
    text = str(label or "").strip() or "ESS"
    return f"Simulierter SoC {text} (%)"


def attach_ess_soc_columns(
    chart_row: dict,
    soc_by_ess: dict[str, float] | None,
    batteries: list[dict] | None,
) -> None:
    """Write per-entity SoC columns when ≥2 Chart1 SoC entities are present.

    ``batteries`` may be house ESS only or the expanded chart entity list
    (house + physical/virtual powerstations).
    """
    bats = [b for b in (batteries or []) if isinstance(b, dict)]
    if len(bats) < 2 or not soc_by_ess:
        return
    for bat in bats:
        ess_id = str(bat.get("id") or "").strip()
        if not ess_id or ess_id not in soc_by_ess:
            continue
        label = str(bat.get("label") or ess_id).strip() or ess_id
        chart_row[ess_soc_column_name(label)] = round(float(soc_by_ess[ess_id]), 1)


def _chart_price_fields(row: dict) -> dict:
    """Preis-Felder für Simulations-/Chart-Zeilen."""
    fields = {
        "Strompreis (Cent/kWh)": row["k_act"],
        "Preis extrapoliert": is_extrapolated_source(row.get("price_source")),
    }
    if "k_push_act" in row:
        fields[COL_EINSPEISEVERGUETUNG] = row["k_push_act"]
    return fields


def resolve_sell_price_cent(row: dict, default_sell_price_cent: float | None = None) -> float:
    """Stündliche Einspeisevergütung aus Chart-Zeile oder Fallback."""
    if COL_EINSPEISEVERGUETUNG in row:
        return float(row[COL_EINSPEISEVERGUETUNG])
    if default_sell_price_cent is not None:
        return float(default_sell_price_cent)
    raise ValueError(
        "Kein Einspeisepreis in der Zeile und kein Fallback angegeben "
        f"({COL_EINSPEISEVERGUETUNG} oder default_sell_price_cent)."
    )


_RESERVED_KW_COLUMNS = {
    COL_PV_PROGNOSE,
    COL_PV_IST,
    COL_VERBRAUCH_PROGNOSE,
    COL_BATTERIE_AKTION,
    COL_NETZBEZUG,
}


def flexible_consumer_power_kw(row: dict) -> float:
    """Summiert alle flexiblen Verbraucher-Leistungen aus einer Chart-Zeile."""
    return sum(
        float(value or 0.0)
        for key, value in row.items()
        if key.endswith(" (kW)") and key not in _RESERVED_KW_COLUMNS
    )


def _finalize_chart_rows_for_display(
    chart_rows: list[dict],
    charging_contexts: dict[str, dict] | None = None,
    *,
    flex_live_kw: dict[str, float] | None = None,
) -> None:
    """Chart-Darstellung: Sofort-Laden, manuelle Geräte und known-Generics als Flex-Spuren."""
    from optimizer.charge_immediate import apply_immediate_charge_to_chart_rows
    from optimizer.appliance_schedule import apply_appliance_schedules_to_chart_rows
    from house_config.known_chart_display import apply_known_generic_to_chart_rows

    apply_immediate_charge_to_chart_rows(
        chart_rows,
        charging_contexts,
        flex_live_kw=flex_live_kw,
    )
    apply_appliance_schedules_to_chart_rows(chart_rows)
    apply_known_generic_to_chart_rows(chart_rows)
    for chart_row in chart_rows:
        sync_chart_row_netzbezug(chart_row)


def _format_chart_uhrzeit(row: dict) -> str:
    slot_dt = row.get("slot_datetime")
    if isinstance(slot_dt, datetime):
        return slot_dt.strftime("%d.%m. %H:%M")
    hour = row.get("hour", 0)
    return f"{int(hour):02d}:00"


def _chart_row_slot_field(row: dict) -> dict:
    slot_dt = row.get("slot_datetime")
    if isinstance(slot_dt, datetime):
        return {"slot_datetime": slot_dt}
    return {}


def _chart_row_from_controls(
    row: dict,
    sim_soc: float,
    battery_params: dict,
    consumers_cfg: list,
    mode: int,
    target_power: float,
    consumer_powers: dict[str, float],
    consumer_pv_follow: dict[str, int],
    *,
    automatik_discharge_cap_kw: float | None = None,
) -> tuple[float, dict, int, float]:
    """Baut Chart-Zeile aus Modus/Flex-Leistungen (gemeinsam für MPC und commit-K).

    ``automatik_discharge_cap_kw`` (import cap): kept on the row for
    ``finalize_chart_row_energy``, which recomputes the action after the flex cap.
    """
    pv = row["expected_p_pv"]
    con = bat.effective_p_act(row, battery_params)
    total_flex_power = sum(consumer_powers.values())
    max_power = battery_params["max_power_kw"]
    batt_action = bat.battery_plan_kw_from_control(
        mode,
        target_power,
        pv,
        con,
        total_flex_power,
        max_power,
        automatik_discharge_cap_kw=automatik_discharge_cap_kw,
    )
    action_text = bat.steuerbefehl_for_mode(mode, target_power)
    old_soc = sim_soc
    sim_soc, batt_action = bat.apply_soc_change(
        old_soc,
        batt_action,
        battery_params["battery_capacity_kwh"],
        battery_params["efficiency"],
        battery_params["min_soc"],
        battery_params["max_soc"],
        dt_h=DEFAULT_DT_H,
        **bat.idle_drain_kwargs(battery_params),
    )
    chart_row = chart_row_layout(
        row,
        pv=pv,
        con=con,
        total_flex_power=total_flex_power,
        batt_action=batt_action,
        start_soc=old_soc,
        action_text=action_text,
        consumers_cfg=consumers_cfg,
        consumer_powers=consumer_powers,
        consumer_pv_follow=consumer_pv_follow,
    )
    if automatik_discharge_cap_kw is not None:
        chart_row[AUTOMATIK_DISCHARGE_CAP_KEY] = float(automatik_discharge_cap_kw)
    return sim_soc, chart_row, mode, target_power


def chart_row_layout(
    row: dict,
    *,
    pv: float,
    con: float,
    total_flex_power: float,
    batt_action: float,
    start_soc: float,
    action_text: str,
    consumers_cfg: list,
    consumer_powers: dict[str, float],
    consumer_pv_follow: dict[str, int],
) -> dict:
    """Chart row of one slot from its energy values (grid power from the balance)."""
    from optimizer.export_power_limit import clip_grid_kw_to_export_cap

    p_grid = clip_grid_kw_to_export_cap(
        con + total_flex_power - pv + round(batt_action, 2),
        k_push_act=row.get("k_push_act"),
    )
    chart_row = {
        "Uhrzeit": _format_chart_uhrzeit(row),
        **_chart_row_slot_field(row),
        **_chart_price_fields(row),
        COL_PV_PROGNOSE: pv,
        COL_VERBRAUCH_PROGNOSE: con,
        COL_BATTERIE_AKTION: round(batt_action, 2),
        COL_NETZBEZUG: round(p_grid, 2),
        COL_SOC: round(start_soc, 1),
        "Steuerbefehl": action_text,
    }
    for consumer in consumers_cfg:
        chart_row[consumer_column_name(consumer)] = round(
            consumer_powers.get(consumer["id"], 0.0), 2
        )
        if uses_pv_follow(consumer):
            chart_row[consumer_pv_follow_column_name(consumer)] = int(
                consumer_pv_follow.get(consumer["id"], 0) or 0
            )
    return chart_row


def set_chart_row_battery_action(chart_row: dict, batt_action: float) -> None:
    """Battery action of a chart row and the grid power that follows from it."""
    from optimizer.export_power_limit import clip_grid_kw_to_export_cap

    pv = float(chart_row[COL_PV_PROGNOSE])
    con = float(chart_row[COL_VERBRAUCH_PROGNOSE])
    total_flex = flexible_consumer_power_kw(chart_row)
    chart_row[COL_BATTERIE_AKTION] = round(batt_action, 2)
    chart_row[COL_NETZBEZUG] = round(
        clip_grid_kw_to_export_cap(
            con + total_flex - pv + chart_row[COL_BATTERIE_AKTION],
            k_push_act=chart_row.get(COL_EINSPEISEVERGUETUNG),
        ),
        2,
    )


def with_discharge_floor(battery_params: dict, floor_soc: float | None) -> dict:
    """Battery parameters for booking one slot whose plan stops the discharge at ``floor_soc``.

    Only for the SoC step: the control is still derived from the configured ``min_soc``. A SoC
    already below the floor stays where it is (``apply_soc_change``). The idle drain keeps its
    own floor: the battery drains through a reserve floor, not through the device's.
    """
    if floor_soc is None or float(floor_soc) <= float(battery_params["min_soc"]):
        return battery_params
    return {
        **battery_params,
        "min_soc": float(floor_soc),
        BASE_MIN_SOC_KEY: battery_params.get(BASE_MIN_SOC_KEY, battery_params["min_soc"]),
    }


def slot_discharge_floor(slot: dict | None) -> float | None:
    """Discharge floor (%) of a schedule slot with a single house battery (``None`` without)."""
    from optimizer.milp_result import DISCHARGE_FLOOR_SOC_KEY

    floors = (slot or {}).get(DISCHARGE_FLOOR_SOC_KEY) or {}
    return next(iter(floors.values()), None)


def slot_reserve_above_device(slot: dict | None) -> bool:
    """The slot's reserve floor is not covered by the device minimum SoC."""
    from optimizer.milp_result import RESERVE_ABOVE_DEVICE_KEY

    return bool((slot or {}).get(RESERVE_ABOVE_DEVICE_KEY))


def _chart_row_from_schedule_slot(
    row: dict,
    sim_soc: float,
    battery_params: dict,
    consumers_cfg: list,
    slot: dict,
) -> tuple[float, dict, int, float]:
    """Wendet einen MILP-Stundenplan-Slot open-loop auf die aktuelle SoC an."""
    consumer_powers = dict(slot.get("consumer_powers") or {})
    consumer_pv_follow = dict(slot.get("consumer_pv_follow") or {})
    total_flex = sum(consumer_powers.values())
    planned_soc = slot.get("planned_soc_percent")
    if planned_soc is None:
        planned_soc = sim_soc
    mode, target_power, _ = bat.derive_control_from_milp_plan(
        slot["milp_plan"],
        row,
        total_flex,
        sim_soc,
        float(planned_soc),
        battery_params,
        dt_h=DEFAULT_DT_H,
    )
    floor_soc = slot_discharge_floor(slot)
    mode = planned_mode_as_sent(
        mode,
        soc=sim_soc,
        battery_params=battery_params,
        reserve_above_device=slot_reserve_above_device(slot),
    )
    result = _chart_row_from_controls(
        row,
        sim_soc,
        with_discharge_floor(battery_params, floor_soc),
        consumers_cfg,
        mode,
        target_power,
        consumer_powers,
        consumer_pv_follow,
        automatik_discharge_cap_kw=bat.import_cap_discharge_cap_kw(
            slot["milp_plan"], row, total_flex, battery_params
        ),
    )
    if SLOT_LIMIT_KEY in slot:
        result[1][SLOT_LIMIT_KEY] = slot[SLOT_LIMIT_KEY]
        result[1][SLOT_CAUSE_KEY] = slot[SLOT_CAUSE_KEY]
    result[1].update(reserve_floor_marks(slot))
    return result


def reserve_floor_marks(slot: dict) -> dict:
    """Chart column of a schedule slot's raised SoC floor (empty when the slot has none)."""
    from optimizer.milp_result import RESERVE_FLOOR_SOC_KEY

    if RESERVE_FLOOR_SOC_KEY not in slot:
        return {}
    return {COL_RESERVE_FLOOR_SOC: float(slot[RESERVE_FLOOR_SOC_KEY])}


def horizon_end_soc_from_chart_rows(chart_rows: list[dict]) -> float | None:
    """End-SOC nach Horizontlauf (gesetzt in simulate_horizon auf der letzten Zeile)."""
    if not chart_rows:
        return None
    raw = chart_rows[-1].get("_horizon_end_soc")
    if raw is None:
        return None
    return float(raw)


def horizon_end_soc_percent(
    chart_rows: list[dict],
    initial_soc: float,
    battery_params: dict,
) -> float:
    """SoC after the last slot: its displayed start SoC plus its battery action.

    Every row shows the SoC at its start, so the last row alone gives the end;
    ``initial_soc`` is the answer for a run without rows.
    """
    if not chart_rows:
        return round(float(initial_soc), 1)
    last = chart_rows[-1]
    soc, _ = bat.apply_soc_change(
        float(last[COL_SOC]),
        float(last.get(COL_BATTERIE_AKTION, 0.0) or 0.0),
        battery_params["battery_capacity_kwh"],
        battery_params["efficiency"],
        battery_params["min_soc"],
        battery_params["max_soc"],
        dt_h=DEFAULT_DT_H,
        **bat.idle_drain_kwargs(battery_params),
    )
    return round(soc, 1)


def finalize_chart_row_energy(
    chart_row: dict,
    mode: int,
    target_power: float,
    old_soc: float,
    battery_params: dict,
) -> float:
    """Leitet Batterieaktion, Netzbezug und End-SoC aus Zeileninhalt ab (Huawei-Logik)."""
    pv = float(chart_row[COL_PV_PROGNOSE])
    con = float(chart_row[COL_VERBRAUCH_PROGNOSE])
    total_flex = flexible_consumer_power_kw(chart_row)
    max_power = battery_params["max_power_kw"]
    # Import cap: the limit of the slot; a flex-capped load only needs less.
    cap = chart_row.pop(AUTOMATIK_DISCHARGE_CAP_KEY, None)
    batt_action = bat.battery_plan_kw_from_control(
        mode, target_power, pv, con, total_flex, max_power, automatik_discharge_cap_kw=cap
    )
    new_soc, batt_action = bat.apply_soc_change(
        old_soc,
        batt_action,
        battery_params["battery_capacity_kwh"],
        battery_params["efficiency"],
        battery_params["min_soc"],
        battery_params["max_soc"],
        dt_h=DEFAULT_DT_H,
        **bat.idle_drain_kwargs(battery_params),
    )
    from optimizer.export_power_limit import clip_grid_kw_to_export_cap

    chart_row[COL_BATTERIE_AKTION] = round(batt_action, 2)
    chart_row[COL_NETZBEZUG] = round(
        clip_grid_kw_to_export_cap(
            con + total_flex - pv + chart_row[COL_BATTERIE_AKTION],
            k_push_act=chart_row.get(COL_EINSPEISEVERGUETUNG),
        ),
        2,
    )
    return new_soc


def sync_chart_row_netzbezug(chart_row: dict) -> None:
    """Netzbezug aus PV, Last, Flex und Batterie ableiten (Chart-Energiebilanz)."""
    from optimizer.export_power_limit import clip_grid_kw_to_export_cap

    pv = float(chart_row.get(COL_PV_PROGNOSE, 0.0) or 0.0)
    con = float(chart_row.get(COL_VERBRAUCH_PROGNOSE, 0.0) or 0.0)
    batt = float(chart_row.get(COL_BATTERIE_AKTION, 0.0) or 0.0)
    flex_sum = flexible_consumer_power_kw(chart_row)
    chart_row[COL_NETZBEZUG] = round(
        clip_grid_kw_to_export_cap(
            con + flex_sum - pv + batt,
            k_push_act=chart_row.get(COL_EINSPEISEVERGUETUNG),
        ),
        2,
    )
