"""Window consumption plausibility checks for backtesting."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from optimizer import _delivered_flex_kwh_from_rows
from simulation.baseload_validation import (
    baseload_kwh_from_chart_rows,
    derive_historical_baseload_kwh,
)

# Plausibilisierung: optimierter 24h-Verbrauch vs. historischer Gesamtverbrauch
# (MILP min_on-Constraints können kleine Abweichungen erzeugen)
CONSUMPTION_TOLERANCE_KWH = 0.5
CONSUMPTION_TOLERANCE_REL = 0.05


# meta key: per SE heat pump with a store balance, slot (ISO, naive) → [COP, model electricity kWh].
PLAUSIBILITY_HP_COP_KEY = "plausibility_hp_cop"


def plausibility_flex_kwh(
    delivered: dict[str, float],
    flexible_consumers: list | None,
    *,
    rows: list[dict] | None = None,
    hp_cop: dict[str, dict[str, list[float]]] | None = None,
) -> dict[str, float]:
    """Delivered flex in book terms: a heating rod counts as the energy of its parent.

    The rod has no booked demand; it replaces parent heat. Beside a fuel source its kWh stand
    for no power at all. Beside a heat pump with a COP per slot (``hp_cop``, SE store balance,
    SUSI P7) the pump and its rods count as the heat they delivered (pump electricity × the
    slot's COP plus rod heat) over the year model's COP of the same slots: the book's
    electricity is the year model's, so heat made at a better COP than the model's does not
    look like missing flex. Beside a heat pump without it the rod counts as rod kWh / JAZ.
    """
    from optimizer.thermal_flex_context import is_heating_rod_consumer

    consumers = list(flexible_consumers or [])
    rods = {
        str(consumer["id"]): consumer for consumer in consumers if is_heating_rod_consumer(consumer)
    }
    by_heat = _heat_pump_book_equivalent_kwh(rows, consumers, rods, hp_cop or {})
    out: dict[str, float] = {}
    for cid, kwh in delivered.items():
        rod = rods.get(cid)
        if cid in by_heat:
            out[cid] = by_heat[cid]
        elif by_heat and rod is not None and str(rod["parent_id"]) in by_heat:
            out[cid] = 0.0  # inside the parent's heat
        elif rod is None:
            out[cid] = float(kwh)
        elif rod["parent_heat_electric"]:
            out[cid] = float(kwh) / float(rod["parent_heat_efficiency"])
        else:
            out[cid] = 0.0
    return out


def _heat_pump_book_equivalent_kwh(
    rows: list[dict] | None,
    consumers: list[dict],
    rods: dict[str, dict],
    hp_cop: dict[str, dict[str, list[float]]],
) -> dict[str, float]:
    """Book electricity equivalent [kWh] of each heat pump in ``hp_cop`` (with its rods)."""
    if not hp_cop:
        return {}
    if rows is None:
        raise ValueError("Plausibilität: COP je Slot ohne die Zeilen des Fensters übergeben.")
    from optimizer.slot_duration import DEFAULT_DT_H, validate_dt_h
    from optimizer.targets import consumer_column_name
    from simulation.backtesting_horizon import naive_backtesting_slot

    dt_h = validate_dt_h(DEFAULT_DT_H)
    out: dict[str, float] = {}
    for consumer in consumers:
        pid = str(consumer["id"])
        slots = hp_cop.get(pid)
        if slots is None:
            continue
        rod_columns = [
            consumer_column_name(rod) for rod in rods.values() if str(rod["parent_id"]) == pid
        ]
        heat = model_heat = model_electric = 0.0
        for row in rows:
            key = naive_backtesting_slot(row["slot_datetime"]).isoformat()
            pump_kwh = float(row.get(consumer_column_name(consumer), 0.0) or 0.0) * dt_h
            rod_kwh = sum(float(row.get(column, 0.0) or 0.0) for column in rod_columns) * dt_h
            cop, model_kwh = _slot_cop(slots, key, pid, pump_kwh + rod_kwh)
            heat += pump_kwh * cop + rod_kwh
            model_heat += model_kwh * cop
            model_electric += model_kwh
        out[pid] = heat / _window_cop(slots, rows, model_heat, model_electric)
    return out


def _slot_cop(
    slots: dict[str, list[float]], key: str, pid: str, booked_kwh: float
) -> tuple[float, float]:
    """(COP, model electricity) of a slot; (0, 0) for a slot outside the store with nothing booked."""
    if key in slots:
        cop, model_kwh = (float(value) for value in slots[key])
        return cop, model_kwh
    if booked_kwh > 1e-9:
        raise ValueError(f"Plausibilität: Wärmepumpe {pid} ohne COP für Slot {key}.")
    return 0.0, 0.0


def _window_cop(
    slots: dict[str, list[float]], rows: list[dict], model_heat: float, model_electric: float
) -> float:
    """Year-model COP over the window; the plain mean of its slots without model electricity."""
    if model_electric > 1e-12:
        return model_heat / model_electric
    from simulation.backtesting_horizon import naive_backtesting_slot

    cops = [
        float(slots[key][0])
        for key in (naive_backtesting_slot(row["slot_datetime"]).isoformat() for row in rows)
        if key in slots
    ]
    if not cops:
        raise ValueError("Plausibilität: kein Slot des Fensters hat einen COP.")
    return sum(cops) / len(cops)


@dataclass
class PlausibilityResult:
    window_end: datetime
    historical_kwh: float
    optimized_kwh: float
    diff_kwh: float
    ok: bool
    historical_baseload_kwh: float | None = None
    optimized_baseload_kwh: float | None = None
    historical_flex_kwh: float | None = None
    optimized_flex_kwh: float | None = None
    baseload_diff_kwh: float | None = None
    flex_diff_kwh: float | None = None

    @property
    def label(self) -> str:
        return self.window_end.strftime("%Y-%m-%d %H:%M")


@dataclass
class PlausibilityReport:
    results: list[PlausibilityResult] = field(default_factory=list)

    @property
    def failed(self) -> list[PlausibilityResult]:
        return [r for r in self.results if not r.ok]

    def add(self, result: PlausibilityResult) -> None:
        self.results.append(result)


def _consumption_within_tolerance(historical_kwh: float, optimized_kwh: float) -> bool:
    diff = abs(optimized_kwh - historical_kwh)
    if diff <= CONSUMPTION_TOLERANCE_KWH:
        return True
    if historical_kwh <= 0:
        return diff <= CONSUMPTION_TOLERANCE_KWH
    return (diff / historical_kwh) <= CONSUMPTION_TOLERANCE_REL


def _standby_kwh_in_rows(chart_rows: list[dict], meta: dict) -> float:
    """ESS standby energy included in Verbrauch-Prognose but not in cons_data."""
    from optimizer.slot_duration import energy_kwh_from_kw

    standby_kw = max(0.0, float(meta.get("standby_power_kw") or 0.0))
    if standby_kw <= 0.0 or not chart_rows:
        return 0.0
    return energy_kwh_from_kw(standby_kw for _ in chart_rows)


def _fixed_load_kwh_in_rows(
    chart_rows: list[dict],
    flexible_consumers: list | None,
) -> float:
    """Fixed load (native filter run, continuous loads) inside Verbrauch-Prognose (kWh)."""
    import config
    from optimizer.fixed_load import fixed_load_kw_at, resolve_fixed_load_windows
    from optimizer.slot_duration import energy_kwh_from_kw

    consumers = (
        flexible_consumers
        if flexible_consumers is not None
        else config.get_flexible_consumers(optimizer_only=True)
    )
    windows = resolve_fixed_load_windows(consumers)
    if not windows or not chart_rows:
        return 0.0
    return energy_kwh_from_kw(
        sum(fixed_load_kw_at(windows, row["slot_datetime"]).values())
        for row in chart_rows
    )


def _plausibility_reference_values(
    meta: dict,
    flexible_consumers: list | None,
) -> tuple[float, float, float, dict[str, float]]:
    """Referenz-kWh für Plausibilität (spec vs. geloggt)."""
    from house_config.planning_flex_bridge import PROFILE_SPEC

    source = meta.get("consumption_source", "logged_day")
    if source == PROFILE_SPEC:
        reference_kwh = float(meta["spec_total_kwh"])
        reference_baseload = float(meta["spec_baseload_kwh"])
        flex_targets = dict(meta.get("spec_flex_targets_kwh") or {})
    else:
        reference_kwh = float(meta["historical_total_kwh"])
        flex_targets = dict(
            meta.get("historical_totals") or meta.get("consumer_daily_targets_kwh", {})
        )
        reference_baseload = float(
            meta.get("baseload_kwh")
            if meta.get("baseload_kwh") is not None
            else derive_historical_baseload_kwh(reference_kwh, flex_targets)
        )
    if flexible_consumers:
        flex_ids = {consumer["id"] for consumer in flexible_consumers}
        flex_targets = {
            key: value for key, value in flex_targets.items() if key in flex_ids
        }
    reference_flex = round(sum(float(v) for v in flex_targets.values()), 3)
    return reference_kwh, reference_baseload, reference_flex, flex_targets


def validate_window_consumption(
    chart_rows: list[dict],
    meta: dict,
) -> PlausibilityResult:
    """Prüft Grundlast und Flex getrennt gegen Referenz-24h-Werte (Spec oder Log)."""
    flexible_consumers = meta.get("_flexible_consumers")
    reference_kwh, reference_baseload, reference_flex, _flex_targets = (
        _plausibility_reference_values(meta, flexible_consumers)
    )

    optimized_baseload = baseload_kwh_from_chart_rows(
        chart_rows,
        flexible_consumers=flexible_consumers,
    )
    standby_kwh = _standby_kwh_in_rows(chart_rows, meta)
    if standby_kwh:
        optimized_baseload = round(max(0.0, optimized_baseload - standby_kwh), 3)
    # Fixed load (native filter run, continuous loads): booked in Verbrauch-Prognose,
    # counts as the consumer's flex.
    native_kwh = _fixed_load_kwh_in_rows(chart_rows, flexible_consumers)
    if native_kwh:
        optimized_baseload = round(optimized_baseload - native_kwh, 3)
    delivered_flex = plausibility_flex_kwh(
        _delivered_flex_kwh_from_rows(chart_rows, flexible_consumers=flexible_consumers),
        flexible_consumers,
        rows=chart_rows,
        hp_cop=meta.get(PLAUSIBILITY_HP_COP_KEY),
    )
    optimized_flex = round(sum(delivered_flex.values()), 3)
    # Sunrise: flex of the whole MILP horizon; the stash fails loud on flex outside the book.
    if meta.get("plausibility_optimized_flex_kwh") is not None:
        optimized_flex = round(float(meta["plausibility_optimized_flex_kwh"]), 3)
    optimized_flex = round(optimized_flex + native_kwh, 3)
    optimized_kwh = round(optimized_baseload + optimized_flex, 3)

    baseload_ok = _consumption_within_tolerance(
        reference_baseload, optimized_baseload
    )
    flex_ok = _consumption_within_tolerance(reference_flex, optimized_flex)
    total_ok = _consumption_within_tolerance(reference_kwh, optimized_kwh)
    ok = baseload_ok and flex_ok and total_ok

    return PlausibilityResult(
        window_end=meta["window_end"],
        historical_kwh=reference_kwh,
        optimized_kwh=optimized_kwh,
        diff_kwh=round(abs(optimized_kwh - reference_kwh), 3),
        ok=ok,
        historical_baseload_kwh=reference_baseload,
        optimized_baseload_kwh=optimized_baseload,
        historical_flex_kwh=reference_flex,
        optimized_flex_kwh=optimized_flex,
        baseload_diff_kwh=round(abs(optimized_baseload - reference_baseload), 3),
        flex_diff_kwh=round(abs(optimized_flex - reference_flex), 3),
    )


def print_plausibility_report(report: PlausibilityReport) -> None:
    total = len(report.results)
    failed = report.failed
    ok_count = total - len(failed)

    print("\n=== PLAUSIBILISIERUNG (24h-Gesamtverbrauch) ===")
    print(
        f"  {ok_count}/{total} Fenster OK "
        f"(Toleranz: {CONSUMPTION_TOLERANCE_KWH} kWh oder "
        f"{CONSUMPTION_TOLERANCE_REL:.0%} relativ)"
    )
    if failed:
        print(f"  WARN: {len(failed)} Fenster ausserhalb der Toleranz:")
        for item in failed[:10]:
            detail = (
                f"    Ende {item.label}: historisch={item.historical_kwh:.2f} kWh, "
                f"optimiert={item.optimized_kwh:.2f} kWh, Delta={item.diff_kwh:.2f} kWh"
            )
            if item.baseload_diff_kwh is not None and item.flex_diff_kwh is not None:
                detail += (
                    f" | Grundlast Δ={item.baseload_diff_kwh:.2f}, "
                    f"Flex Δ={item.flex_diff_kwh:.2f}"
                )
            print(detail)
        if len(failed) > 10:
            print(f"    ... und {len(failed) - 10} weitere")
    print("===============================================")


