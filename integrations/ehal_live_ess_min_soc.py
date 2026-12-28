"""Live write path of the device minimum SoC ``set_ess_min_soc``. internal doc ``ess-min-soc``"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from integrations.ehal_live_ref import live
from integrations.ess_min_soc_repeat import align_ledger, forget_decided, note_decided

logger = logging.getLogger("integrations.ehal_live_ess_min_soc")

KIND = "set_ess_min_soc"
MAX_WRITES_KEY = "ess_min_soc_max_writes_per_day"
# [% SoC]
READ_BACK_TOLERANCE_PCT = 0.1
# [s]
READ_BACK_CONFIRM_S = 1200.0


@dataclass
class MinSocCycle:
    battery_id: str
    decision: Any  # optimizer.ess_min_soc.MinSocDecision
    entry: dict[str, Any]
    today: str

    @property
    def write_pct(self) -> float | None:
        return self.decision.target_pct if self.decision.write else None

    @property
    def held_pct(self) -> float | None:
        return self.decision.held_pct


_warned_secondary: set[str] = set()


def _warn_secondary_mappings() -> None:
    from house_config.ess_bindings import (
        mappable_batteries,
        primary_battery,
        resolve_battery_ess_binding,
    )

    batteries = mappable_batteries()
    primary_id = str((primary_battery(batteries) or {}).get("id") or "").strip()
    for bat in batteries:
        bid = str(bat.get("id") or "").strip()
        if not bid or bid == primary_id or bid in _warned_secondary:
            continue
        if resolve_battery_ess_binding(bat, KIND):
            _warned_secondary.add(bid)
            logger.warning(
                "set_ess_min_soc ist bei Batterie %s zugeordnet, Earnie schreibt es nur für die "
                "erste Hausbatterie (%s, trägt die virtuellen Reserven) — Zuordnung wirkt nicht",
                bid,
                primary_id or "?",
            )


_state_failure: str | None = None


def earnie_writes_setpoints() -> bool:
    """True when neither Silent nor Shadow mode is on."""
    from runtime_store.shadow import mode as shadow_mode

    if shadow_mode.is_shadow_mode():
        return False
    return not bool(live.config.is_loxone_silent_mode())


def _mapped_binding() -> str:
    if live.is_openems_backend():
        return ""
    if not earnie_writes_setpoints():
        return ""
    from house_config.ess_bindings import resolve_primary_ess_binding

    _warn_secondary_mappings()
    return resolve_primary_ess_binding(KIND)


_state_failure_logged = False


def channel_binding() -> str:
    """``set_ess_min_soc`` binding of the primary battery; ``""`` when inactive or after a failed state save."""
    global _state_failure_logged
    binding = _mapped_binding()
    if binding and _state_failure is not None:
        if not _state_failure_logged:
            _state_failure_logged = True
            logger.error(
                "set_ess_min_soc: Zustandsdatei nicht speicherbar (%s) — Kanal bis zum Neustart "
                "aus, die Reserve hält Earnie per Entladesperre / Entladegrenze",
                _state_failure,
            )
        return ""
    return binding


def writes_device_min_soc(ess_id: str | None, battery_params: dict) -> bool:
    """True when ``set_ess_min_soc`` is Earnie's for this battery, also after a failed state save."""
    from house_config.battery_control import (
        BATTERY_CONTROL_READ_ONLY,
        control_from_battery_params,
    )
    from house_config.ess_bindings import primary_battery

    if not ess_id or control_from_battery_params(battery_params) == BATTERY_CONTROL_READ_ONLY:
        return False
    if not _mapped_binding():
        return False
    primary = primary_battery()
    return str((primary or {}).get("id") or "").strip() == str(ess_id)


def max_writes_per_day() -> int:
    """``plant.ess_min_soc_max_writes_per_day`` or the schema default; ``ValueError`` unless an int >= 1."""
    from house_config.profile_schema_defaults import schema_default
    from optimizer.live_export_limit import load_house_doc

    house = load_house_doc()
    plant = house.get("plant") if isinstance(house, dict) else None
    raw = plant.get(MAX_WRITES_KEY) if isinstance(plant, dict) else None
    if raw is None:
        return int(schema_default("plant", MAX_WRITES_KEY))
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        raise ValueError(f"plant.{MAX_WRITES_KEY} muss eine ganze Zahl >= 1 sein (got {raw!r}).")
    return int(raw)


def local_today(now: datetime | None = None) -> str:
    from zoneinfo import ZoneInfo

    moment = now or datetime.now(timezone.utc)
    return moment.astimezone(ZoneInfo(live.config.get_planning_timezone())).date().isoformat()


def _rolled(entry: dict[str, Any], today: str) -> dict[str, Any]:
    out = dict(entry)
    if out.get("day") != today:
        out["day"] = today
        out["writes"] = []
        out["cap_warned"] = False
    return out


def _primary(battery_params: dict | list[dict]) -> dict | None:
    if isinstance(battery_params, list):
        return battery_params[0] if battery_params else None
    return battery_params


def _device_pct(
    entry: dict[str, Any], battery_id: str, telemetry: dict[str, Any] | None, now: datetime
) -> float | None:
    from settings.ess_limits_resolve import _telemetry_soc_percent, telemetry_for_ess

    last = entry.get("last_written_pct")
    written_at = entry.get("last_written_at")
    if last is None:
        return None
    if not written_at:
        return float(last)
    read_back = _telemetry_soc_percent(telemetry_for_ess(telemetry, battery_id), "get_ess_soc_min")
    if read_back is None:
        entry.pop("device_read_pct", None)
        entry.pop("device_read_at", None)
        return float(last)
    entry["device_read_pct"] = float(read_back)
    entry["device_read_at"] = now.isoformat(timespec="seconds")
    if abs(read_back - float(last)) <= READ_BACK_TOLERANCE_PCT + 1e-9:
        entry["read_back_warned_pct"] = None
        return float(last)
    age_s = (now - datetime.fromisoformat(str(written_at))).total_seconds()
    if age_s < READ_BACK_CONFIRM_S:
        return float(read_back)
    if entry.get("read_back_warned_pct") != float(last):
        entry["read_back_warned_pct"] = float(last)
        logger.warning(
            "set_ess_min_soc ess.%s: Gerät meldet Min-SoC %.1f %%, geschrieben %.1f %% "
            "(Wert nicht übernommen? Gerätebereich / Hub prüfen) — Earnie plant mit %.1f %% und "
            "hält den Rest der Reserve per Entladesperre / Entladegrenze",
            battery_id,
            read_back,
            float(last),
            read_back,
        )
    return float(read_back)


def plan_cycle(
    battery_params: dict | list[dict],
    reserves: list[dict[str, Any]],
    soc_reading: float,
    *,
    telemetry: dict[str, Any] | None = None,
    startup: bool = False,
    now: datetime | None = None,
) -> MinSocCycle | None:
    """This cycle's write decision; None when inactive, read-only or, at startup, on a changed reserve state."""
    cycle = _plan_cycle(
        battery_params, reserves, soc_reading, telemetry=telemetry, startup=startup, now=now
    )
    if cycle is None:
        forget_decided()
    return cycle


def _plan_cycle(
    battery_params: dict | list[dict],
    reserves: list[dict[str, Any]],
    soc_reading: float,
    *,
    telemetry: dict[str, Any] | None,
    startup: bool,
    now: datetime | None,
) -> MinSocCycle | None:
    from house_config.battery_control import (
        BATTERY_CONTROL_READ_ONLY,
        control_from_battery_params,
    )
    from optimizer.ess_min_soc import base_min_soc, change_reason, compute_target, decide_write
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    if not channel_binding():
        return None
    bat = _primary(battery_params)
    if bat is None or control_from_battery_params(bat) == BATTERY_CONTROL_READ_ONLY:
        return None
    battery_id = str(bat.get("id") or "").strip()
    if not battery_id:
        raise ValueError("set_ess_min_soc: Hausbatterie ohne id")
    moment = now or datetime.now(timezone.utc)
    today = local_today(moment)
    entry = _rolled(load_min_soc_entry(battery_id), today)
    device_pct = _device_pct(entry, battery_id, telemetry, moment)
    target = compute_target(
        base_min_soc=base_min_soc(bat),
        max_soc=float(bat["max_soc"]),
        capacity_kwh=float(bat["battery_capacity_kwh"]),
        reserves=reserves,
        soc_reading=float(soc_reading),
        hold_kwh=entry.get("hold_kwh") or {},
    )
    previous_states = entry.get("reserve_states") or {}
    step_reason = change_reason(previous_states, target)
    stale = [
        ps_id
        for ps_id, state in target.reserve_states.items()
        if previous_states.get(ps_id) not in (None, state)
    ]
    if startup and stale:
        logger.info(
            "set_ess_min_soc: beim Start %s seit dem letzten Lauf — der erste Zyklus entscheidet "
            "nach dem Abgleich der Gerätesignale",
            step_reason,
        )
        return None
    decision = decide_write(
        target_pct=target.pct,
        last_pct=entry.get("last_written_pct"),
        step_reason=step_reason,
        writes_today=len(entry.get("writes") or []),
        cap=max_writes_per_day(),
        startup=startup,
        target=target,
        device_pct=device_pct,
    )
    if decision.blocked_by_cap:
        _warn_cap(entry, battery_id, decision)
    return MinSocCycle(battery_id=battery_id, decision=decision, entry=entry, today=today)


def _warn_cap(entry: dict[str, Any], battery_id: str, decision: Any) -> None:
    held = decision.last_pct
    direction = (
        "Reserve über dem Geräte-Min-SoC per Entladesperre / Entladegrenze gehalten"
        if held is not None and decision.target_pct > held
        else "Freigabe nicht möglich, das Gerät hält den höheren Wert"
    )
    message = (
        "set_ess_min_soc ess.%s: Tageslimit %d/%d erreicht — Gerät hält %s %%, Ziel %.1f %% "
        "(%s); nächste Schreibung ab 00:00"
    )
    args = (
        battery_id,
        decision.writes_today,
        decision.cap,
        "?" if held is None else f"{held:.1f}",
        decision.target_pct,
        direction,
    )
    if entry.get("cap_warned"):
        logger.info(message, *args)
        return
    entry["cap_warned"] = True
    logger.warning(message, *args)


def finish_cycle(
    cycle: MinSocCycle,
    *,
    success: bool | None,
    now: datetime | None = None,
) -> None:
    """Persist the cycle result; ``success`` None = nothing written."""
    from runtime_store.ess_min_soc_state import save_min_soc_entry

    decision = cycle.decision
    target = decision.target
    entry = dict(cycle.entry)
    moment = now or datetime.now(timezone.utc)
    entry["hold_kwh"] = dict(target.hold_kwh)
    if success is not None:
        writes = list(entry.get("writes") or [])
        writes.append(
            {
                "at": moment.isoformat(timespec="seconds"),
                "pct": decision.target_pct,
                "reason": decision.reason,
                "success": bool(success),
            }
        )
        entry["writes"] = writes
        if success:
            entry["last_written_pct"] = decision.target_pct
            entry["last_written_at"] = moment.isoformat(timespec="seconds")
            entry["reserve_states"] = dict(target.reserve_states)
        logger.info(
            "set_ess_min_soc ess.%s: %s %% → %.1f %% (%s), %s, Schreibung %d/%d heute",
            cycle.battery_id,
            "—" if decision.last_pct is None else f"{decision.last_pct:.1f}",
            decision.target_pct,
            decision.reason,
            "ok" if success else "FEHLGESCHLAGEN",
            len(writes),
            decision.cap,
        )
        if not success:
            logger.warning(
                "set_ess_min_soc ess.%s: Schreiben fehlgeschlagen, nächster Versuch im "
                "nächsten Zyklus (zählt gegen das Tageslimit)",
                cycle.battery_id,
            )
    elif not decision.blocked_by_cap:
        entry["reserve_states"] = dict(target.reserve_states)
    global _state_failure
    try:
        save_min_soc_entry(cycle.battery_id, entry)
    except (OSError, ValueError) as exc:
        _state_failure = f"{type(exc).__name__}: {exc}"
        logger.exception(
            "set_ess_min_soc ess.%s: Zustand nicht gespeichert — Kanal bis zum Neustart aus",
            cycle.battery_id,
        )
    _note_repeated(cycle, success)


def _note_repeated(cycle: MinSocCycle, success: bool | None) -> None:
    decision = cycle.decision
    if success is None and decision.last_pct is not None:
        align_ledger(cycle.battery_id, decision.last_pct)
    if success is False or decision.blocked_by_cap:
        forget_decided()
    else:
        note_decided(cycle.battery_id, decision.target_pct if success else decision.last_pct)


def publish_loxone(cycle: MinSocCycle) -> list[dict[str, Any]]:
    """Publish the decided value to status.json; returns trace rows, empty without write or on error."""
    try:
        return _publish_loxone(cycle)
    except Exception:
        logger.exception(
            "set_ess_min_soc ess.%s: Loxone-Schreiben fehlgeschlagen — die übrigen Sollwerte "
            "gehen weiter raus",
            cycle.battery_id,
        )
        return []


def _publish_loxone(cycle: MinSocCycle) -> list[dict[str, Any]]:
    from ehal.ess_fields import ess_field
    from integrations.loxone_writes import _publish_setpoint_traced

    pct = cycle.write_pct
    if pct is None:
        finish_cycle(cycle, success=None)
        return []
    field = ess_field(cycle.battery_id, KIND)
    record = _publish_setpoint_traced(field, float(pct), io_name=field)
    finish_cycle(cycle, success=bool(record.success))
    return [record.to_dict()]


def finish_from_ha_records(cycle: MinSocCycle, records: list[dict[str, Any]]) -> None:
    """Take the HA write result from the ESS trace rows and persist it; errors are only logged."""
    try:
        _finish_from_ha_records(cycle, records)
    except Exception:
        logger.exception(
            "set_ess_min_soc ess.%s: HA-Ergebnis nicht verarbeitet — die übrigen Sollwerte "
            "gehen weiter raus",
            cycle.battery_id,
        )


def _finish_from_ha_records(cycle: MinSocCycle, records: list[dict[str, Any]]) -> None:
    if cycle.write_pct is None:
        finish_cycle(cycle, success=None)
        return
    rows = [r for r in records if str(r.get("field") or "") == KIND]
    if not rows:
        forget_decided()
        logger.error(
            "set_ess_min_soc ess.%s: Wert %.1f %% entschieden, aber nicht im HA-Sollwertdokument "
            "gesendet — nicht gezählt, der nächste Zyklus entscheidet neu",
            cycle.battery_id,
            float(cycle.write_pct),
        )
        return
    finish_cycle(cycle, success=bool(rows[-1].get("success")))


def status_text(battery_id: str | None = None) -> str | None:
    """Live page line with held value and today's writes; None when inactive."""
    from house_config.ess_bindings import primary_battery
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    if not channel_binding():
        return None
    bid = battery_id
    if bid is None:
        bat = primary_battery()
        bid = str((bat or {}).get("id") or "").strip()
    if not bid:
        return None
    entry = load_min_soc_entry(bid)
    today = local_today()
    writes = (entry.get("writes") or []) if entry.get("day") == today else []
    return (
        f"Geräte-Min-SoC (set_ess_min_soc) ess.{bid}: {_written_and_device(entry)}; "
        f"Schreibvorgänge heute {len(writes)} / {max_writes_per_day()}"
    )


def _local_hhmm(iso: str) -> str:
    from zoneinfo import ZoneInfo

    moment = datetime.fromisoformat(str(iso))
    return moment.astimezone(ZoneInfo(live.config.get_planning_timezone())).strftime("%H:%M")


def _written_and_device(entry: dict[str, Any]) -> str:
    last = entry.get("last_written_pct")
    if last is None:
        return "noch nicht geschrieben"
    text = f"Sollwert {float(last):.1f} %"
    if entry.get("last_written_at"):
        text += f", zuletzt geschrieben {_local_hhmm(entry['last_written_at'])}"
    device = entry.get("device_read_pct")
    if device is None:
        return text + " · Gerät meldet keinen Wert (get_ess_soc_min)"
    read_at, written_at = entry.get("device_read_at"), entry.get("last_written_at")
    age_s = None
    if written_at and read_at:
        age_s = (
            datetime.fromisoformat(str(read_at)) - datetime.fromisoformat(str(written_at))
        ).total_seconds()
    if written_at and (age_s is None or age_s <= 0):
        return text + " · Gerät: noch keine Rückmeldung zum neuen Wert"
    text += f" · Gerät meldet {float(device):.1f} %"
    if abs(float(device) - float(last)) > READ_BACK_TOLERANCE_PCT + 1e-9:
        if age_s is not None and age_s < READ_BACK_CONFIRM_S:
            text += (
                f" — neuer Wert noch nicht übernommen (Übernahme bis "
                f"{READ_BACK_CONFIRM_S / 60:.0f} min normal); Earnie hält die Reserve per "
                "Entladesperre / Entladegrenze"
            )
        else:
            text += (
                " — nicht übernommen; Earnie hält die Reserve per Entladesperre / Entladegrenze"
            )
    return text


def held_device_min_soc_pct(battery_id: str | None = None) -> float | None:
    """Minimum SoC [%] the primary battery's device holds; None when inactive or never written."""
    from house_config.ess_bindings import primary_battery
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    if not channel_binding():
        return None
    bid = battery_id
    if bid is None:
        bid = str((primary_battery() or {}).get("id") or "").strip()
    if not bid:
        return None
    entry = load_min_soc_entry(bid)
    last = entry.get("last_written_pct")
    if last is None:
        return None
    read, read_at, written_at = (
        entry.get("device_read_pct"),
        entry.get("device_read_at"),
        entry.get("last_written_at"),
    )
    if read is not None and read_at and written_at and (
        datetime.fromisoformat(str(read_at)) >= datetime.fromisoformat(str(written_at))
    ):
        return float(read)
    return float(last)


def min_soc_hold_note(battery_id: str | None = None) -> str | None:
    """Write table text for a run without a write; None when inactive or never written."""
    from house_config.ess_bindings import primary_battery
    from runtime_store.ess_min_soc_state import load_min_soc_entry

    if not channel_binding():
        return None
    bid = battery_id
    if bid is None:
        bid = str((primary_battery() or {}).get("id") or "").strip()
    if not bid:
        return None
    entry = load_min_soc_entry(bid)
    if entry.get("last_written_pct") is None:
        return None
    return (
        "Kein Schreiben nötig (nur bei Änderung, Flash-Schutz) — "
        + _written_and_device(entry)
    )


def plan_startup_cycle() -> MinSocCycle | None:
    """Write decision at startup; None when inactive or no SoC is readable."""
    from optimizer.absent_mode import resolve_absent_status
    from optimizer.powerstation_live import (
        load_active_reserves,
        without_absent_virtual_reserves,
    )

    if not channel_binding():
        return None
    soc = live.read_ess_soc()
    if soc is None:
        logger.warning(
            "set_ess_min_soc: beim Start kein SoC lesbar — der erste Zyklus entscheidet den Wert"
        )
        return None
    reserves = without_absent_virtual_reserves(
        load_active_reserves(),
        absent_active=bool(resolve_absent_status()["effective"]),
    )
    return plan_cycle(
        live.config.get_battery_params(), reserves, float(soc), startup=True
    )


def plan_startup_cycle_logged() -> MinSocCycle | None:
    """``plan_startup_cycle`` for the startup push: a failure is logged, the push goes on."""
    try:
        return plan_startup_cycle()
    except Exception:
        logger.exception(
            "Startup: set_ess_min_soc nicht entschieden — das Gerät behält seinen letzten Wert, "
            "der erste Zyklus versucht es erneut."
        )
        return None
