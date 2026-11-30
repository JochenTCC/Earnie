"""Chart-row helpers for history_timeline (Ist-Log → Chart-/Tabellenzeilen)."""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import config
from data.live_consumption import is_dead_telemetry_snapshot
from data.planning_window import align_to_planning_timezone
from optimizer import battery as bat
from optimizer.consumer_power import uses_pv_follow
from optimizer.schedule import QUARTER_HOUR_MINUTES, quarter_hour_slot_start
from optimizer.simulation import flexible_consumer_power_kw
from optimizer.targets import (
    consumer_column_name,
    consumer_immediate_charge_column_name,
    consumer_pv_follow_column_name,
)
from settings.flexible_consumers import charging_context_lookup, flex_kw_lookup

from . import optimization_history
from .log_slot_time import instant_slot_key, is_ambiguous_wall_clock, parse_utc_instant
from .slot_ist_powers import (
    IST_SOURCE_MEAN,
    index_closed_intervals_by_start,
    resolve_ist_snapshot,
)
from .soc_plausibility import (
    battery_kw_from_soc_delta,
    ist_contradicts_soc_delta,
    sanitize_soc_reading,
)

# Same values as history_timeline public constants (avoid circular import).
CHART_IST_BATTERY_KW_COLUMN = "Ist Batterie-Leistung (kW)"
PV_IST_COLUMN = "PV-Ist (kW)"
SLOT_PRESENT = "present"
SLOT_HELD = "held"
SLOT_MISSING = "missing"


def _format_slot_time(slot_start: datetime, *, include_date: bool = False) -> str:
    if include_date:
        return slot_start.strftime("%d.%m. %H:%M")
    return slot_start.strftime("%H:%M")


def _align_log_timestamp(moment: datetime) -> datetime:
    return align_to_planning_timezone(moment, config.get_planning_timezone())


def _parse_completed_at(entry: dict[str, Any]) -> datetime | None:
    """Aware time of a log entry: ``completed_at``, else ``written_at_utc``, else ``written_at``.

    A naive time inside the repeated autumn hour is ambiguous: ``None`` (no slot).
    """
    text = entry.get("completed_at")
    parsed: datetime | None
    if isinstance(text, datetime):
        parsed = text
    elif text:
        try:
            parsed = datetime.fromisoformat(str(text))
        except ValueError:
            parsed = None
    else:
        parsed = None
    if parsed is None:
        parsed = parse_utc_instant(entry.get("written_at_utc"))
    if parsed is None:
        written = entry.get("written_at")
        if not written:
            return None
        try:
            parsed = datetime.fromisoformat(str(written))
        except ValueError:
            return None
    if parsed.tzinfo is None and is_ambiguous_wall_clock(parsed, _planning_zone()):
        return None
    return _align_log_timestamp(parsed)


def _planning_zone() -> ZoneInfo:
    return ZoneInfo(config.get_planning_timezone())


def log_entry_slot(entry: dict[str, Any]) -> datetime | None:
    """Quarter-hour slot of a log entry (fixed-offset local), ``None`` without a clear time."""
    completed = _parse_completed_at(entry)
    if completed is None:
        return None
    return instant_slot_key(completed, _planning_zone())


def _coerce_slot_start(slot_start: datetime) -> datetime:
    """Slot-Schlüssel für Log-Lookup (aware, Planungs-TZ, fester Offset)."""
    if slot_start.tzinfo is None:
        slot_start = _align_log_timestamp(slot_start)
    return instant_slot_key(slot_start, _planning_zone())


def _index_entries_by_slot(
    entries: list[dict[str, Any]],
) -> dict[datetime, dict[str, Any]]:
    by_slot: dict[datetime, dict[str, Any]] = {}
    for entry in entries:
        completed = _parse_completed_at(entry)
        if completed is None:
            continue
        slot = instant_slot_key(completed, _planning_zone())
        existing = by_slot.get(slot)
        if existing is None:
            by_slot[slot] = entry
            continue
        existing_at = _parse_completed_at(existing)
        if existing_at is None or completed > existing_at:
            by_slot[slot] = entry
    return by_slot


def _pv_forecast_kw_from_entry(entry: dict[str, Any]) -> float:
    return float(entry.get("forecast_pv_kw", 0.0) or 0.0)


def _chart_snapshot(entry: dict[str, Any]) -> dict[str, Any]:
    """Consumption snapshot for chart rows; dead all-zero telemetry is ignored."""
    snapshot = entry.get("consumption_snapshot") or {}
    if is_dead_telemetry_snapshot(snapshot):
        return {}
    return snapshot


def _power_kw_from_entry(
    entry: dict[str, Any],
    *,
    ist_snapshot: dict[str, Any] | None = None,
) -> tuple[float, float, float]:
    snapshot = ist_snapshot if ist_snapshot else _chart_snapshot(entry)
    pv = snapshot.get("pv_kw")
    if pv is None:
        pv = entry.get("forecast_pv_kw", 0.0)
    baseload = snapshot.get("baseload_kw")
    if baseload is None:
        baseload = entry.get("forecast_consumption_kw", 0.0)
    battery_plan = entry.get("battery_plan_kw")
    if battery_plan is None:
        mode = int(entry.get("mode", bat.MODE_AUTOMATIK))
        target_power = float(entry.get("target_power_kw", 0.0) or 0.0)
        if mode in (bat.MODE_ZWANGS_LADEN, bat.MODE_ZWANGS_ENTLADEN):
            battery_plan = target_power if mode == bat.MODE_ZWANGS_LADEN else -target_power
        else:
            battery_plan = 0.0
    return float(pv), float(baseload), float(battery_plan)


def _chart_battery_kw_from_snapshot(snapshot: dict[str, Any]) -> float | None:
    """Loxone ``battery_kw`` (negativ = laden) → Chart-Vorzeichen (positiv = laden)."""
    raw = snapshot.get("battery_kw")
    if raw is None:
        return None
    return round(-float(raw), 3)


def _pv_kw_for_balance(row: dict[str, Any]) -> float:
    """PV für Energiebilanz: Ist aus Log-Snapshot, sonst Prognose."""
    if PV_IST_COLUMN in row:
        raw = row.get(PV_IST_COLUMN)
        if raw is not None:
            try:
                ist = float(raw)
                if not math.isnan(ist):
                    return ist
            except (TypeError, ValueError):
                pass
    return float(row.get("PV-Prognose (kW)", 0.0) or 0.0)


def _netzbezug_kw_from_entry(
    entry: dict[str, Any],
    row: dict[str, Any],
    *,
    ist_snapshot: dict[str, Any] | None = None,
) -> float:
    """Netzbezug: gemessenes grid_kw (Ist), sonst Bilanz aus der Zeile."""
    snapshot = ist_snapshot if ist_snapshot else _chart_snapshot(entry)
    grid = snapshot.get("grid_kw")
    if grid is not None:
        return round(float(grid), 2)
    return round(
        float(row["Verbrauch-Prognose (kW)"])
        + flexible_consumer_power_kw(row)
        - _pv_kw_for_balance(row)
        + float(row["Geplante Batterie-Aktion (kW)"]),
        2,
    )


def _flex_dict_has_consumer(flex: dict[str, Any] | None, consumer: dict[str, Any]) -> bool:
    if not flex:
        return False
    return str(consumer["id"]) in flex


def _consumer_is_measured(measured_ids: Any, consumer: dict[str, Any]) -> bool:
    """True if measured_ids lists the canonical consumer id."""
    if measured_ids is None:
        return True
    return str(consumer["id"]) in measured_ids


def _consumer_kw_from_entry(
    entry: dict[str, Any],
    consumer: dict[str, Any],
    *,
    ist_snapshot: dict[str, Any] | None = None,
) -> float | None:
    """Flex-Leistung für Chart/Tabelle im Produktiv-Log — Ist, nicht MILP-Soll."""
    measured_ids = entry.get("flex_measured_ids")
    if not _consumer_is_measured(measured_ids, consumer):
        return None

    snapshot = ist_snapshot if ist_snapshot else _chart_snapshot(entry)
    flex_kw = snapshot.get("flex_kw") or {}
    if _flex_dict_has_consumer(flex_kw, consumer):
        return float(flex_kw_lookup(flex_kw, consumer))
    live = entry.get("flex_live_kw") or {}
    if _flex_dict_has_consumer(live, consumer):
        return float(flex_kw_lookup(live, consumer))
    if measured_ids is not None:
        return None
    return 0.0


def _attach_known_meter_flex_columns(
    row: dict[str, Any],
    entry: dict[str, Any],
    snapshot: dict[str, Any] | None,
) -> None:
    """Attach Ist kW for known house loads that have a live power meter.

    Optimizer flex columns are written separately; known generics with
    ``sens_power_act`` only appear in Chart 1 when logged in flex_kw / flex_live_kw.
    """
    from house_config.known_chart_display import chart_known_generics

    seen = {
        str(c.get("id") or "")
        for c in config.get_flexible_consumers(optimizer_only=True)
    }
    for known in chart_known_generics():
        cid = str(known.get("id") or "")
        if not cid or cid in seen:
            continue
        flex_kw = _consumer_kw_from_entry(entry, known, ist_snapshot=snapshot)
        if flex_kw is None:
            continue
        row[consumer_column_name(known)] = round(flex_kw, 2)
        seen.add(cid)


def _immediate_charge_flags_from_entry(entry: dict[str, Any] | None) -> dict[str, int]:
    """Sofort-Laden-Flags aus dem gespeicherten charging_contexts (falls vorhanden)."""
    contexts = (entry or {}).get("charging_contexts") or {}
    flags: dict[str, int] = {}
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        ctx = charging_context_lookup(contexts, consumer)
        flags[consumer_immediate_charge_column_name(consumer)] = (
            1 if ctx.get("immediate_charge") else 0
        )
    return flags


def _feed_in_price_cent_from_entry(entry: dict[str, Any] | None) -> float:
    """Einspeisevergütung aus k_push_act im Log, sonst der feste Preis des Einspeisetarifs."""
    if entry is not None and entry.get("k_push_act") is not None:
        return round(float(entry["k_push_act"]), 4)
    fixed = config.get_push_price_cent()
    if fixed is None:
        raise ValueError(
            "Einspeisepreis fehlt: Log-Eintrag ohne k_push_act, und der Einspeisetarif hat "
            "keinen festen Preis."
        )
    return round(fixed, 4)


def _import_price_cent_from_entry(
    entry: dict[str, Any],
    *,
    slot_start: datetime | None = None,
) -> float:
    """
    Bezugspreis (Cent/kWh) für Chart/Tabelle aus dem Produktiv-Log.

    Neu: market_price_cent ist Retail (k_act); optional epex_price_cent.
    Legacy: market_price_cent war EPEX (price_buy) — dann auf Retail umrechnen.
    """
    raw = float(entry.get("market_price_cent", 0.0) or 0.0)
    if entry.get("epex_price_cent") is not None:
        return round(raw, 4)

    k_push = entry.get("k_push_act")
    if k_push is None:
        return round(raw, 4)

    from data.edibert_slot_prices import require_pricing_reference, single_slot_cent
    from house_config.edibert_tariffs import EXPORT, IMPORT

    if slot_start is None:
        raise ValueError("Legacy-Logeintrag ohne epex_price_cent erfordert slot_start.")
    # Legacy entries stored one EPEX value per slot: price that quarter-hour on its own,
    # as the log did (no hourly mean, which would need the neighbouring slots).
    ref = require_pricing_reference(
        config.get_resolved_runtime_settings(), where="Verlauf (Legacy-Strompreis)"
    )
    expected_push = single_slot_cent(EXPORT, slot_start, raw, ref)
    if abs(float(expected_push) - float(k_push)) <= 0.05:
        return round(single_slot_cent(IMPORT, slot_start, raw, ref), 4)
    return round(raw, 4)


def _append_milp_table_columns(row: dict[str, Any], entry: dict[str, Any] | None) -> None:
    """
    Spalten, die nur in MILP-Chart-Zeilen vorkommen — für die Tabelle mit Defaults befüllen.

    Einspeisevergütung: k_push_act aus dem Produktiv-Lauf, sonst Config-Fallback.
    sofort_laden: aus charging_contexts des Produktiv-Laufs, sonst 0.
    """
    row["Einspeisevergütung (Cent/kWh)"] = _feed_in_price_cent_from_entry(entry)
    row.update(_immediate_charge_flags_from_entry(entry))


def _attach_history_ess_soc_columns(row: dict[str, Any], entry: dict[str, Any]) -> None:
    """Map logged ``soc_percent_by_ess`` onto per-label Chart1 SoC columns."""
    by_ess = entry.get("soc_percent_by_ess")
    if not isinstance(by_ess, dict) or not by_ess:
        return
    from optimizer.powerstation_soc_chart import load_chart_soc_entities
    from optimizer.sim_chart_rows import attach_ess_soc_columns

    entities = load_chart_soc_entities()
    attach_ess_soc_columns(
        row,
        {str(k): float(v) for k, v in by_ess.items()},
        entities,
    )


def history_house_batteries() -> list[dict]:
    """House-balance batteries of the configuration (the batteries of the plant SoC)."""
    from optimizer.milp_horizon import coerce_battery_params_list
    from optimizer.sim_horizon_chart_soc import house_balance_batteries

    return house_balance_batteries(coerce_battery_params_list(config.get_battery_params_list()))


def history_soc_battery_params(house: list[dict]) -> dict:
    """Battery of the history SoC line: the battery itself, or the plant battery of several."""
    if len(house) < 2:
        return config.get_battery_params()
    from optimizer.milp_horizon import plant_energy_params

    return plant_energy_params(house)


def history_soc_percent(entry: dict[str, Any], house: list[dict]) -> float:
    """SoC of a log entry for the history line.

    One house battery: the logged ``soc_percent``. Several: the plant SoC, energy-weighted from
    ``soc_percent_by_ess``; an entry whose map misses a battery with capacity (logs from before
    the map, a battery without reading) has none (NaN, a gap in the line).
    """
    if len(house) < 2:
        return round(float(entry.get("soc_percent", 0.0) or 0.0), 1)
    from optimizer.milp_horizon import plant_soc_percent
    from optimizer.sim_house_batteries import battery_id

    raw = entry.get("soc_percent_by_ess")
    by_ess = {str(k): float(v) for k, v in raw.items()} if isinstance(raw, dict) else {}
    for index, battery in enumerate(house):
        if float(battery.get("battery_capacity_kwh") or 0.0) > 0.0 and (
            battery_id(battery, index) not in by_ess
        ):
            return float("nan")
    return round(plant_soc_percent(house, by_ess), 1)


def entry_to_chart_row(
    entry: dict[str, Any],
    slot_start: datetime,
    *,
    include_date: bool = False,
    ist_snapshot: dict[str, Any] | None = None,
    house_batteries: list[dict] | None = None,
) -> dict[str, Any]:
    """Baut eine Chart-Zeile aus einem Produktiv-Durchlauf.

    ``house_batteries``: the batteries of the SoC column (``history_house_batteries`` when
    omitted); with several the column is the plant SoC (``history_soc_percent``).
    """
    house = history_house_batteries() if house_batteries is None else house_batteries
    mode = int(entry.get("mode", bat.MODE_AUTOMATIK))
    target_power = float(entry.get("target_power_kw", 0.0) or 0.0)
    snapshot = ist_snapshot if ist_snapshot else _chart_snapshot(entry)
    _, baseload, battery_plan = _power_kw_from_entry(entry, ist_snapshot=snapshot)
    row: dict[str, Any] = {
        "slot_datetime": slot_start,
        "Uhrzeit": _format_slot_time(slot_start, include_date=include_date),
        "Strompreis (Cent/kWh)": _import_price_cent_from_entry(
            entry, slot_start=slot_start
        ),
        "Preis extrapoliert": False,
        "PV-Prognose (kW)": round(_pv_forecast_kw_from_entry(entry), 3),
        "Verbrauch-Prognose (kW)": round(baseload, 3),
        "Geplante Batterie-Aktion (kW)": round(battery_plan, 3),
        "Simulierter SoC (%)": history_soc_percent(entry, house),
        "Steuerbefehl": bat.steuerbefehl_for_mode(mode, target_power),
    }
    _attach_history_ess_soc_columns(row, entry)
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        cid = consumer["id"]
        flex_kw = _consumer_kw_from_entry(
            entry, consumer, ist_snapshot=snapshot
        )
        row[consumer_column_name(consumer)] = (
            round(flex_kw, 2) if flex_kw is not None else None
        )
        if uses_pv_follow(consumer):
            pv_follow_map = entry.get("consumer_pv_follow") or {}
            row[consumer_pv_follow_column_name(consumer)] = int(
                pv_follow_map.get(cid, 0) or 0
            )
    _attach_known_meter_flex_columns(row, entry, snapshot)
    if snapshot.get("pv_kw") is not None:
        row[PV_IST_COLUMN] = round(float(snapshot["pv_kw"]), 3)
    row["Netzbezug (kW)"] = _netzbezug_kw_from_entry(
        entry, row, ist_snapshot=snapshot
    )
    ist_battery = _chart_battery_kw_from_snapshot(snapshot)
    if ist_battery is not None:
        row[CHART_IST_BATTERY_KW_COLUMN] = ist_battery
    _append_milp_table_columns(row, entry)
    return row


def _zero_flex_power(row: dict[str, Any]) -> None:
    """Hold-Forward gilt für SoC/Preis — flexible Verbraucher bleiben aus."""
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        row[consumer_column_name(consumer)] = 0.0
        if uses_pv_follow(consumer):
            row[consumer_pv_follow_column_name(consumer)] = 0
    baseload = float(row.get("Verbrauch-Prognose (kW)", 0.0) or 0.0)
    battery_plan = float(row.get("Geplante Batterie-Aktion (kW)", 0.0) or 0.0)
    row["Netzbezug (kW)"] = round(
        baseload - _pv_kw_for_balance(row) + battery_plan,
        2,
    )


def _missing_chart_row(
    slot_start: datetime,
    *,
    include_date: bool = False,
) -> dict[str, Any]:
    """Leere Zeile für fehlende Log-Slots (S-2, Spec v0.6.1 — kein Hold-Forward)."""
    row: dict[str, Any] = {
        "slot_datetime": slot_start,
        "Uhrzeit": _format_slot_time(slot_start, include_date=include_date),
        "Strompreis (Cent/kWh)": None,
        "Preis extrapoliert": False,
        "PV-Prognose (kW)": None,
        PV_IST_COLUMN: None,
        "Verbrauch-Prognose (kW)": None,
        "Geplante Batterie-Aktion (kW)": None,
        "Netzbezug (kW)": None,
        "Simulierter SoC (%)": None,
        "Steuerbefehl": "",
        "Einspeisevergütung (Cent/kWh)": None,
    }
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        row[consumer_column_name(consumer)] = None
        if uses_pv_follow(consumer):
            row[consumer_pv_follow_column_name(consumer)] = None
        row[consumer_immediate_charge_column_name(consumer)] = None
    return row


def _empty_chart_row(
    slot_start: datetime,
    *,
    include_date: bool = False,
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "slot_datetime": slot_start,
        "Uhrzeit": _format_slot_time(slot_start, include_date=include_date),
        "Strompreis (Cent/kWh)": 0.0,
        "Preis extrapoliert": False,
        "PV-Prognose (kW)": 0.0,
        "Verbrauch-Prognose (kW)": 0.0,
        "Geplante Batterie-Aktion (kW)": 0.0,
        "Netzbezug (kW)": 0.0,
        "Simulierter SoC (%)": 0.0,
        "Steuerbefehl": bat.steuerbefehl_for_mode(bat.MODE_AUTOMATIK, 0.0),
    }
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        row[consumer_column_name(consumer)] = 0.0
        if uses_pv_follow(consumer):
            row[consumer_pv_follow_column_name(consumer)] = 0
    _append_milp_table_columns(row, None)
    return row


def _battery_kw_for_soc_row(row: dict[str, Any]) -> float:
    ist = row.get(CHART_IST_BATTERY_KW_COLUMN)
    if ist is not None:
        try:
            return float(ist)
        except (TypeError, ValueError):
            pass
    plan = row.get("Geplante Batterie-Aktion (kW)")
    if plan is not None:
        try:
            return float(plan)
        except (TypeError, ValueError):
            pass
    return 0.0


def _sanitize_history_soc_rows(
    rows: list[dict[str, Any]],
    qualities: list[str],
    battery_params: dict,
) -> list[dict[str, Any]]:
    """Replace implausible Produktiv-Log SoC spikes using battery power integration.

    ``battery_params``: the battery of the SoC column (``history_soc_battery_params``). A row
    without SoC (NaN plant SoC) is left as it is and does not break the chain.
    """
    if not rows:
        return rows
    prev_soc: float | None = None
    last_raw_reported: float | None = None
    consecutive_same_reported = 0
    sanitized: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        row = dict(row)
        reported = row.get("Simulierter SoC (%)")
        if (
            reported is None
            or qualities[index] != SLOT_PRESENT
            or math.isnan(float(reported))
        ):
            sanitized.append(row)
            continue
        raw_reported = float(reported)
        if last_raw_reported is not None and raw_reported == last_raw_reported:
            consecutive_same_reported += 1
        else:
            consecutive_same_reported = 1
        last_raw_reported = raw_reported
        soc_value, corrected = sanitize_soc_reading(
            prev_soc,
            raw_reported,
            _battery_kw_for_soc_row(row),
            battery_params,
            consecutive_same_reported=consecutive_same_reported,
        )
        if corrected:
            row["Simulierter SoC (%)"] = soc_value
        prev_soc = float(row["Simulierter SoC (%)"])
        sanitized.append(row)
    return sanitized


def _reconcile_history_battery_with_soc(
    rows: list[dict[str, Any]],
    qualities: list[str],
    *,
    mean_usable: list[bool] | tuple[bool, ...] | None = None,
    battery_params: dict,
) -> list[dict[str, Any]]:
    """
    Replace instantaneous Ist battery when it opposes the SoC step to the next slot.

    Skip slots that already use a usable QH slot-mean (``mean_usable``). ``battery_params``:
    the battery of the SoC column (``history_soc_battery_params``).
    """
    if len(rows) < 2:
        return rows
    reconciled: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        row = dict(row)
        if mean_usable is not None and index < len(mean_usable) and mean_usable[index]:
            reconciled.append(row)
            continue
        if (
            index + 1 < len(rows)
            and qualities[index] == SLOT_PRESENT
            and qualities[index + 1] == SLOT_PRESENT
        ):
            ist_raw = row.get(CHART_IST_BATTERY_KW_COLUMN)
            soc = row.get("Simulierter SoC (%)")
            next_soc = rows[index + 1].get("Simulierter SoC (%)")
            if ist_raw is not None and soc is not None and next_soc is not None:
                try:
                    ist_kw = float(ist_raw)
                    soc_f = float(soc)
                    next_f = float(next_soc)
                except (TypeError, ValueError):
                    ist_kw = None
                    soc_f = next_f = None
                if (
                    ist_kw is not None
                    and soc_f is not None
                    and next_f is not None
                    and not math.isnan(ist_kw)
                    and not math.isnan(soc_f)
                    and not math.isnan(next_f)
                    and ist_contradicts_soc_delta(ist_kw, next_f - soc_f)
                ):
                    implied = battery_kw_from_soc_delta(
                        soc_f, next_f, battery_params
                    )
                    row[CHART_IST_BATTERY_KW_COLUMN] = implied
        reconciled.append(row)
    return reconciled


def _sanitize_dead_telemetry_rows(
    rows: list[dict[str, Any]],
    qualities: tuple[str, ...] | list[str],
    by_slot: dict[datetime, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Hold-forward load/flex when log slot exists but live meters returned all zeros."""
    last_good: dict[str, Any] | None = None
    sanitized: list[dict[str, Any]] = []
    for index, row in enumerate(rows):
        row = dict(row)
        if qualities[index] == SLOT_PRESENT:
            slot_start = row.get("slot_datetime")
            entry = (
                by_slot.get(_coerce_slot_start(slot_start))
                if slot_start is not None
                else None
            )
            snapshot = (entry or {}).get("consumption_snapshot") or {}
            if is_dead_telemetry_snapshot(snapshot):
                if last_good is not None and float(row.get("Verbrauch-Prognose (kW)") or 0) <= 0:
                    row["Verbrauch-Prognose (kW)"] = last_good["Verbrauch-Prognose (kW)"]
                    for consumer in config.get_flexible_consumers(optimizer_only=True):
                        col = consumer_column_name(consumer)
                        if float(row.get(col) or 0) <= 0 and last_good.get(col):
                            row[col] = last_good[col]
                    row["Netzbezug (kW)"] = _netzbezug_kw_from_entry(entry or {}, row)
            else:
                last_good = row
        sanitized.append(row)
    return sanitized


def _build_rows_for_slot_starts(
    slot_starts: tuple[datetime, ...] | list[datetime],
    *,
    include_date: bool = False,
) -> tuple[
    list[dict[str, Any]],
    tuple[str, ...],
    int,
    int,
    int,
    dict[datetime, dict[str, Any]],
    dict[datetime, dict[str, Any]],
]:
    if not slot_starts:
        return [], (), 0, 0, 0, {}, {}
    starts = tuple(slot_starts)
    window_start = _coerce_slot_start(starts[0])
    window_end = _coerce_slot_start(starts[-1]) + timedelta(minutes=QUARTER_HOUR_MINUTES)
    # One extra QH so closed_interval for the last visible slot is included.
    load_end = window_end + timedelta(minutes=QUARTER_HOUR_MINUTES)
    entries = optimization_history.load_replay_entries_between(window_start, load_end)
    by_slot = _index_entries_by_slot(entries)
    # Index ALL entries (not by_slot winners): a later same-slot rewrite may omit
    # closed_interval for the previous QH, which chart/deviation still need.
    closed_by = index_closed_intervals_by_start(entries)
    house = history_house_batteries()
    rows: list[dict[str, Any]] = []
    qualities: list[str] = []
    mean_usable_flags: list[bool] = []
    present = missing = 0
    held = 0  # no hold-forward: a slot without a log entry stays empty
    for slot_start in starts:
        slot = _coerce_slot_start(slot_start)
        entry = by_slot.get(slot)
        if entry is not None:
            ist_snap, source = resolve_ist_snapshot(slot, entry, closed_by)
            row = entry_to_chart_row(
                entry,
                slot,
                include_date=include_date,
                ist_snapshot=ist_snap,
                house_batteries=house,
            )
            present += 1
            qualities.append(SLOT_PRESENT)
            mean_usable_flags.append(source == IST_SOURCE_MEAN)
        else:
            row = _missing_chart_row(slot, include_date=include_date)
            missing += 1
            qualities.append(SLOT_MISSING)
            mean_usable_flags.append(False)
        rows.append(row)
    rows = _sanitize_dead_telemetry_rows(rows, qualities, by_slot)
    soc_battery = history_soc_battery_params(house)
    rows = _sanitize_history_soc_rows(rows, qualities, soc_battery)
    rows = _reconcile_history_battery_with_soc(
        rows, qualities, mean_usable=mean_usable_flags, battery_params=soc_battery
    )
    return rows, tuple(qualities), present, held, missing, by_slot, closed_by
