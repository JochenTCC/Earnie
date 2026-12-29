"""EV charger and HA flex enable writes."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from ehal import EHAL_SCHEMA_VERSION, EhalWriteError
from integrations.ehal_live_ref import live

logger = logging.getLogger("integrations.ehal_live")


def write_flex_enables_for_ha(
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict] | None = None,
    consumer_pv_follow: dict[str, int] | None = None,
    *,
    heat_storage_targets: dict[str, float] | None = None,
    heat_forced_charge: frozenset[str] | None = None,
    room_offsets: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Publish flex ``set_enable`` and heat pump setpoints for HA; returns trace rows."""
    records = live.write_flexible_consumer_enables(
        consumer_powers,
        charging_contexts,
        consumer_pv_follow,
        heat_storage_targets=heat_storage_targets,
        heat_forced_charge=heat_forced_charge,
        room_offsets=room_offsets,
    )
    link_error = _undelivered_reason(records)
    mqtt = live.is_mqtt_backend()
    return [
        {
            "field": (record.qualified_id if mqtt else "") or record.io_name,
            "value": record.value,
            "success": record.success and link_error is None,
            "written_at": record.written_at,
            "message": link_error or ("" if record.success else "EHAL publish rejected"),
        }
        for record in records
    ]


def _undelivered_reason(records: list) -> str | None:
    from integrations.ehal_transport import setpoint_link_error

    return setpoint_link_error() if records and live.is_mqtt_backend() else None


def flex_write_error(
    records: list[dict[str, Any]], earlier: tuple[EhalWriteError | None, ...] = ()
) -> EhalWriteError | None:
    """MQTT: write error of undelivered flex setpoints, with the fields of ``earlier`` errors; else None."""
    from ehal import validate_write_error
    from ehal.qualified_ids import field_kind
    from runtime_store.shadow.mode import is_shadow_mode

    failed = [row for row in records if not row["success"]]
    if not failed or not live.is_mqtt_backend() or is_shadow_mode():
        return None
    fields = {field_kind(str(row["field"])) for row in failed}
    fields.update(name for error in earlier if error for name in error["failed_fields"])
    error = validate_write_error(
        {
            "schema_version": EHAL_SCHEMA_VERSION,
            "ts": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "adapter_id": live.get_network_adapter().cfg.adapter_id,
            "failed_fields": sorted(fields),
            "message": failed[0]["message"],
            "retryable": True,
        }
    )
    live.persist_write_error(error)
    return error


def write_evcs_max_current_from_consumers(
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict] | None = None,
    consumer_pv_follow: dict[str, int] | None = None,
) -> tuple[EhalWriteError | None, list[dict[str, Any]]]:
    """Write current [A] (HA, MQTT: also mode) per EV/wallbox pair; (error or None, rows)."""
    from ehal.qualified_ids import charger_id_of_ev, qualified_charger_id

    consumers = live.live_ev_consumers()
    if not consumers:
        logger.info("EHAL: no EV consumer configured — skip EVCS write")
        return None, []
    adapter = live.get_network_adapter()
    if not adapter.capabilities()["supports_evcs_current"]:
        logger.info("EHAL: supports_evcs_current=false — skip EVCS write")
        return None, []
    first_error: EhalWriteError | None = None
    records: list[dict[str, Any]] = []
    for consumer in consumers:
        charger_id = charger_id_of_ev(consumer)
        error, written, ts = live._write_one_charger(
            adapter, consumer, charger_id, consumer_powers, charging_contexts, consumer_pv_follow
        )
        if error is not None:
            live.persist_write_error(error)
            first_error = first_error or error
        rows = live.build_ehal_write_records(
            written,
            written_at=ts,
            error=error,
            skipped=live._last_skipped(adapter),
            unconfigured=live._last_unconfigured(adapter),
        )
        for row in rows:
            row["field"] = qualified_charger_id(charger_id, row["field"])
        records.extend(rows)
    return first_error, records


def live_ev_consumers() -> list[dict]:
    """Live EV consumers paired with their wallbox, without unassigned pool EVs."""
    from house_config.wallboxes import is_pool_ev

    return [
        c
        for c in live.config.get_flexible_consumers()
        if c.get("type") == "ev" and not is_pool_ev(c)
    ]


def live_charger_consumers() -> list[dict]:
    """Every addressed charger: fixed pairs and all wallboxes open to dynamic EVs."""
    from house_config.wallboxes import is_dynamic_ev
    from integrations.ev_assignment_live import dynamic_charger_consumers

    fixed = [c for c in live.live_ev_consumers() if not is_dynamic_ev(c)]
    return fixed + dynamic_charger_consumers()


def _write_one_charger(
    adapter: Any,
    consumer: dict,
    charger_id: str,
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict] | None,
    consumer_pv_follow: dict[str, int] | None,
) -> tuple[EhalWriteError | None, dict[str, Any], str]:
    from integrations.loxone_writes import _effective_consumer_power_kw
    from optimizer.consumer_power import loxone_control_outputs

    cid = consumer["id"]
    contexts = charging_contexts or {}
    ctx = contexts.get(cid)
    planned_kw = _effective_consumer_power_kw(consumer_powers, contexts, cid)
    plan_pv = int((consumer_pv_follow or {}).get(cid, 0) or 0)
    immediate = bool((ctx or {}).get("skip_loxone_output"))
    if immediate:
        reported_kw = live.resolve_consumer_nominal_power_kw(consumer)
        setpoint_kw, pv_out = min(float(consumer["nominal_power_kw"]), reported_kw), 0
    else:
        setpoint_kw, pv_out = loxone_control_outputs(consumer, planned_kw, plan_pv)
    voltage_v, phases = live.ev_nominal_power_conversion(consumer)
    amps_out = round(live.kw_to_ampere(setpoint_kw, voltage_v=voltage_v, phases=phases), 3)
    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    written: dict[str, Any] = {"set_evcs_max_current": amps_out}
    if live.is_ehal_push_backend():
        written["set_evcs_mode"] = live._evcs_mode_for_cycle(pv_out, amps_out, immediate)
    setpoint = {
        "schema_version": EHAL_SCHEMA_VERSION,
        "ts": ts,
        "adapter_id": adapter.cfg.adapter_id,
        **written,
    }
    error = adapter.write_evcs_setpoints(
        charger_id, setpoint, voltage_v=voltage_v, phases=phases
    )
    return error, written, ts


def _evcs_mode_for_cycle(pv_follow_out: int, amps: float, immediate: bool) -> str:
    from optimizer.consumer_power import set_evcs_mode_for_plan

    return set_evcs_mode_for_plan(
        pv_follow=int(pv_follow_out), immediate=immediate, charging=amps > 1e-6
    )
