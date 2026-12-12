"""Live-only holiday / absent mode: Cockpit absence period OR EHAL plant ``sens_absent_mode``.

The Cockpit period (``runtime/cockpit_inputs.json``, Cockpit P3) replaced the house profile
switch ``absent_mode`` (decided 2026-12-12, Q3): absence is on while the Cockpit period runs or
the smarthome reports it; the Cockpit cannot cancel a smarthome absence.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Literal

logger = logging.getLogger(__name__)

ABSENT_EHAL_FIELD = "sens_absent_mode"

EhalReadState = Literal["unbound", "unreadable", "on", "off"]


def effective_absent_mode(cockpit_absent: bool, ehal_live: bool | None) -> bool:
    """OR activation: Cockpit absence period or live EHAL true."""
    return bool(cockpit_absent) or bool(ehal_live)


def cockpit_absence() -> tuple[datetime | None, str | None]:
    """``(return date, None)`` of an active Cockpit absence, ``(None, error)`` for a broken file.

    In the daemon the overlay of this cycle answers (``runtime_store.cockpit_inputs``); a broken
    file was logged there and counts as no Cockpit absence (Q6). Outside the daemon the file is
    read; its error is returned so the page can show it.
    """
    from runtime_store import cockpit_inputs
    from runtime_store.planning_clock import planning_now

    now = planning_now().astimezone()
    try:
        return cockpit_inputs.absence_until_from_file(now), None
    except (ValueError, OSError) as exc:
        return None, str(exc)


def ehal_read_state(ehal_live: bool | None, *, bound: bool) -> EhalReadState:
    if not bound:
        return "unbound"
    if ehal_live is None:
        return "unreadable"
    return "on" if ehal_live else "off"


def read_ehal_absent_mode(house_doc: dict | None = None) -> tuple[bool | None, bool]:
    """Read plant ``sens_absent_mode`` via the active EHAL backend.

    Returns ``(value, bound)`` where ``value`` is True/False/None (read failure)
    and ``bound`` is whether a plant binding is configured.
    """
    from integrations import ehal_live

    return ehal_live.read_absent_mode(house_doc)


def resolve_absent_status(
    profile: dict | None = None,
    *,
    house_doc: dict | None = None,
    read_ehal: bool = True,
) -> dict:
    """Snapshot for UI / live gate: Cockpit period, EHAL read, effective OR.

    ``profile`` is accepted for the callers' signature; absence no longer reads it.
    """
    del profile
    cockpit_until, cockpit_error = cockpit_absence()
    hk = cockpit_until is not None
    ehal_live: bool | None = None
    bound = False
    ehal_error: str | None = None
    if read_ehal:
        try:
            ehal_live, bound = read_ehal_absent_mode(house_doc)
        except Exception as exc:  # noqa: BLE001 - shown and logged, planning goes on
            logger.warning("EHAL absent_mode read failed: %s", exc)
            ehal_live = None
            bound = resolve_plant_binding_safe(house_doc)
            ehal_error = str(exc)
    effective = effective_absent_mode(hk, ehal_live)
    # A crash is "not readable", never "not bound": the binding may well exist.
    state = "unreadable" if ehal_error is not None else ehal_read_state(ehal_live, bound=bound)
    return {
        "cockpit_absent": hk,
        "cockpit_until": cockpit_until,
        "cockpit_error": cockpit_error,
        "ehal_live": ehal_live,
        "ehal_bound": bound,
        "ehal_state": state,
        "ehal_error": ehal_error,
        "effective": effective,
        "source": _absent_source_label(hk, ehal_live),
    }


def resolve_plant_binding_safe(house_doc: dict | None) -> bool:
    from house_config.ehal_bindings import resolve_plant_binding
    from house_config.profiles_store import load_default_house_profiles_doc

    if house_doc is None:
        house_doc = load_default_house_profiles_doc()
    return bool(resolve_plant_binding(house_doc, ABSENT_EHAL_FIELD))


def _absent_source_label(hk: bool, ehal_live: bool | None) -> str:
    ehal_on = bool(ehal_live)
    if hk and ehal_on:
        return "beide"
    if hk:
        return "Cockpit"
    if ehal_on:
        return "Smarthome"
    return ""


def matrix_is_live_snapshot(matrix: list | None) -> bool:
    return bool(matrix) and matrix[0].get("consumption_mode") == "live_snapshot"


def _house_consumers_by_id(house_profile: dict | None) -> dict[str, dict]:
    if not isinstance(house_profile, dict):
        return {}
    return {
        str(item.get("id") or ""): item
        for item in house_profile.get("consumers") or []
        if isinstance(item, dict) and item.get("id")
    }


def apply_thermal_absent_override(source: dict) -> dict:
    """Copy thermal_annual house consumer with reduced setpoint and persons=0."""
    out = dict(source)
    thermal = dict(source.get("thermal") or {})
    from house_config.profile_schema_defaults import house_thermal_default

    target = float(
        thermal.get(
            "target_temp_c",
            source.get("target_temp_c", house_thermal_default("target_temp_c")),
        )
    )
    reduction = thermal.get("absent_temp_reduction_c")
    if reduction is None:
        reduction = source.get("absent_temp_reduction_c")
    if reduction is None:
        legacy = thermal.get("absent_temp_c", source.get("absent_temp_c"))
        if legacy is not None:
            reduction = max(0.0, target - float(legacy))
        else:
            reduction = house_thermal_default("absent_temp_reduction_c")
    effective = max(0.0, target - float(reduction))
    thermal["target_temp_c"] = effective
    thermal["persons"] = 0
    out["thermal"] = thermal
    out["persons"] = 0
    out["target_temp_c"] = effective
    return out


def thermal_source_with_live_absent(
    source: dict,
    *,
    live_absent_active: bool,
) -> dict:
    """Apply absent thermal override when live effective absent + consumer opt-in."""
    if not live_absent_active or not source:
        return source
    if not bool(source.get("absent_mode_enabled", False)):
        return source
    return apply_thermal_absent_override(source)


def live_absent_skip_fixed_ids(
    house_profile: dict | None,
    *,
    active: bool,
) -> set[str]:
    """Opted-in non–Haus-Wärme IDs to omit from live known/fixed baseload overlay."""
    if not active:
        return set()
    skip: set[str] = set()
    for item in (house_profile or {}).get("consumers") or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("id") or "")
        if not cid:
            continue
        if not bool(item.get("absent_mode_enabled", False)):
            continue
        if str(item.get("type") or "") == "thermal_annual":
            continue
        skip.add(cid)
    return skip


def resolve_live_absent_skip_ids(house_profile: dict | None) -> set[str]:
    """Skip set for live overlay/chart when effective absent is ON."""
    status = resolve_absent_status(house_profile)
    return live_absent_skip_fixed_ids(
        house_profile,
        active=bool(status.get("effective")),
    )


def apply_absent_mode_to_live_flex(
    consumers: list[dict],
    house_profile: dict | None,
    *,
    active: bool,
) -> list[dict]:
    """Drop opted-in non–Haus-Wärme flex consumers when absent is effective."""
    if not active:
        return list(consumers)
    by_id = _house_consumers_by_id(house_profile)
    kept: list[dict] = []
    for consumer in consumers:
        cid = str(consumer.get("id") or "")
        house = by_id.get(cid)
        if house is None:
            kept.append(consumer)
            continue
        if not bool(house.get("absent_mode_enabled", False)):
            kept.append(consumer)
            continue
        if str(house.get("type") or "") == "thermal_annual":
            kept.append(consumer)
            continue
        logger.info(
            "Abwesenheitsmodus: Verbraucher '%s' von Live-Optimierung ausgeschlossen.",
            cid,
        )
    return kept
