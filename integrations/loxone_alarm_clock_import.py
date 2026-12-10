"""Greenfield Loxone import: AlarmClock → EV ready-by binding helpers."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from integrations.loxone_greenfield_import import ImportReport


def extract_alarm_clocks(doc: dict[str, Any]) -> list[str]:
    """LoxAPP3 AlarmClock Bezeichnungen (import bind → VO push get_evcs_ready_by_time)."""
    names: list[str] = []
    controls = doc.get("controls")
    if not isinstance(controls, dict):
        return names
    for meta in controls.values():
        if not isinstance(meta, dict):
            continue
        if str(meta.get("type") or "") != "AlarmClock":
            continue
        name = str(meta.get("name") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _ev_has_power_binding(consumer: dict) -> bool:
    """True when EV power field is activated (Q8: key presence, value may be empty)."""
    from ehal.flex_fields import is_flex_sens_power_act_field

    bindings = consumer.get("ehal_bindings")
    if not isinstance(bindings, dict):
        return False
    if "sens_evcs_active_power" in bindings:
        return True
    return any(is_flex_sens_power_act_field(str(key)) for key in bindings)


def _pick_alarm_clock_for_ev(clocks: list[str], consumer: dict) -> str | None:
    from integrations.loxone_efm_meters import identity_tokens, tokens_match

    if not clocks:
        return None
    if len(clocks) == 1:
        return clocks[0]
    label = str(consumer.get("label") or consumer.get("id") or "")
    ev_tokens = identity_tokens(label) | identity_tokens(str(consumer.get("id") or ""))
    for name in clocks:
        if tokens_match(ev_tokens, identity_tokens(name)):
            return name
    return clocks[0]


def _bind_alarm_clocks(
    consumers: list[dict],
    clocks: list[str],
    report: ImportReport,
) -> None:
    for consumer in consumers:
        if str(consumer.get("type") or "") != "ev":
            continue
        if not _ev_has_power_binding(consumer):
            continue
        bindings = (
            dict(consumer["ehal_bindings"])
            if isinstance(consumer.get("ehal_bindings"), dict)
            else {}
        )
        if "get_evcs_ready_by_time" in bindings:
            continue
        clock = _pick_alarm_clock_for_ev(clocks, consumer)
        if not clock:
            continue
        # Q8: activate the field; Merker name is not stored (VO push carries the ID).
        bindings["get_evcs_ready_by_time"] = ""
        consumer["ehal_bindings"] = bindings
        cid = str(consumer.get("id") or "").strip() or "?"
        report.alarm_clock_bound.append(f"{cid}:{clock}")
