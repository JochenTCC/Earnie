"""Regelauswertung für Soll/Ist-Abweichungen (Epic Soll-Ist)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

import config
from optimizer import battery as bat
from optimizer.deviation_facts import FlexPowerFacts, SlotDeviationFacts
from optimizer.deviation_rules import load_deviation_rules, validate_deviation_rules_document
from optimizer.filter_context import slot_in_native_window
from runtime_store.history_timeline import SLOT_PRESENT

Predicate = Callable[
    [SlotDeviationFacts, str, dict[str, Any], dict[str, float], dict[str, Any]],
    bool,
]

_MESSAGE_PATTERN = re.compile(r"\{(\w+)(:[^}]+)?\}")


@dataclass(frozen=True)
class DeviationEvent:
    rule_id: str
    category: str
    scope: str
    message: str
    label: str
    symbol: str
    color: str


def _power_tolerance(
    tolerances: dict[str, float],
    params: dict[str, Any] | None = None,
) -> float:
    if params and "power_kw" in params:
        return float(params["power_kw"])
    return float(tolerances["power_kw"])


def _flex_for_scope(facts: SlotDeviationFacts, scope: str) -> FlexPowerFacts | None:
    if scope == "battery":
        return None
    return facts.consumers.get(scope)


def _power_mismatch_positive(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    flex = _flex_for_scope(facts, scope)
    if flex is None:
        return False
    tol = _power_tolerance(tolerances, params)
    return flex.soll_kw > tol and (flex.soll_kw - flex.ist_kw) > tol


def _power_mismatch_any(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    flex = _flex_for_scope(facts, scope)
    if flex is None:
        return False
    tol = _power_tolerance(tolerances, params)
    return abs(flex.soll_kw - flex.ist_kw) > tol


def _plugged_in(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    _tolerances: dict[str, float],
    _params: dict[str, Any],
) -> bool:
    ctx = facts.charging_contexts.get(scope) or {}
    return bool(ctx.get("plugged_in"))


def _remaining_kwh_above_threshold(
    facts: SlotDeviationFacts,
    scope: str,
    rule: dict[str, Any],
    _tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    threshold = float(params.get("remaining_kwh_threshold", 0.5))
    remaining = facts.consumer_remaining_kwh.get(scope)
    if remaining is None:
        ctx = facts.charging_contexts.get(scope) or {}
        target = float(ctx.get("target_kwh") or 0.0)
        return target > threshold
    return remaining > threshold


def _thermal_actual_in_band(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    _tolerances: dict[str, float],
    _params: dict[str, Any],
) -> bool:
    thermal = facts.thermal.get(scope)
    if thermal is None or thermal.actual_c is None:
        return False
    if thermal.band_min is None or thermal.band_max is None:
        return False
    return thermal.band_min <= float(thermal.actual_c) <= thermal.band_max


def _heating_was_scheduled(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    _tolerances: dict[str, float],
    _params: dict[str, Any],
) -> bool:
    thermal = facts.thermal.get(scope)
    return bool(thermal and thermal.heating_scheduled)


def _mode_is_forced_charge(
    facts: SlotDeviationFacts,
    _scope: str,
    _rule: dict[str, Any],
    _tolerances: dict[str, float],
    _params: dict[str, Any],
) -> bool:
    from house_config.battery_control import BATTERY_CONTROL_FULL

    if facts.battery.control != BATTERY_CONTROL_FULL:
        return False
    return facts.battery.soll_mode == bat.MODE_ZWANGS_LADEN


def _mode_is_forced_discharge(
    facts: SlotDeviationFacts,
    _scope: str,
    _rule: dict[str, Any],
    _tolerances: dict[str, float],
    _params: dict[str, Any],
) -> bool:
    from house_config.battery_control import BATTERY_CONTROL_FULL

    if facts.battery.control != BATTERY_CONTROL_FULL:
        return False
    return facts.battery.soll_mode == bat.MODE_ZWANGS_ENTLADEN


def _ist_charge_kw(battery_kw: float) -> float:
    """Loxone: negatives Vorzeichen = Laden."""
    return max(0.0, -float(battery_kw))


def _ist_discharge_kw(battery_kw: float) -> float:
    return max(0.0, float(battery_kw))


def _battery_power_below_tolerance(
    facts: SlotDeviationFacts,
    _scope: str,
    _rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    """True when forced charge/discharge Soll is set but Ist is effectively zero.

    Catalog S3/S6 and rule messages say \"nicht ausgeführt\" — not slight
    underdelivery vs. setpoint (mean Ist can be a few 100 W short of Soll).
    The shipped forced-charge rules grade by energy instead
    (``battery_charge_energy_below_ratio``).
    """
    tol = _power_tolerance(tolerances, params)
    battery = facts.battery
    if battery.soll_mode == bat.MODE_ZWANGS_LADEN:
        soll = max(0.0, battery.soll_plan_kw)
        ist = _ist_charge_kw(battery.ist_power_kw)
        return soll > tol and ist <= tol
    if battery.soll_mode == bat.MODE_ZWANGS_ENTLADEN:
        soll = max(0.0, -battery.soll_plan_kw)
        ist = _ist_discharge_kw(battery.ist_power_kw)
        return soll > tol and ist <= tol
    return False


_ENERGY_PARAMS = ("max_ratio", "min_shortfall_kwh")


def _require_energy_params(
    rule: dict[str, Any], predicate: str, params: dict[str, Any]
) -> None:
    for name in _ENERGY_PARAMS:
        if name not in params:
            raise ValueError(
                f"Regel '{rule['id']}': {predicate} braucht params.{name}."
            )


def _energy_below_target(soll_kw: float, ist_kw: float, params: dict[str, Any]) -> bool:
    """Slot energy misses the target: ratio violated AND shortfall above the limit.

    Both energies are slot-mean power × slot length, so the ratio equals
    mean Ist / Soll and the shortfall is (Soll − Ist) × slot length.
    """
    from optimizer.slot_duration import DEFAULT_DT_H

    if ist_kw >= float(params["max_ratio"]) * soll_kw:
        return False
    return (soll_kw - ist_kw) * DEFAULT_DT_H > float(params["min_shortfall_kwh"])


def _battery_charge_energy_below_ratio(
    facts: SlotDeviationFacts,
    _scope: str,
    rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    """Forced charge: slot charge energy below ``max_ratio`` × target energy
    and more than ``min_shortfall_kwh`` short.

    A decision-time sample is not energy: without the closed-interval mean
    there is no verdict.
    """
    _require_energy_params(rule, "battery_charge_energy_below_ratio", params)
    battery = facts.battery
    if battery.soll_mode != bat.MODE_ZWANGS_LADEN or not battery.ist_is_slot_mean:
        return False
    tol = _power_tolerance(tolerances, params)
    soll = max(0.0, battery.soll_plan_kw)
    if soll <= tol:
        return False
    return _energy_below_target(soll, _ist_charge_kw(battery.ist_power_kw), params)


def _power_energy_below_ratio(
    facts: SlotDeviationFacts,
    scope: str,
    rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    """Consumer: slot energy below ``max_ratio`` × target energy and more than
    ``min_shortfall_kwh`` short.

    Same grading as the forced-charge rules; without the consumer's
    closed-interval mean there is no verdict.
    """
    _require_energy_params(rule, "power_energy_below_ratio", params)
    flex = _flex_for_scope(facts, scope)
    if flex is None or not flex.ist_is_slot_mean:
        return False
    tol = _power_tolerance(tolerances, params)
    if flex.soll_kw <= tol:
        return False
    return _energy_below_target(flex.soll_kw, max(0.0, flex.ist_kw), params)


def _power_energy_without_soll(
    facts: SlotDeviationFacts,
    scope: str,
    rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    """Consumer ran without enable: Soll within tolerance of 0, yet the slot
    energy exceeds ``min_energy_kwh``.

    Graded on the closed-interval mean like ``power_energy_below_ratio``; a
    decision-time sample (compressor start, standby spike) gives no verdict.
    """
    from optimizer.slot_duration import DEFAULT_DT_H

    if "min_energy_kwh" not in params:
        raise ValueError(
            f"Regel '{rule['id']}': power_energy_without_soll braucht "
            "params.min_energy_kwh."
        )
    flex = _flex_for_scope(facts, scope)
    if flex is None or not flex.ist_is_slot_mean:
        return False
    if flex.soll_kw > _power_tolerance(tolerances, params):
        return False
    return max(0.0, flex.ist_kw) * DEFAULT_DT_H > float(params["min_energy_kwh"])


def _pv_follow_setpoint_kw(flex: FlexPowerFacts) -> float:
    if flex.loxone_setpoint_kw is not None:
        return flex.loxone_setpoint_kw
    return flex.soll_kw


def _pv_follow_scheduled(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    flex = _flex_for_scope(facts, scope)
    if flex is None or flex.pv_follow_soll != 1:
        return False
    tol = _power_tolerance(tolerances, params)
    return _pv_follow_setpoint_kw(flex) > tol


def _pv_follow_power_below_tolerance(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    flex = _flex_for_scope(facts, scope)
    if flex is None or flex.pv_follow_soll != 1:
        return False
    tol = _power_tolerance(tolerances, params)
    setpoint = _pv_follow_setpoint_kw(flex)
    return setpoint > tol and (setpoint - flex.ist_kw) > tol


def _slot_quality_present(
    facts: SlotDeviationFacts,
    _scope: str,
    _rule: dict[str, Any],
    _tolerances: dict[str, float],
    _params: dict[str, Any],
) -> bool:
    return facts.slot_quality == SLOT_PRESENT


def _power_ist_without_soll(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    """Ist-Leistung vorhanden, obwohl kein Soll geplant war (soll ≈ 0, ist > Toleranz)."""
    flex = _flex_for_scope(facts, scope)
    if flex is None:
        return False
    tol = _power_tolerance(tolerances, params)
    return flex.soll_kw <= tol and flex.ist_kw > tol


def _slot_outside_native_filter_window(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    _tolerances: dict[str, float],
    _params: dict[str, Any],
) -> bool:
    """True nur, wenn das native Fenster bekannt ist UND der Slot außerhalb liegt.

    Konservativ: Bei fehlendem Fenster oder unbekanntem Slot-Zeitpunkt False —
    ein legitimer nativer Lauf wird so nie fälschlich als Fehler markiert.
    """
    window = facts.filter_windows.get(scope)
    if window is None or facts.slot_start is None:
        return False
    start = window.native_start_hour
    duration = window.native_duration_hours
    if start is None or duration is None or duration <= 0:
        return False
    return not slot_in_native_window(facts.slot_start, start, duration)


def _ist_power_above_nominal(
    facts: SlotDeviationFacts,
    scope: str,
    _rule: dict[str, Any],
    tolerances: dict[str, float],
    params: dict[str, Any],
) -> bool:
    """Ist-Leistung über der Nennleistung (Toleranz) — Plausibilitätswarnung."""
    flex = _flex_for_scope(facts, scope)
    if flex is None or flex.nominal_power_kw is None:
        return False
    tol = _power_tolerance(tolerances, params)
    return flex.ist_kw > flex.nominal_power_kw + tol


PREDICATES: dict[str, Predicate] = {
    "power_mismatch_positive": _power_mismatch_positive,
    "power_mismatch_any": _power_mismatch_any,
    "plugged_in": _plugged_in,
    "remaining_kwh_above_threshold": _remaining_kwh_above_threshold,
    "thermal_actual_in_band": _thermal_actual_in_band,
    "heating_was_scheduled": _heating_was_scheduled,
    "mode_is_forced_charge": _mode_is_forced_charge,
    "mode_is_forced_discharge": _mode_is_forced_discharge,
    "battery_power_below_tolerance": _battery_power_below_tolerance,
    "battery_charge_energy_below_ratio": _battery_charge_energy_below_ratio,
    "power_energy_below_ratio": _power_energy_below_ratio,
    "power_energy_without_soll": _power_energy_without_soll,
    "pv_follow_scheduled": _pv_follow_scheduled,
    "pv_follow_power_below_tolerance": _pv_follow_power_below_tolerance,
    "slot_quality_present": _slot_quality_present,
    "power_ist_without_soll": _power_ist_without_soll,
    "slot_outside_native_filter_window": _slot_outside_native_filter_window,
    "ist_power_above_nominal": _ist_power_above_nominal,
}


def _consumer_display_name(scope: str) -> str:
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        if consumer["id"] == scope:
            return str(consumer.get("name") or scope)
    return scope


def _battery_message_kw(battery: Any) -> tuple[float, float]:
    """Soll/Ist charge or discharge kW (both >= 0) for battery tooltips."""
    if battery.soll_mode == bat.MODE_ZWANGS_LADEN:
        return max(0.0, battery.soll_plan_kw), _ist_charge_kw(battery.ist_power_kw)
    if battery.soll_mode == bat.MODE_ZWANGS_ENTLADEN:
        return (
            max(0.0, -battery.soll_plan_kw),
            _ist_discharge_kw(battery.ist_power_kw),
        )
    return abs(float(battery.soll_plan_kw)), float(battery.ist_power_kw)


def _energy_message_values(soll_kw: float, ist_kw: float) -> dict[str, float]:
    from optimizer.slot_duration import DEFAULT_DT_H

    return {
        "soll_kwh": soll_kw * DEFAULT_DT_H,
        "ist_kwh": ist_kw * DEFAULT_DT_H,
        "ratio_pct": 100.0 * ist_kw / soll_kw if soll_kw > 0 else 0.0,
    }


def _message_context(facts: SlotDeviationFacts, scope: str) -> dict[str, Any]:
    if scope == "battery":
        soll_kw, ist_kw = _battery_message_kw(facts.battery)
        return {
            "scope": scope,
            "consumer_name": scope,
            "soll_kw": soll_kw,
            "ist_kw": ist_kw,
            "mismatch_kw": soll_kw - ist_kw,
            **_energy_message_values(soll_kw, ist_kw),
        }
    flex = facts.consumers.get(scope)
    soll_kw = 0.0 if flex is None else flex.soll_kw
    if flex is not None and flex.pv_follow_soll == 1:
        soll_kw = _pv_follow_setpoint_kw(flex)
    ist_kw = 0.0 if flex is None else flex.ist_kw
    return {
        "scope": scope,
        "consumer_name": _consumer_display_name(scope),
        "soll_kw": soll_kw,
        "ist_kw": ist_kw,
        "mismatch_kw": 0.0 if flex is None else flex.mismatch_kw,
        **_energy_message_values(soll_kw, max(0.0, ist_kw)),
    }


def format_deviation_message(template: str, values: dict[str, Any]) -> str:
    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        fmt = match.group(2) or ""
        if name not in values:
            return match.group(0)
        value = values[name]
        if fmt.startswith(":"):
            fmt = fmt[1:]
        return format(value, fmt) if fmt else str(value)

    return _MESSAGE_PATTERN.sub(_replace, template)


def _rule_matches(
    rule: dict[str, Any],
    facts: SlotDeviationFacts,
    tolerances: dict[str, float],
) -> bool:
    scope = str(rule["scope"])
    params = dict(rule.get("params") or {})
    for predicate_name in rule["when"]:
        predicate = PREDICATES.get(predicate_name)
        if predicate is None:
            raise ValueError(
                f"Unbekanntes Prädikat '{predicate_name}' in Regel '{rule['id']}'."
            )
        if not predicate(facts, scope, rule, tolerances, params):
            return False
    return True


def _build_event(
    rule: dict[str, Any],
    facts: SlotDeviationFacts,
    categories: dict[str, dict[str, str]],
) -> DeviationEvent:
    scope = str(rule["scope"])
    category = str(rule["category"])
    meta = categories[category]
    return DeviationEvent(
        rule_id=str(rule["id"]),
        category=category,
        scope=scope,
        message=format_deviation_message(
            str(rule["message"]),
            _message_context(facts, scope),
        ),
        label=str(meta["label"]),
        symbol=str(meta["symbol"]),
        color=str(meta["color"]),
    )


def _fallback_event(
    scope: str,
    category: str,
    facts: SlotDeviationFacts,
    categories: dict[str, dict[str, str]],
) -> DeviationEvent:
    meta = categories[category]
    flex = facts.consumers[scope]
    return DeviationEvent(
        rule_id="fallback",
        category=category,
        scope=scope,
        message=(
            f"{_consumer_display_name(scope)}: Soll {flex.soll_kw:.2f} kW, "
            f"Ist {flex.ist_kw:.2f} kW"
        ),
        label=str(meta["label"]),
        symbol=str(meta["symbol"]),
        color=str(meta["color"]),
    )


def evaluate_slot_deviations(
    facts: SlotDeviationFacts,
    rules_doc: dict[str, Any],
) -> list[DeviationEvent]:
    """Wendet Regeln auf einen Slot an; leer wenn slot_quality != present."""
    if facts.slot_quality != SLOT_PRESENT:
        return []

    validate_deviation_rules_document(rules_doc, source="rules_doc")
    tolerances = {key: float(value) for key, value in rules_doc["tolerances"].items()}
    categories = rules_doc["categories"]
    fallback = str(rules_doc["fallback"]["on_unclassified_mismatch"])

    by_scope = _enabled_rules_by_scope(rules_doc["rules"])

    events: list[DeviationEvent] = []
    matched_scopes: set[str] = set()
    for scope, scope_rules in by_scope.items():
        for rule in scope_rules:
            if _rule_matches(rule, facts, tolerances):
                events.append(_build_event(rule, facts, categories))
                matched_scopes.add(scope)
                break

    if fallback != "none":
        events.extend(
            _fallback_events(facts, matched_scopes, fallback, tolerances, categories)
        )
    return events


def _enabled_rules_by_scope(rules: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Enabled rules per scope (first-seen scope order), highest priority first."""
    enabled = [rule for rule in rules if rule.get("enabled", True)]
    by_scope: dict[str, list[dict[str, Any]]] = {}
    for rule in enabled:
        by_scope.setdefault(str(rule["scope"]), []).append(rule)
    for scope_rules in by_scope.values():
        scope_rules.sort(key=lambda item: int(item["priority"]), reverse=True)
    return by_scope


def _fallback_events(
    facts: SlotDeviationFacts,
    matched_scopes: set[str],
    fallback: str,
    tolerances: dict[str, float],
    categories: dict[str, dict[str, str]],
) -> list[DeviationEvent]:
    """Fallback events for consumers below their setpoint that no rule classified."""
    events: list[DeviationEvent] = []
    for scope, flex in facts.consumers.items():
        if scope in matched_scopes:
            continue
        tol = _power_tolerance(tolerances)
        if flex.soll_kw > tol and (flex.soll_kw - flex.ist_kw) > tol:
            events.append(_fallback_event(scope, fallback, facts, categories))
    return events


def evaluate_entry_deviations(
    entry: dict[str, Any],
    *,
    slot_quality: str = SLOT_PRESENT,
    rules_doc: dict[str, Any] | None = None,
    rules_path: str | None = None,
    slot_start: Any = None,
    closed_by_interval: dict | None = None,
) -> list[DeviationEvent]:
    """Facts aus Log-Eintrag bauen und Regeln auswerten."""
    from optimizer.deviation_facts import build_slot_deviation_facts

    facts = build_slot_deviation_facts(
        entry,
        slot_quality=slot_quality,
        slot_start=slot_start,
        closed_by_interval=closed_by_interval,
    )
    document = rules_doc if rules_doc is not None else load_deviation_rules(rules_path)
    return evaluate_slot_deviations(facts, document)
