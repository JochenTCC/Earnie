"""Live-cycle hooks for powerstations.

Import facade of ``optimizer.powerstation_writes``. Patch points here:
``_planning_powerstations``, ``_resolve_marker``; patch any other moved name in the sibling.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Callable

import config
from house_config.powerstation import BACKING_VIRTUAL, MODE_RESERVE
from optimizer.powerstation_reserve import (
    _group_reserve_appliances,
    advance_reserve_after_slot,
    collect_active_reserves,
    detect_trigger_from_power,
    physical_reserves,
    prepare_battery_params_for_reserves,
    protected_kwh_from_state,
    set_physical_stored_energy,
    virtual_asap_charge_kwh,
)
from runtime_store.powerstation_reserves import (
    confirm_power_signal,
    load_reserve_states,
    note_run_signal,
    set_trigger,
    suspend_reserve,
)
from optimizer.powerstation_writes import (  # noqa: F401  (re-exported: setpoint writers)
    _binding_for_ps,
    _ha_remap_powerstation_fields,
    _last_powerstation_sent,
    _loxone_ps_wire_value,
    _persist_ps_write_error,
    _physical_powerstation_ids,
    _resolve_marker,
    _standby_backup_physical_ids,
    _status_key,
    _utc_ts,
    _write_error_kinds,
    _write_powerstation_fields,
    _write_powerstation_ha,
    _write_powerstation_loxone,
    build_cycle_powerstation_fields,
    cycle_powerstation_charge_kw,
    cycle_standby_source_selects,
    last_powerstation_sent,
    planned_powerstation_loxone_sent,
    powerstations_with_charge_sent,
    write_cycle_powerstation_setpoints,
    write_physical_powerstation_charges,
    write_standby_source_selects,
)

logger = logging.getLogger(__name__)


ReadErrorReporter = Callable[[str, Exception], None]


class WaitReadErrors:
    """Logs each failing read source once per wait between two runs."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def __call__(self, source: str, exc: Exception) -> None:
        if source in self._seen:
            return
        self._seen.add(source)
        logger.warning(
            "Reserve-Freigabe (Warteschleife): %s nicht lesbar (%s: %s) — über dieses Signal "
            "keine Freigabe bis zum nächsten Lauf; weitere Fehler dieser Quelle in dieser "
            "Wartezeit werden nicht geloggt.",
            source,
            type(exc).__name__,
            exc,
        )


def _planning_powerstations(on_read_error: ReadErrorReporter | None = None) -> list[dict]:
    try:
        resolved = config.get_resolved_runtime_settings()
    except Exception as exc:  # noqa: BLE001
        if on_read_error is not None:
            on_read_error("Powerstation-Konfiguration", exc)
        return []
    if not isinstance(resolved, dict):
        return []
    value = resolved.get("_planning_powerstations")
    return list(value) if isinstance(value, list) else []


def _reserve_appliances(on_read_error: ReadErrorReporter | None = None) -> list[dict]:
    from house_config.powerstation import MODE_RESERVE

    try:
        appliances = config.get_appliances()
    except Exception as exc:  # noqa: BLE001
        if on_read_error is not None:
            on_read_error("Geräte-Konfiguration", exc)
        else:
            logger.warning("powerstation_live: get_appliances failed")
        return []
    return [
        a for a in appliances if str(a.get("mode") or "") == MODE_RESERVE
    ]


def load_active_reserves() -> list[dict[str, Any]]:
    return collect_active_reserves(
        appliances=_reserve_appliances(),
        powerstations=_planning_powerstations(),
    )


def without_absent_virtual_reserves(
    reserves: list[dict[str, Any]],
    *,
    absent_active: bool,
) -> list[dict[str, Any]]:
    """Drop the virtual reserves while the absent mode is effective (and book them empty)."""
    if not absent_active:
        return list(reserves)
    kept: list[dict[str, Any]] = []
    for reserve in reserves:
        if str(reserve.get("backing") or BACKING_VIRTUAL) != BACKING_VIRTUAL:
            kept.append(reserve)
            continue
        ps_id = str(reserve.get("powerstation_id") or "")
        if suspend_reserve(ps_id):
            logger.info(
                "Abwesenheitsmodus: virtuelle Reserve %s ausgesetzt und leer gebucht "
                "(%.2f kWh gespeichert) — nach der Rückkehr wird sie neu gefüllt.",
                ps_id,
                float(reserve.get("stored_kwh") or 0.0),
            )
    return kept


def load_cycle_reserves(
    telemetry: dict[str, Any] | None,
    *,
    absent_active: bool,
) -> list[dict[str, Any]]:
    """Reserves of a live cycle."""
    reserves = without_absent_virtual_reserves(
        load_active_reserves(), absent_active=absent_active
    )
    sync_triggers_from_telemetry(telemetry, reserves)
    with_soc = sync_physical_reserves_from_soc(reserves)
    reserves = without_absent_virtual_reserves(
        load_active_reserves(), absent_active=absent_active
    )
    for reserve in physical_reserves(reserves):
        reserve["level_from_soc"] = str(reserve["powerstation_id"]) in with_soc
    return reserves


def apply_reserves_to_battery_params(
    battery_params: dict | list[dict],
    reserves: list[dict[str, Any]] | None = None,
) -> dict | list[dict]:
    active = reserves if reserves is not None else load_active_reserves()
    return prepare_battery_params_for_reserves(battery_params, active)


def _consumers_by_id(on_read_error: ReadErrorReporter | None = None) -> dict[str, dict]:
    try:
        consumers = config.get_flexible_consumers()
    except Exception as exc:  # noqa: BLE001
        if on_read_error is not None:
            on_read_error("Verbraucher-Konfiguration", exc)
        return {}
    out: dict[str, dict] = {}
    for consumer in consumers or []:
        if not isinstance(consumer, dict):
            continue
        cid = str(consumer.get("id") or "").strip()
        if cid:
            out[cid] = consumer
    return out


def _telemetry_number(telemetry: dict[str, Any] | None, key: str) -> float | None:
    if not isinstance(telemetry, dict) or key not in telemetry:
        return None
    raw = telemetry.get(key)
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _digital_active_from_consumer(
    consumer: dict, on_read_error: ReadErrorReporter | None = None
) -> bool | None:
    from settings.ehal_marker_resolve import marker_sens_consumer_active

    io_name = marker_sens_consumer_active(consumer)
    if not io_name:
        return None
    try:
        from integrations.ehal_live import read_generic_value as fetch_loxone_generic_value

        raw = fetch_loxone_generic_value(io_name)
    except Exception as exc:  # noqa: BLE001
        if on_read_error is not None:
            on_read_error(f"Laufsignal {io_name}", exc)
        return None
    if raw is None:
        return None
    try:
        return float(raw) >= 0.5
    except (TypeError, ValueError):
        return None


def _live_power_kw(
    consumer: dict, on_read_error: ReadErrorReporter | None = None
) -> float | None:
    try:
        from integrations.ehal_live import resolve_consumer_live_power_kw

        return resolve_consumer_live_power_kw(consumer)
    except Exception as exc:  # noqa: BLE001
        if on_read_error is not None:
            on_read_error(f"Leistung von {consumer.get('id') or '?'}", exc)
        return None


def _first_telemetry_number(
    telemetry: dict[str, Any] | None, *keys: str
) -> float | None:
    for key in keys:
        value = _telemetry_number(telemetry, key)
        if value is not None:
            return value
    return None


SIGNAL_DIGITAL = "digital"
SIGNAL_POWER = "power"


def appliance_run_signal_active(
    appliance_id: str,
    *,
    telemetry: dict[str, Any] | None,
    consumers_by_id: dict[str, dict] | None = None,
    on_read_error: ReadErrorReporter | None = None,
) -> bool:
    """True when the appliance shows a run signal."""
    return (
        appliance_run_signal_kind(
            appliance_id,
            telemetry=telemetry,
            consumers_by_id=consumers_by_id,
            on_read_error=on_read_error,
        )
        is not None
    )


def appliance_run_signal_kind(
    appliance_id: str,
    *,
    telemetry: dict[str, Any] | None,
    consumers_by_id: dict[str, dict] | None = None,
    on_read_error: ReadErrorReporter | None = None,
) -> str | None:
    """Run signal of the appliance: ``SIGNAL_DIGITAL``, ``SIGNAL_POWER`` or ``None``."""
    cid = str(appliance_id or "").strip()
    if not cid:
        return None
    # ``flex.*`` is an accepted alias of ``consumer.*``.
    digital = _first_telemetry_number(
        telemetry,
        f"consumer.{cid}.sens_consumer_active",
        f"flex.{cid}.sens_consumer_active",
    )
    if digital is not None and digital >= 0.5:
        return SIGNAL_DIGITAL
    power = _first_telemetry_number(
        telemetry,
        f"consumer.{cid}.sens_power_act",
        f"flex.{cid}.sens_power_act",
    )
    power_seen = detect_trigger_from_power(power)
    consumer = (consumers_by_id or {}).get(cid)
    if consumer is None:
        return SIGNAL_POWER if power_seen else None
    live_digital = _digital_active_from_consumer(consumer, on_read_error)
    if live_digital is True:
        return SIGNAL_DIGITAL
    if power_seen:
        return SIGNAL_POWER
    live_power = _live_power_kw(consumer, on_read_error)
    return SIGNAL_POWER if detect_trigger_from_power(live_power) else None


def _release_now(ps_id: str, kind: str | None, *, running: bool, now: datetime | None) -> bool:
    if kind is None:
        return False
    if running or kind == SIGNAL_DIGITAL:
        return True
    return confirm_power_signal(ps_id, now=now)


def _reserve_appliance_ids(reserve: dict[str, Any]) -> list[str]:
    appliance_ids = [
        str(cid).strip()
        for cid in (reserve.get("appliance_ids") or [])
        if str(cid or "").strip()
    ]
    if not appliance_ids:
        singular = str(reserve.get("appliance_id") or "").strip()
        if singular:
            appliance_ids = [singular]
    return appliance_ids


def _strongest_signal_kind(kinds: set[str | None]) -> str | None:
    if SIGNAL_DIGITAL in kinds:
        return SIGNAL_DIGITAL
    if SIGNAL_POWER in kinds:
        return SIGNAL_POWER
    return None


def _pack_output_kw(
    telemetry: dict[str, Any] | None, reserve: dict[str, Any]
) -> float | None:
    ps_id = str(reserve["powerstation_id"])
    power_w = _telemetry_number(telemetry, f"ess.{ps_id}.sens_ess_power")
    if power_w is None and _binding_for_ps(ps_id, "sens_ess_power"):
        from integrations import ehal_live

        power_w = ehal_live.read_ess_power_w({"id": ps_id})
    return None if power_w is None else power_w / 1000.0


def advance_physical_reserves(
    reserves: list[dict[str, Any]],
    *,
    dt_h: float,
    sent_ids: set[str],
    now: datetime | None = None,
) -> None:
    """Book the charge sent to the physical packs and end finished appliance runs."""
    charge_kw = physical_charge_setpoints_kw(reserves)
    for reserve in physical_reserves(reserves):
        ps_id = str(reserve["powerstation_id"])
        booked = ps_id in sent_ids and not reserve["level_from_soc"]
        advance_reserve_after_slot(
            powerstation_id=ps_id,
            charged_kwh=charge_kw[ps_id] * dt_h if booked else 0.0,
            now=now,
        )


def sync_physical_reserves_from_soc(reserves: list[dict[str, Any]]) -> set[str]:
    """Take the stored energy of the physical packs from their SoC; returns the packs with a reading."""
    from integrations import ehal_live

    packs = {str(ps.get("id")): ps for ps in _planning_powerstations()}
    with_soc: set[str] = set()
    for reserve in physical_reserves(reserves):
        ps_id = str(reserve["powerstation_id"])
        if not _binding_for_ps(ps_id, "sens_ess_soc"):
            continue
        soc = ehal_live.read_mapped_ess_soc(packs[ps_id])
        if soc is None:
            logger.warning(
                "Powerstation '%s': Ladestand (ess.%s.sens_ess_soc) ohne Wert – Füllstand der "
                "Reserve wird aus der gesendeten Ladeleistung gerechnet.",
                ps_id,
                ps_id,
            )
            continue
        set_physical_stored_energy(ps_id, packs[ps_id], soc)
        with_soc.add(ps_id)
    return with_soc


def sync_triggers_from_telemetry(
    telemetry: dict[str, Any] | None,
    reserves: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> None:
    """Update the release state from the run signals."""
    consumers = _consumers_by_id()
    for reserve in reserves:
        ps_id = str(reserve.get("powerstation_id") or "")
        if not ps_id:
            continue
        kinds = {
            appliance_run_signal_kind(
                appliance_id, telemetry=telemetry, consumers_by_id=consumers
            )
            for appliance_id in _reserve_appliance_ids(reserve)
        }
        kind = _strongest_signal_kind(kinds)
        running = bool(reserve.get("trigger_active")) or reserve.get("state") == "discharging"
        triggered = _release_now(ps_id, kind, running=running, now=now)
        if not triggered:
            triggered = detect_trigger_from_power(_pack_output_kw(telemetry, reserve))
        if triggered:
            set_trigger(ps_id, active=True, now=now)


def _reserve_running_if_checked(
    ps: dict[str, Any], entry: dict[str, Any] | None
) -> bool | None:
    if str(ps.get("backing") or BACKING_VIRTUAL) != BACKING_VIRTUAL:
        return None
    if entry is None:
        return None
    running = bool(entry.get("trigger_active"))
    if not running and protected_kwh_from_state(entry) <= 1e-9:
        return None
    return running


def _release_group_on_signal(
    ps_id: str,
    group: list[dict[str, Any]],
    *,
    running: bool,
    consumers: dict[str, dict],
    report: ReadErrorReporter,
    now: datetime | None,
) -> bool:
    for appliance in group:
        appliance_id = str(appliance.get("id") or "").strip()
        kind = (
            appliance_run_signal_kind(
                appliance_id,
                telemetry=None,
                consumers_by_id=consumers,
                on_read_error=report,
            )
            if appliance_id
            else None
        )
        if not _release_now(ps_id, kind, running=running, now=now):
            continue
        if running:
            note_run_signal(ps_id, now=now)
            return False
        set_trigger(ps_id, active=True, now=now)
        logger.info(
            "Reserve %s freigegeben: Gerät %s läuft — Plan wird neu berechnet.",
            ps_id,
            appliance_id,
        )
        return True
    return False


def release_virtual_reserves_on_appliance_start(
    on_read_error: ReadErrorReporter | None = None,
    *,
    now: datetime | None = None,
) -> list[str]:
    """Release filled virtual reserves whose appliance runs; returns their ids."""
    report = on_read_error if on_read_error is not None else WaitReadErrors()
    ps_by_id = {
        str(p["id"]): p
        for p in _planning_powerstations(report)
        if isinstance(p, dict) and p.get("id")
    }
    groups = _group_reserve_appliances(_reserve_appliances(report), ps_by_id, warn=False)
    if not groups:
        return []
    states = load_reserve_states()
    consumers: dict[str, dict] | None = None
    latched: list[str] = []
    for ps_id, group in groups.items():
        running = _reserve_running_if_checked(ps_by_id[ps_id], states.get(ps_id))
        if running is None:
            continue
        if consumers is None:
            consumers = _consumers_by_id(report)
        if _release_group_on_signal(
            ps_id, group, running=running, consumers=consumers, report=report, now=now
        ):
            latched.append(ps_id)
    return latched


def advance_virtual_reserves_from_plan(
    *,
    battery_plan_kw: float,
    dt_h: float,
    reserves: list[dict[str, Any]],
    now: datetime | None = None,
) -> None:
    """Book a slot plan on the virtual reserves."""
    asap_total = virtual_asap_charge_kwh(reserves)
    charge_kw = max(0.0, float(battery_plan_kw))
    discharge_kw = max(0.0, -float(battery_plan_kw))
    charge_kwh = charge_kw * dt_h
    discharge_kwh = discharge_kw * dt_h

    virtual = [r for r in reserves if r.get("backing") == "virtual"]
    if not virtual:
        return

    needing = [r for r in virtual if float(r.get("asap_charge_kwh") or 0.0) > 1e-9]
    if needing and charge_kwh > 1e-9:
        share = charge_kwh / len(needing)
        for reserve in needing:
            advance_reserve_after_slot(
                powerstation_id=str(reserve["powerstation_id"]),
                charged_kwh=share,
            )

    discharging = [
        r for r in virtual if r.get("state") == "discharging" or r.get("trigger_active")
    ]
    share = discharge_kwh / len(discharging) if discharging else 0.0
    for reserve in discharging:
        advance_reserve_after_slot(
            powerstation_id=str(reserve["powerstation_id"]),
            discharged_kwh=share,
            now=now,
        )

    _ = asap_total


def physical_charge_setpoints_kw(
    reserves: list[dict[str, Any]],
) -> dict[str, float]:
    """Per powerstation_id → charge kW (0 when standby/full or discharging)."""
    out: dict[str, float] = {}
    for reserve in physical_reserves(reserves):
        ps_id = str(reserve["powerstation_id"])
        asap = float(reserve.get("asap_charge_kwh") or 0.0)
        max_charge = float(reserve.get("max_charge_power_kw") or 0.0)
        if asap > 1e-9 and max_charge > 0.0:
            out[ps_id] = max_charge
        else:
            out[ps_id] = 0.0
    return out


def appliance_is_reserve_mode(appliance: dict) -> bool:
    return str(appliance.get("mode") or "") == MODE_RESERVE


def load_standby_packs(
    telemetry: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    from optimizer.powerstation_standby import collect_standby_packs

    try:
        appliances = config.get_appliances()
    except Exception:  # noqa: BLE001
        appliances = []
    try:
        flex = config.get_flexible_consumers(optimizer_only=False)
    except Exception:  # noqa: BLE001
        flex = []
    by_id: dict[str, dict] = {}
    for item in list(flex or []) + list(appliances or []):
        if isinstance(item, dict) and str(item.get("id") or "").strip():
            by_id[str(item["id"]).strip()] = item
    return collect_standby_packs(
        powerstations=_planning_powerstations(),
        appliances=list(by_id.values()),
        telemetry=telemetry,
    )


def _live_fill_basis(
    primary: dict | None, matrix: list[dict[str, Any]], *, dt_h: float
) -> tuple[float, datetime] | None:
    from optimizer.reserve_price_floor import reserve_price_floor, slot_start

    plan = reserve_price_floor(primary, matrix, horizon=len(matrix), dt_h=dt_h) if primary else None
    if plan is None:
        return None
    first = plan.first_paying_slot()
    if first is None:
        return None
    price, at = plan.fill_price[first], plan.fill_at[first]
    if price is None or at is None:
        raise ValueError(
            f"Virtuelle Reserve: Slot {first} lohnt sich ohne Füllpreis/-zeitpunkt."
        )
    if at <= slot_start(matrix, 0):
        return (float(price), at)
    return None


def update_reserve_fill_basis(
    battery_params: dict | list[dict],
    matrix: list[dict[str, Any]],
    reserves: list[dict[str, Any]],
    *,
    dt_h: float,
) -> None:
    """Persist or clear the fill basis of the virtual reserves after a live plan."""
    from runtime_store.powerstation_reserves import (
        clear_fill_basis,
        reserve_update_lock,
        save_reserve_states,
        set_fill_basis,
    )

    virtual_ids = [
        str(r["powerstation_id"]) for r in reserves if r.get("backing") == BACKING_VIRTUAL
    ]
    if not virtual_ids:
        return
    primary = battery_params[0] if isinstance(battery_params, list) else battery_params
    basis = _live_fill_basis(primary, matrix, dt_h=dt_h)
    with reserve_update_lock():
        states = load_reserve_states()
        for ps_id in virtual_ids:
            entry = states.get(ps_id)
            if entry is None:
                continue
            if basis is None:
                clear_fill_basis(entry)
            else:
                set_fill_basis(entry, price=basis[0], at=basis[1])
        save_reserve_states(states)
    if basis is not None:
        logger.info(
            "Virtuelle Reserve gehalten: Füllbasis %.3f (%s)", basis[0], basis[1].isoformat()
        )
