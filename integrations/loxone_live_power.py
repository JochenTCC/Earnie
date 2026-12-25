"""Live power / meter resolution for Loxone flexible consumers."""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

import config
import logging
from settings.ehal_marker_resolve import (
    ehal_bindings,
    marker_flex_enable,
    marker_flex_power,
    marker_get_evcs_nominal_current,
    marker_sens_consumer_active,
    marker_sens_evcs_active_power,
    marker_sens_evcs_bat_capacity,
)
from settings.ev_power import (
    ampere_to_kw,
    ev_nominal_power_conversion,
)
from settings.flexible_consumers import runtime_consumer_id

logger = logging.getLogger(__name__)


def _parse_loxone_value(raw_value: str):
    from integrations import loxone_client as lc

    return lc._parse_loxone_value(raw_value)


def fetch_loxone_generic_value(io_name: str):
    from integrations import loxone_client as lc

    return lc.fetch_loxone_generic_value(io_name)


def fetch_filter_native_start_hour(io_name: str):
    from integrations import loxone_client as lc

    return lc.fetch_filter_native_start_hour(io_name)


def resolve_consumer_nominal_power_kw(consumer: dict) -> float:
    """Nennleistung (kW) aus live ``get_evcs_nominal_current`` (A) via push inbox.

    The marker resolves only the nominal *current* fields (bare or qualified, e.g.
    ``evcs.<Wallbox>.get_evcs_nominal_current`` on a fixed pair's view), so the value is
    always in amperes and is converted with the pair's voltage and phases.
    """
    fallback = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    io_name = marker_get_evcs_nominal_current(consumer)
    if not io_name:
        return fallback

    value = fetch_loxone_generic_value(io_name)
    if value is None:
        logger.warning(
            "Loxone: Keine gültige Nennleistung für '%s' (%s), Fallback %.2f kW",
            consumer.get("id"),
            io_name,
            fallback,
        )
        return fallback

    voltage_v, phases = ev_nominal_power_conversion(consumer)
    live = ampere_to_kw(float(value), voltage_v=voltage_v, phases=phases)

    if live <= 0:
        logger.warning(
            "Loxone: Keine gültige Nennleistung für '%s' (%s, value=%r), Fallback %.2f kW",
            consumer.get("id"),
            io_name,
            value,
            fallback,
        )
        return fallback
    return float(live)


def resolve_consumer_battery_capacity_kwh(consumer: dict) -> float | None:
    """Akkukapazität (kWh): Hausprofil-Bridge oder live sens_evcs_bat_capacity."""
    direct = consumer.get("battery_capacity_kwh")
    if direct is not None and float(direct) > 0:
        return float(direct)
    sched = consumer.get("charging_schedule") or {}
    sched_cap = sched.get("battery_capacity_kwh")
    if sched_cap is not None and float(sched_cap) > 0:
        return float(sched_cap)

    io_name = marker_sens_evcs_bat_capacity(consumer)
    cid = consumer.get("id", "?")
    if not io_name:
        logger.error(
            "Verbraucher '%s': sens_evcs_bat_capacity / "
            "battery_capacity_kwh_name fehlt.",
            cid,
        )
        return None

    value = fetch_loxone_generic_value(io_name)
    if value is None or float(value) <= 0:
        logger.error(
            "Loxone: Akkukapazität für '%s' (%s) nicht lesbar.",
            cid,
            io_name,
        )
        return None
    return float(value)


def consumers_with_live_nominal_power(consumers: list | None = None) -> list:
    """Kopie der Verbraucher mit zur Laufzeit aus Loxone gelesener Nennleistung."""
    import copy
    source = consumers if consumers is not None else config.get_flexible_consumers(optimizer_only=True)
    updated = []
    for consumer in source:
        item = copy.copy(consumer)
        item["nominal_power_kw"] = resolve_consumer_nominal_power_kw(consumer)
        updated.append(item)
    return updated


def _consumer_power_io_name(consumer: dict) -> str:
    """Live power Merker: EHAL bindings first, legacy ``loxone_inputs.power_name`` fallback."""
    sched = consumer.get("charging_schedule") or {}
    bindings = ehal_bindings(consumer)
    is_ev = consumer.get("type") == "ev" or (
        isinstance(sched, dict) and bool(sched.get("enabled"))
    )
    if not is_ev and isinstance(bindings, dict):
        is_ev = any(
            str(key or "").startswith(("sens_evcs_", "get_evcs_", "set_evcs_"))
            and str(value or "").strip()
            for key, value in bindings.items()
        )
    if is_ev:
        return marker_sens_evcs_active_power(consumer) or marker_flex_power(consumer)
    return marker_flex_power(consumer) or marker_sens_evcs_active_power(consumer)


def _binary_meter_kw(
    inputs: dict,
    nominal: float,
    *,
    primary_io_name: str = "",
    alternate_io_name: str = "",
) -> float | None:
    """Binärer Verbraucher: 0/1-Merker × Nennleistung.

    Optional alternate binary Merker (z. B. natives Filter-Relais neben
    Gesamt-Filterstatus) — läuft, wenn mindestens ein Merker ≥ 0,5 ist.
    Alternate-only is valid when no primary power Merker is configured.
    """
    io_name = str(primary_io_name or inputs.get("power_name", "")).strip()
    alt_name = str(
        alternate_io_name or inputs.get("alternate_binary_power_name", "")
    ).strip()
    if not io_name and not alt_name:
        return None
    readings: list[float | None] = []
    if io_name:
        readings.append(fetch_loxone_generic_value(io_name))
    if alt_name and alt_name != io_name:
        readings.append(fetch_loxone_generic_value(alt_name))
    if all(value is None for value in readings):
        return None
    if any(value is not None and float(value) >= 0.5 for value in readings):
        return round(nominal, 3)
    return 0.0


def _read_consumer_meter_kw(consumer: dict) -> float | None:
    """Reine Zähler-Messung (kW) ohne Fallback.

    None, wenn der Merker fehlt oder Loxone nicht antwortet — so lässt sich
    „gemessen" von „Fallback verwendet" unterscheiden.
    binary: Merker 0/1 × Nennleistung; power: direkter kW-Wert (≥ 0).
    """
    from settings.ehal_marker_resolve import marker_sens_filter_active

    inputs = consumer.get("loxone_inputs") or {}
    io_name = _consumer_power_io_name(consumer)
    alt_filter = marker_sens_filter_active(consumer)
    signal_type = str(inputs.get("signal_type") or consumer.get("signal_type", "power")).lower()
    nominal = float(consumer.get("nominal_power_kw", 0.0) or 0.0)
    if consumer.get("daily_target_source") == "heating_rod" and not io_name:
        # A rod without its own meter: the run state × nominal power (planned as binary).
        return _binary_meter_kw(
            inputs, nominal, primary_io_name=marker_sens_consumer_active(consumer)
        )
    if signal_type == "binary" and consumer.get("daily_target_source") != "heating_rod":
        return _binary_meter_kw(
            inputs,
            nominal,
            primary_io_name=io_name,
            alternate_io_name=alt_filter,
        )
    if not io_name:
        return None
    raw = fetch_loxone_generic_value(io_name)
    if raw is None:
        return None
    kind = (
        "sens_evcs_active_power"
        if io_name == marker_sens_evcs_active_power(consumer)
        else "sens_power_act"
    )
    return _hub_power_kw(raw, kind)


def _hub_power_kw(raw: float, kind: str) -> float | None:
    """Hub power reading → kW (≥ 0); unit and lower bound come from the role file."""
    from ehal.field_registry import apply_loxone_read, loxone_spec

    spec = loxone_spec(kind)
    if spec is None:
        raise KeyError(f"no loxone conversion for {kind}")
    watts = apply_loxone_read(raw, spec)
    if watts is None:
        return None
    return round(watts / 1000.0, 3)


def resolve_consumer_live_power_kw(
    consumer: dict,
    *,
    fallback_kw: float | None = None,
) -> float | None:
    """
    Aktuelle Leistung (kW) eines flexiblen Verbrauchers live aus Loxone.
    binary: Merker 0/1 × Nennleistung; power: direkter kW-Wert (≥ 0).
    """
    measured = _read_consumer_meter_kw(consumer)
    if measured is not None:
        return measured
    io_name = _consumer_power_io_name(consumer)
    if io_name:
        logger.warning(
            "Loxone: Keine Live-Leistung für '%s' (%s), Fallback %s kW",
            consumer.get("id"),
            io_name,
            fallback_kw,
        )
    return fallback_kw


FILTER_INFERENCE_TOLERANCE_KW = 0.05
POOL_FILTER_ID = "pool_filter"
SWIMSPA_HEATING_ID = "swimspa"


@dataclass(frozen=True)
class LiveFlexPowerResult:
    """Live-Leistungen flexibler Verbraucher: operativ (mit Fallback) vs. Chart-Ist."""

    kw: dict[str, float]
    chart_kw: dict[str, float]
    measured_ids: frozenset[str]


def _build_chart_kw(result: dict[str, float], measured_ids: set[str]) -> dict[str, float]:
    return {
        cid: round(float(result[cid]), 3)
        for cid in measured_ids
        if cid in result
    }


def _slot_in_native_filter_window(
    filter_contexts: dict[str, dict] | None,
    filter_consumer_id: str,
    slot_dt: datetime,
) -> bool:
    if not filter_contexts or slot_dt is None:
        return False
    ctx = filter_contexts.get(filter_consumer_id) or {}
    start = ctx.get("native_start_hour")
    duration = ctx.get("native_duration_hours")
    if start is None or duration is None:
        return False
    from optimizer.filter_context import slot_in_native_window

    return slot_in_native_window(slot_dt, float(start), float(duration))


def _shared_meter_heating_ids(consumers: list, filter_id: str) -> list[str]:
    """Heating/runtime ids whose shared meter lists ``filter_id`` under subtract."""
    found: list[str] = []
    for consumer in consumers:
        subtract_ids = (consumer.get("loxone_inputs") or {}).get(
            "subtract_consumer_ids"
        ) or []
        if filter_id not in subtract_ids:
            continue
        cid = runtime_consumer_id(consumer)
        if cid and cid not in found:
            found.append(cid)
    if found:
        return found
    # Legacy Fall B default when subtract_consumer_ids was never wired.
    if any(item.get("id") == SWIMSPA_HEATING_ID for item in consumers):
        return [SWIMSPA_HEATING_ID]
    return []


def _apply_native_filter_inference(
    result: dict[str, float],
    measured_ids: set[str],
    consumers: list,
    *,
    filter_contexts: dict[str, dict] | None,
    slot_datetime: datetime | None,
) -> None:
    """Filter-Ist aus Gesamtzähler, wenn Binär-Merker 0 sind aber natives Fenster + Last passt."""
    if slot_datetime is None:
        return
    if not _slot_in_native_filter_window(
        filter_contexts, POOL_FILTER_ID, slot_datetime
    ):
        return
    if float(result.get(POOL_FILTER_ID, 0.0) or 0.0) > 1e-9:
        return

    filter_consumer = next(
        (item for item in consumers if item.get("id") == POOL_FILTER_ID),
        None,
    )
    if filter_consumer is None:
        return
    nominal = float(filter_consumer.get("nominal_power_kw", 0.0) or 0.0)
    if nominal <= 1e-9:
        return

    for heating_id in _shared_meter_heating_ids(consumers, POOL_FILTER_ID):
        if heating_id not in measured_ids:
            continue
        total = float(result.get(heating_id, 0.0) or 0.0)
        if total <= 1e-9 or abs(total - nominal) > FILTER_INFERENCE_TOLERANCE_KW:
            continue

        result[POOL_FILTER_ID] = round(nominal, 3)
        result[heating_id] = round(max(0.0, total - nominal), 3)
        measured_ids.add(POOL_FILTER_ID)
        logger.info(
            "Loxone: natives Filterfenster — Filter %.3f kW aus Gesamtzähler %.3f kW "
            "inferiert (Binär-Merker 0, heating=%s).",
            nominal,
            total,
            heating_id,
        )
        return


def _subtract_shared_meter_loads(
    result: dict[str, float],
    consumers: list,
    measured_ids: set[str],
) -> dict[str, float]:
    """Zieht bei gemeinsamer Leistungsmessung enthaltene Verbraucher-Anteile ab.

    Misst der ``power_name`` eines Verbrauchers die Gesamtleistung mehrerer Lasten
    am selben Zähler (z. B. SwimSpa-Heizung inkl. Filter), listet er die enthaltenen
    IDs unter ``loxone_inputs.subtract_consumer_ids``. Der Abzug wird nur angewandt,
    wenn der Gesamtwert tatsächlich vom Zähler stammt (nicht aus dem Fallback) —
    sonst würde ein bereits filterfreier Fallback-Sollwert doppelt gekürzt.
    """
    corrected = dict(result)
    for consumer in consumers:
        subtract_ids = (consumer.get("loxone_inputs") or {}).get("subtract_consumer_ids") or []
        cid = runtime_consumer_id(consumer)
        if not subtract_ids or cid not in measured_ids or cid not in corrected:
            continue
        deduction = sum(float(result.get(sub_id, 0.0) or 0.0) for sub_id in subtract_ids)
        if deduction <= 0:
            continue
        new_value = round(max(0.0, corrected[cid] - deduction), 3)
        logger.info(
            "Loxone: '%s' Gesamtmessung %.3f kW − enthaltene Last(en) %s (%.3f kW) "
            "= %.3f kW.",
            cid,
            corrected[cid],
            list(subtract_ids),
            deduction,
            new_value,
        )
        corrected[cid] = new_value
    return corrected


def _house_profile_power_consumers() -> list[dict]:
    """House-profile consumers with a resolvable live power Merker (known/manual)."""
    resolved = config.CONFIG.get_resolved_runtime_settings()
    profile = resolved.get("_house_profile") if isinstance(resolved, dict) else None
    if not isinstance(profile, dict):
        return []
    out: list[dict] = []
    for consumer in profile.get("consumers") or []:
        if not isinstance(consumer, dict):
            continue
        cid = str(consumer.get("id") or "").strip()
        if not cid:
            continue
        if not (marker_flex_power(consumer) or marker_sens_evcs_active_power(consumer)):
            continue
        out.append(consumer)
    return out


def _default_live_power_consumers() -> list[dict]:
    """MILP flex plus house-profile loads that have a live power Merker."""
    from integrations import loxone_client as lc

    flex = list(lc.config.get_flexible_consumers())
    by_id: dict[str, dict] = {}
    for consumer in flex:
        cid = str(consumer.get("id") or "").strip()
        if cid:
            by_id[cid] = consumer
    for house_consumer in lc._house_profile_power_consumers():
        cid = str(house_consumer.get("id") or "").strip()
        if not cid:
            continue
        existing = by_id.get(cid)
        if existing is None:
            by_id[cid] = house_consumer
            continue
        if existing.get("ehal_bindings") or not house_consumer.get("ehal_bindings"):
            continue
        merged = dict(existing)
        merged["ehal_bindings"] = dict(house_consumer["ehal_bindings"])
        by_id[cid] = merged
    return list(by_id.values())


def resolve_flexible_consumers_live_power(
    fallbacks: dict[str, float] | None = None,
    consumers: list | None = None,
    *,
    filter_contexts: dict[str, dict] | None = None,
    slot_datetime: datetime | None = None,
) -> LiveFlexPowerResult:
    """
    Live-Leistungen aller flexiblen Verbraucher.

    ``kw`` enthält Fallbacks für cons_data/Delivery; ``chart_kw`` nur gemessene
    (und inferierte) Werte — ohne MILP-Soll — für Chart/Log-Ist.
    """
    from integrations import loxone_client as lc

    fallbacks = fallbacks or {}
    source = (
        consumers if consumers is not None else lc._default_live_power_consumers()
    )
    result: dict[str, float] = {}
    measured_ids: set[str] = set()

    for consumer in source:
        runtime_id = runtime_consumer_id(consumer)
        canonical_id = consumer["id"]
        fallback = float(
            fallbacks.get(runtime_id, fallbacks.get(canonical_id, 0.0)) or 0.0
        )
        io_name = _consumer_power_io_name(consumer)
        measured = _read_consumer_meter_kw(consumer)
        if measured is not None:
            measured_ids.add(runtime_id)
            result[runtime_id] = round(float(measured), 3)
            if io_name:
                logger.debug(
                    "Loxone Live-Leistung %s: %.3f kW (%s)",
                    runtime_id,
                    result[runtime_id],
                    io_name,
                )
        else:
            result[runtime_id] = round(fallback, 3)
            if io_name:
                logger.warning(
                    "Loxone: Keine Live-Leistung für '%s' (%s), Fallback %s kW",
                    runtime_id,
                    io_name,
                    fallback,
                )

    corrected = _subtract_shared_meter_loads(result, source, measured_ids)
    _apply_native_filter_inference(
        corrected,
        measured_ids,
        source,
        filter_contexts=filter_contexts,
        slot_datetime=slot_datetime,
    )
    chart_kw = _build_chart_kw(corrected, measured_ids)
    return LiveFlexPowerResult(
        kw=corrected,
        chart_kw=chart_kw,
        measured_ids=frozenset(measured_ids),
    )


def fetch_flexible_consumers_live_kw(
    fallbacks: dict[str, float] | None = None,
    consumers: list | None = None,
    *,
    filter_contexts: dict[str, dict] | None = None,
    slot_datetime: datetime | None = None,
) -> dict[str, float]:
    """
    Live-Leistungen aller flexiblen Verbraucher für cons_data.
    Fallback (z. B. Optimizer-Sollwerte) wenn Merker fehlt oder Loxone nicht antwortet.
    """
    return resolve_flexible_consumers_live_power(
        fallbacks,
        consumers,
        filter_contexts=filter_contexts,
        slot_datetime=slot_datetime,
    ).kw


def _load_live_components() -> dict:
    """Components document for live power; empty dict when it cannot be loaded."""
    try:
        from house_config.components_store import load_components_document
        from runtime_store.persist_paths import resolve_components_json_path

        path = resolve_components_json_path()
        return load_components_document(path) if path else {}
    except Exception:  # noqa: BLE001
        return {}


def _live_house_ess_power_w(components: dict, ess_spec) -> float | None:
    """Σ grid-tied house ESS power [W] of the Live scenario; None when it is incomplete."""
    from ehal.field_registry import apply_loxone_read
    from house_config.ess_bindings import resolve_battery_ess_binding
    from integrations.plant_balance import plant_batteries, sum_grid_tied_house_ess_power_w

    batteries = [
        b for b in (components.get("batteries") or []) if isinstance(b, dict)
    ]
    inverters = [
        inv for inv in (components.get("inverters") or []) if isinstance(inv, dict)
    ]
    try:
        batteries = plant_batteries(
            batteries, inverters, to_w=lambda raw: apply_loxone_read(raw, ess_spec)
        )
    except ValueError as exc:
        logger.warning("Loxone: Batterieleistung nicht lesbar: %s", exc)
        return None
    bat_by_id = {
        str(b.get("id") or "").strip(): b
        for b in batteries
        if str(b.get("id") or "").strip()
    }

    def _read_ess(bid: str) -> float | None:
        bat = bat_by_id.get(bid) or {}
        qid = resolve_battery_ess_binding(bat, "sens_ess_power")
        if not qid:
            return None
        return apply_loxone_read(fetch_loxone_generic_value(qid), ess_spec)

    try:
        return float(
            sum_grid_tied_house_ess_power_w(
                batteries=batteries,
                inverters=inverters,
                read_power_w=_read_ess,
            )
        )
    except ValueError:
        return None


def _live_inv_pv_scoped_w(components: dict, inv_spec, plant: dict) -> dict[str, float]:
    """Read mapped ``inv.*.sens_inv_power_pv`` values from Loxone (EHAL W)."""
    from ehal.field_registry import apply_loxone_read
    from ehal.inverter_fields import inv_field
    from integrations.pv_attribution import (
        grid_tied_inverters_with_pv,
        pv_power_within_tolerance_w,
    )

    inverters = [i for i in (components.get("inverters") or []) if isinstance(i, dict)]
    pv_systems = [
        p for p in (components.get("pv_systems") or []) if isinstance(p, dict)
    ]
    scoped: dict[str, float] = {}
    for inv in grid_tied_inverters_with_pv(inverters, pv_systems):
        iid = str(inv.get("id") or "").strip()
        if not iid:
            continue
        key = inv_field(iid, "sens_inv_power_pv")
        bindings = inv.get("ehal_bindings")
        if not isinstance(bindings, dict):
            continue
        io_name = str(bindings.get(key) or "").strip()
        if not io_name:
            continue
        raw = fetch_loxone_generic_value(io_name)
        value = apply_loxone_read(raw, inv_spec)
        if value is not None:
            value = pv_power_within_tolerance_w(value, plant)
        if value is not None:
            scoped[key] = value
    return scoped


def fetch_loxone_live_power() -> Optional[dict]:
    """
    Holt Echtzeit-Leistungswerte aus Loxone (hub kW → EHAL W → return kW).

    Plant AC PV is derived from mapped ``inv.*.sens_inv_power_pv`` (bare plant PV
    retired).
    """
    from ehal.field_registry import apply_loxone_read, loxone_spec
    from house_config.ehal_bindings import resolve_plant_binding
    from integrations.plant_balance import (
        balance_tolerances_from_plant,
        derive_sens_power_consumers_w,
    )
    from integrations.pv_attribution import derive_plant_pv_ac_w
    from optimizer.live_export_limit import load_house_doc

    house = load_house_doc()
    grid_io = resolve_plant_binding(house, "sens_grid_power_active")
    grid_spec = loxone_spec("sens_grid_power_active")
    ess_spec = loxone_spec("sens_ess_power")
    inv_spec = loxone_spec("sens_inv_power_pv")
    if grid_spec is None or ess_spec is None or inv_spec is None:
        return None
    grid_w = apply_loxone_read(fetch_loxone_generic_value(grid_io), grid_spec)
    if grid_w is None:
        return None

    components = _load_live_components()
    battery_w = _live_house_ess_power_w(components, ess_spec)
    if battery_w is None:
        return None

    inverters = [i for i in (components.get("inverters") or []) if isinstance(i, dict)]
    pv_systems = [
        p for p in (components.get("pv_systems") or []) if isinstance(p, dict)
    ]
    plant = house.get("plant") if isinstance(house.get("plant"), dict) else {}
    scoped = _live_inv_pv_scoped_w(components, inv_spec, plant)
    try:
        pv_w = float(derive_plant_pv_ac_w(scoped, inverters, pv_systems))
    except ValueError:
        return None

    grid_w = float(grid_w)
    pct, watts = balance_tolerances_from_plant(plant)
    try:
        house_w = derive_sens_power_consumers_w(
            {
                "sens_grid_power_active": grid_w,
                "sens_ess_power": float(battery_w),
            },
            plant_pv_w=pv_w,
            tolerance_pct=pct,
            tolerance_w=watts,
        )
    except ValueError:
        return None

    return {
        "pv": round(pv_w / 1000.0, 2),
        "house": round(float(house_w) / 1000.0, 2),
        "battery": round(float(battery_w) / 1000.0, 2),
        "grid": round(grid_w / 1000.0, 2),
    }


