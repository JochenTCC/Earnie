"""Loxone write helpers: setpoints, ESS, flexible consumer outputs.

Import facade of ``loxone_ess_setpoints`` and ``loxone_flex_outputs``. Patch points here:
``_publish_setpoint_traced``, ``send_huawei_modbus_states``, ``send_flexible_consumer_states``,
``send_flexible_consumer_enables``, ``build_sent_loxone_snapshot``, ``write_inv_ac_power_limits``,
``map_ess_setpoints``, ``ess_target_soc_percent``, ``_effective_consumer_power_kw``,
``ess_c1_kind_values``, ``_ess_battery_params``, ``_ess_c1_exchange_field``,
``_export_cap_marker_and_value``, ``_write_flexible_consumer_output``; calls within a sibling:
patch the sibling.
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

import config
from integrations.loxone_comm_trace import LoxoneWriteRecord
from settings.ehal_marker_resolve import (
    marker_flex_enable,
    marker_set_evcs_max_current,
    marker_set_evcs_mode,
    marker_set_room_offset,
    marker_set_sg_ready_state,
    marker_set_store_target,
)
from settings.ev_power import ev_nominal_power_conversion, kw_to_ampere  # noqa: F401
from settings.flexible_consumers import runtime_consumer_id  # noqa: F401

logger = logging.getLogger(__name__)

from integrations.loxone_ess_setpoints import (  # noqa: E402,F401  (re-exports)
    TARGET_SOC_POWER_SHARE,
    TARGET_SOC_REPORT_STEP_PCT,
    _OMIT_EXPORT_CAP,
    _battery_max_powers_kw,
    _ess_battery_params,
    _ess_c1_exchange_field,
    _export_cap_marker_and_value,
    ess_c1_kind_values,
    ess_target_soc_buffer_percent,
    ess_target_soc_percent,
    map_ess_setpoints,
)
from integrations.loxone_flex_outputs import (  # noqa: E402,F401  (re-exports)
    _EVCS_MODE_VALUES,
    _append_evcs_mode_writes,
    _effective_consumer_power_kw,
    _enable_output_values,
    _evcs_current_output_values,
    _flexible_consumer_output_values,
    _immediate_skip_output_values,
    _sg_ready_state_output_values,
    _skip_flexible_consumer_output,
    _store_target_output_values,
    flex_consumer_enable_value,
    flex_consumer_power_setpoint_kw,
    flex_consumer_setpoint_amps,
)


def resolve_consumer_nominal_power_kw(consumer: dict) -> float:
    from integrations.loxone_live_power import resolve_consumer_nominal_power_kw as _impl

    return _impl(consumer)


def _publish_setpoint_traced(
    qualified_id: str,
    value: float,
    *,
    io_name: str = "",
) -> LoxoneWriteRecord:
    from integrations.ehal_write import write_field
    from runtime_store.shadow.hooks import block_write_if_shadow

    written_at = datetime.now().isoformat(timespec="seconds")
    qid = str(qualified_id or "").strip()
    display = str(io_name or qid or "").strip()
    if not qid:
        return LoxoneWriteRecord(
            io_name=display, value=float(value), success=False, written_at=written_at,
            qualified_id=qid,
        )

    if block_write_if_shadow(
        backend="loxone",
        target=display or qid,
        value=float(value),
        source="loxone_writes",
    ):
        return LoxoneWriteRecord(
            io_name=display, value=float(value), success=False, written_at=written_at,
            qualified_id=qid,
        )

    pub = write_field(qid, float(value))
    if pub.published:
        print(f"   ↳ EHAL publish: {qid} = {value}")
    return LoxoneWriteRecord(
        io_name=display,
        value=float(value),
        success=bool(pub.published),
        written_at=written_at,
        qualified_id=qid,
    )


def _flex_output_marker_kinds(consumer: dict) -> tuple[tuple[str, str], ...]:
    return (
        (marker_set_evcs_max_current(consumer), "set_evcs_max_current"),
        (marker_set_evcs_mode(consumer), "set_evcs_mode"),
        (marker_flex_enable(consumer), "set_enable"),
        (marker_set_sg_ready_state(consumer), "set_sg_ready_state"),
        (marker_set_store_target(consumer), "set_temperature_heat_storage_target"),
        (marker_set_room_offset(consumer), "set_temperature_room_offset"),
    )


def _flex_output_kind(name: str, marker_kinds: tuple[tuple[str, str], ...]) -> str:
    for marker, kind in marker_kinds:
        if marker and name == marker:
            return kind
    return ""


def _publish_flexible_consumer_outputs(
    consumer: dict,
    values: dict[str, float],
    *,
    kinds: frozenset[str] | None = None,
) -> list[LoxoneWriteRecord]:
    from ehal.qualified_ids import qualified_consumer_id
    from integrations.ehal_debug_mapping import _consumer_type_for_qualified_id

    records: list[LoxoneWriteRecord] = []
    cid = str(consumer.get("id") or "").strip()
    if not cid or not values:
        return records
    ctype = _consumer_type_for_qualified_id(consumer)
    marker_kinds = _flex_output_marker_kinds(consumer)
    for io_name, value in values.items():
        name = str(io_name or "").strip()
        kind = _flex_output_kind(name, marker_kinds) if name else ""
        if not kind:
            continue
        if kinds is not None and kind not in kinds:
            continue
        qid = qualified_consumer_id(cid, ctype, kind)
        records.append(
            _publish_setpoint_traced(qid, float(value), io_name=name)
        )
    return records


def _write_flexible_consumer_output(
    consumer: dict,
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict],
    snapshot: dict[str, float] | None,
    consumer_pv_follow: dict[str, int] | None = None,
    *,
    send: bool,
    publish_kinds: frozenset[str] | None = None,
    heat_storage_targets: dict[str, float] | None = None,
    heat_forced_charge: frozenset[str] | None = None,
    room_offsets: dict[str, float] | None = None,
) -> list[LoxoneWriteRecord]:
    values = _flexible_consumer_output_values(
        consumer,
        consumer_powers,
        charging_contexts,
        consumer_pv_follow,
        heat_storage_targets=heat_storage_targets,
        heat_forced_charge=heat_forced_charge,
        room_offsets=room_offsets,
    )
    records: list[LoxoneWriteRecord] = []
    if send:
        records.extend(
            _publish_flexible_consumer_outputs(consumer, values, kinds=publish_kinds)
        )
    if snapshot is not None:
        snapshot.update(values)
    return records


def _ess_snapshot_send_value(kind: str, value: float | None) -> float | None:
    if value is not None:
        return float(value)
    if kind == "set_ess_active_power":
        return 0.0
    return None


def build_sent_loxone_snapshot(
    mode: int,
    target_power_kw: float,
    target_soc: float,
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict] | None,
    consumer_pv_follow: dict[str, int] | None = None,
    *,
    export_cap_kw: float | None | object = _OMIT_EXPORT_CAP,
    automatik_discharge_cap_kw: float | None = None,
    battery_params: dict | None = None,
) -> dict[str, float]:
    """Alle Steuerwerte dieses Zyklus als ``{Merkername oder ID: Zahl}``, ohne zu senden."""
    battery_params = _ess_battery_params(battery_params, config)
    contexts = charging_contexts or {}
    snapshot: dict[str, float] = {}

    from house_config.ess_bindings import resolve_primary_ess_binding
    from integrations.ehal_debug_mapping import has_mappable_live_batteries

    has_batteries = bool(has_mappable_live_batteries())
    kind_values = ess_c1_kind_values(
        mode,
        target_power_kw,
        target_soc,
        battery_params,
        automatik_discharge_cap_kw=automatik_discharge_cap_kw,
    )
    for kind, value in kind_values:
        wired = resolve_primary_ess_binding(kind)
        send_value = _ess_snapshot_send_value(kind, value) if wired else None
        if send_value is None:
            continue
        key = _ess_c1_exchange_field(
            kind, wired, {}, has_batteries=has_batteries
        ) or wired
        snapshot[key] = send_value

    if kind_values and export_cap_kw is not _OMIT_EXPORT_CAP:
        export = _export_cap_marker_and_value(export_cap_kw)
        if export is not None:
            snapshot[export[0]] = export[1]

    for consumer in config.get_flexible_consumers(optimizer_only=True):
        _write_flexible_consumer_output(
            consumer, consumer_powers, contexts, snapshot, consumer_pv_follow, send=False
        )

    return snapshot


def send_huawei_modbus_states(
    mode: int,
    target_power_kw: float,
    target_soc: float,
    *,
    export_cap_kw: float | None | object = _OMIT_EXPORT_CAP,
    automatik_discharge_cap_kw: float | None = None,
    battery_params: dict | None = None,
) -> list[LoxoneWriteRecord]:
    """Schreibt die ESS-Steuerwerte und gibt die Schreib-Records zurück; [] bei read-only."""
    from integrations import loxone_client as lc

    battery_params = _ess_battery_params(battery_params, lc.config)
    kind_values = ess_c1_kind_values(
        mode,
        target_power_kw,
        target_soc,
        battery_params,
        automatik_discharge_cap_kw=automatik_discharge_cap_kw,
    )
    if not kind_values:
        return []

    sent = dict(kind_values)
    logger.info(
        "Sending ESS C1 Mapping -> Soll: %s kW, Ladegrenze: %s kW, "
        "Entladegrenze: %s kW, set_ess_mode/Cmd: %s, Ziel-SoC: %s %%",
        sent["set_ess_active_power"],
        sent["set_ess_charge_power_limit"],
        sent["set_ess_discharge_power_limit"],
        sent["set_ess_mode"],
        sent["set_ess_target_soc"],
    )

    records = _publish_ess_c1_setpoints(kind_values)
    if export_cap_kw is not _OMIT_EXPORT_CAP:
        from ehal.qualified_ids import qualified_plant_id

        export = _export_cap_marker_and_value(export_cap_kw)
        if export is not None:
            records.append(
                _publish_setpoint_traced(
                    qualified_plant_id("set_grid_export_power_limit"),
                    export[1],
                    io_name=export[0],
                )
            )
    return records


def _publish_ess_c1_setpoints(
    kind_values: tuple[tuple[str, float | None], ...],
) -> list[LoxoneWriteRecord]:
    from house_config.ess_bindings import resolve_primary_ess_binding
    from integrations.ehal_debug_mapping import (
        build_loxone_setpoint_io_index,
        has_mappable_live_batteries,
    )

    records: list[LoxoneWriteRecord] = []
    io_to_field = build_loxone_setpoint_io_index()
    has_batteries = bool(has_mappable_live_batteries())
    active_wired = resolve_primary_ess_binding("set_ess_active_power")

    for kind, value in kind_values:
        wired = resolve_primary_ess_binding(kind)
        if not wired:
            continue
        if value is None:
            if kind != "set_ess_active_power" or not active_wired:
                continue
            send_value = 0.0
        else:
            send_value = float(value)
        field = _ess_c1_exchange_field(
            kind, wired, io_to_field, has_batteries=has_batteries
        )
        if not field:
            logger.warning(
                "ESS C1: no EHAL field for binding %s — skip publish", wired
            )
            continue
        records.append(_publish_setpoint_traced(field, send_value, io_name=field))
    return records


def write_inv_ac_power_limits(fields_w: dict[str, float]) -> list[LoxoneWriteRecord]:
    """Publish ``inv.{id}.set_inv_ac_power_limit`` [EHAL W → Loxone kW]; returns the write records."""
    from ehal.field_registry import require_loxone_write
    from ehal.inverter_fields import inv_field_kind

    records: list[LoxoneWriteRecord] = []
    for qualified_id, value_w in (fields_w or {}).items():
        qid = str(qualified_id or "").strip()
        if not qid or inv_field_kind(qid) != "set_inv_ac_power_limit":
            continue
        hub_kw = float(require_loxone_write("set_inv_ac_power_limit", float(value_w)))
        records.append(_publish_setpoint_traced(qid, hub_kw, io_name=qid))
    return records


def send_flexible_consumer_states(
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict] | None = None,
    consumer_pv_follow: dict[str, int] | None = None,
    *,
    heat_storage_targets: dict[str, float] | None = None,
    heat_forced_charge: frozenset[str] | None = None,
    room_offsets: dict[str, float] | None = None,
) -> list[LoxoneWriteRecord]:
    """Sendet Freigabe (0/1), Strom [A], Modus und Wärme-Sollwerte; gibt die Schreib-Records zurück."""
    contexts = charging_contexts or {}
    records: list[LoxoneWriteRecord] = []
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        records.extend(
            _write_flexible_consumer_output(
                consumer,
                consumer_powers,
                contexts,
                None,
                consumer_pv_follow,
                send=True,
                heat_storage_targets=heat_storage_targets,
                heat_forced_charge=heat_forced_charge,
                room_offsets=room_offsets,
            )
        )
    return records


def send_flexible_consumer_enables(
    consumer_powers: dict[str, float],
    charging_contexts: dict[str, dict] | None = None,
    consumer_pv_follow: dict[str, int] | None = None,
    *,
    heat_storage_targets: dict[str, float] | None = None,
    heat_forced_charge: frozenset[str] | None = None,
    room_offsets: dict[str, float] | None = None,
) -> list[LoxoneWriteRecord]:
    """Publish only enables, SG-ready state and heat targets of flex consumers (no EV current)."""
    contexts = charging_contexts or {}
    records: list[LoxoneWriteRecord] = []
    for consumer in config.get_flexible_consumers(optimizer_only=True):
        records.extend(
            _write_flexible_consumer_output(
                consumer,
                consumer_powers,
                contexts,
                None,
                consumer_pv_follow,
                send=True,
                publish_kinds=frozenset(
                    {
                        "set_enable",
                        "set_sg_ready_state",
                        "set_temperature_heat_storage_target",
                        "set_temperature_room_offset",
                    }
                ),
                heat_storage_targets=heat_storage_targets,
                heat_forced_charge=heat_forced_charge,
                room_offsets=room_offsets,
            )
        )
    return records
