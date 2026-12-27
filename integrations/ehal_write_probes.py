"""Probe selection, clamping and write dispatch of the EHAL write test."""
from __future__ import annotations

from integrations.ehal_write_test_ref import live

from datetime import datetime, timezone
from typing import Any
from ehal import EHAL_SCHEMA_VERSION, EhalWriteError
from integrations.ehal_debug_mapping import (
    PLANT_LIVE_WRITE_FIELDS,
    ha_setpoint_mapping,
    loxone_write_field_to_io,
)
from integrations.ehal_write_test_bounds import (
    FORCE_ESS_ACTIVE_POWER,
    LOXONE_KW_WRITE_FIELDS,
    SAFE_PROBE_FIELDS,
    WriteTestClampError,
    canonical_probe_field,
    clamp_probe_value,
    probe_kind,
)
from integrations.ehal_write_test_soft_fields import heat_setpoint_kind


class WriteTestBatchError(ValueError):
    """The probe batch is invalid (unknown charger, unbound flex field)."""


def _openems_mapped_targets() -> dict[str, str]:
    from ehal.qualified_ids import qualified_charger_id

    adapter = live.ehal_live.get_openems_adapter()
    caps = adapter.capabilities()
    out: dict[str, str] = {}
    if caps.get("supports_ess_write"):
        for field in PLANT_LIVE_WRITE_FIELDS:
            out[field] = f"openems:{field}"
    for charger_id, component, channel in adapter.cfg.evcs_channels:
        out[qualified_charger_id(charger_id, "set_evcs_max_current")] = (
            f"openems:{component}/{channel}"
        )
    return out


def _ha_mapped_targets() -> dict[str, str]:
    from integrations.ehal_debug_mapping import expected_live_write_fields

    adapter = live.ehal_live.get_push_adapter()
    entities = dict(adapter.cfg.entities)
    flat = ha_setpoint_mapping(entities)
    out: dict[str, str] = dict(flat)
    for field in expected_live_write_fields(network_backend=False):
        addr = str(entities.get(field) or "").strip()
        if addr:
            out[field] = addr
    for qid in adapter.cfg.setpoint_qids.values():
        out.setdefault(qid, qid)
    return out


def _loxone_mapped_targets() -> dict[str, str]:
    raw = loxone_write_field_to_io()
    out: dict[str, str] = {}
    for field, io_name in raw.items():
        name = str(field or "").strip()
        marker = str(io_name or "").strip()
        if name and marker and name not in out:
            out[name] = marker
    return out


def allowed_probe_fields(*, force_ess_active: bool = False) -> list[str]:
    """All mapped Live write fields; ``force_ess_active`` is ignored."""
    del force_ess_active
    from integrations.ehal_debug_mapping import expected_live_write_fields

    mapped = live.mapped_write_targets()
    network = bool(live.ehal_live.is_ehal_network_backend())
    ordered = expected_live_write_fields(network_backend=network)
    fields: list[str] = []
    seen: set[str] = set()
    for field in ordered:
        if field not in mapped or field in seen:
            continue
        seen.add(field)
        fields.append(field)
    for field in sorted(mapped):
        if field in seen:
            continue
        kind = probe_kind(field)
        if kind.startswith("set_") or kind in SAFE_PROBE_FIELDS or kind == "set_enable":
            seen.add(field)
            fields.append(field)
    return fields


def default_ev_nominal_a() -> float | None:
    """Nominal current [A] of the first EV consumer with a power rating, else None."""
    from integrations.ehal_debug_mapping import _all_live_consumers, _consumer_is_ev
    from settings.ev_power import ev_nominal_power_conversion, kw_to_ampere

    for consumer in _all_live_consumers():
        if not _consumer_is_ev(consumer):
            continue
        try:
            voltage_v, phases = ev_nominal_power_conversion(consumer)
            nom_kw = float(consumer.get("nominal_power_kw") or 0.0)
            if nom_kw <= 0:
                continue
            return float(kw_to_ampere(nom_kw, voltage_v=voltage_v, phases=phases))
        except (TypeError, ValueError, KeyError):
            continue
    return None


def _is_consumer_setpoint(name: str) -> bool:
    from ehal.flex_fields import flex_field_kind

    return bool(flex_field_kind(name) or heat_setpoint_kind(name))


def build_probe_setpoint(field: str, value: Any, *, adapter_id: str) -> dict[str, Any]:
    return build_probes_setpoint({field: value}, adapter_id=adapter_id)


def build_probes_setpoint(
    values: dict[str, Any], *, adapter_id: str
) -> dict[str, Any]:
    """Setpoint document of the values, without per-battery, flex and heat pump fields."""
    from ehal.ess_fields import is_ess_entity_scoped_field

    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    doc: dict[str, Any] = {
        "schema_version": EHAL_SCHEMA_VERSION,
        "ts": ts,
        "adapter_id": adapter_id,
    }
    for field, value in values.items():
        name = canonical_probe_field(field)
        if is_ess_entity_scoped_field(name) or _is_consumer_setpoint(name):
            continue
        doc[probe_kind(field)] = value
    return doc


def clamp_probe_values(
    values: dict[str, Any],
    *,
    max_power_kw: float,
    ev_nominal_a: float | None = None,
    force_ess_active: bool = False,
) -> dict[str, Any]:
    """Clamp a batch of probe fields; empty input raises WriteTestClampError."""
    if not values:
        raise WriteTestClampError("Keine Sollwerte zum Schreiben ausgewählt.")
    out: dict[str, Any] = {}
    for field, value in values.items():
        key = str(field or "").strip()
        out[key] = clamp_probe_value(
            key,
            value,
            max_power_kw=max_power_kw,
            ev_nominal_a=ev_nominal_a,
            force_ess_active=force_ess_active,
        )
    return out


def _partition_probe_fields(
    clamped: dict[str, Any],
) -> tuple[dict[str, float], dict[str, float], dict[str, Any], dict[str, Any]]:
    from ehal.ess_fields import is_ess_entity_scoped_field
    from ehal.inverter_fields import is_inv_entity_scoped_field

    entity_scoped: dict[str, float] = {}
    flex_fields: dict[str, float] = {}
    evcs_fields: dict[str, Any] = {}
    adapter_values: dict[str, Any] = {}
    for field, value in clamped.items():
        name = canonical_probe_field(field)
        if probe_kind(field) in ("set_evcs_max_current", "set_evcs_mode"):
            evcs_fields[str(field)] = value
        elif is_ess_entity_scoped_field(name) or is_inv_entity_scoped_field(name):
            entity_scoped[name] = float(value)
        elif _is_consumer_setpoint(name):
            flex_fields[name] = float(value)
        else:
            adapter_values[field] = value
    return entity_scoped, flex_fields, evcs_fields, adapter_values


def _validate_probe_batch(
    evcs_fields: dict[str, Any], flex_fields: dict[str, float]
) -> _EvcsPlan | None:
    try:
        evcs_plan = _plan_evcs_probes(evcs_fields) if evcs_fields else None
        if flex_fields:
            _check_flex_bindings(flex_fields)
    except WriteTestBatchError:
        raise
    except ValueError as exc:
        raise WriteTestBatchError(str(exc)) from exc
    return evcs_plan


def _write_adapter_probe_values(adapter_values: dict[str, Any]) -> EhalWriteError | None:
    adapter = live.ehal_live.get_adapter()
    setpoint = build_probes_setpoint(
        adapter_values, adapter_id=str(adapter.cfg.adapter_id)
    )
    payload = {
        k: v
        for k, v in setpoint.items()
        if k not in ("schema_version", "ts", "adapter_id")
    }
    if payload:
        return adapter.write_setpoints(setpoint)
    return None


def _dispatch_probe_writes(clamped: dict[str, Any]) -> EhalWriteError | None:
    entity_scoped, flex_fields, evcs_fields, adapter_values = _partition_probe_fields(
        clamped
    )
    evcs_plan = _validate_probe_batch(evcs_fields, flex_fields)

    error: EhalWriteError | None = None
    if adapter_values:
        error = _write_adapter_probe_values(adapter_values)
    if error is None and entity_scoped:
        error = _write_entity_scoped_probes(entity_scoped)
    if error is None and flex_fields:
        error = _write_flex_enable_probes(flex_fields)
    if error is None and evcs_fields:
        error = _write_evcs_probes(evcs_fields, plan=evcs_plan)
    return error


def _check_flex_bindings(fields: dict[str, float]) -> None:
    if not live.ehal_live.is_ehal_push_backend():
        return
    live.ehal_live.get_push_adapter().check_published_bindings(fields)


def _probe_charger_id(field: str) -> str:
    from ehal.qualified_ids import charger_id_of_ev, evcs_field_kind

    raw = str(field or "").strip()
    if evcs_field_kind(raw):
        return raw.split(".")[1]
    if ":" in raw:
        ev_id = raw.split(":", 1)[0].strip()
        ev = next((c for c in live.ehal_live.live_ev_consumers() if c.get("id") == ev_id), None)
        if ev is None:
            raise ValueError(f"Schreibtest {raw!r}: kein E-Auto {ev_id!r} mit Wallbox.")
        return charger_id_of_ev(ev)
    raise ValueError(
        f"Schreibtest {raw!r}: Ladepunkt fehlt – EVCS-Felder als evcs.<Kennung>.<Feld> wählen."
    )


_EvcsPlan = list[tuple[str, dict, dict[str, Any]]]


def _plan_evcs_probes(fields: dict[str, Any]) -> _EvcsPlan | None:
    if not live.ehal_live.is_ehal_network_backend():
        return None
    from ehal.qualified_ids import charger_id_of_ev

    by_charger: dict[str, dict[str, Any]] = {}
    for field, value in fields.items():
        by_charger.setdefault(_probe_charger_id(field), {})[probe_kind(field)] = value
    evs = {charger_id_of_ev(c): c for c in live.ehal_live.live_charger_consumers()}
    plan: _EvcsPlan = []
    for charger_id, values in by_charger.items():
        ev = evs.get(charger_id)
        if ev is None:
            raise ValueError(f"Schreibtest: kein E-Auto mit Ladepunkt {charger_id!r}.")
        plan.append((charger_id, ev, values))
    return plan


def _write_evcs_probes(
    fields: dict[str, Any], *, plan: _EvcsPlan | None = None
) -> EhalWriteError | None:
    if not live.ehal_live.is_ehal_network_backend():
        live.ehal_live.require_loxone_backend()
        return _write_loxone_mapped_probes(fields)
    from settings.ev_power import ev_nominal_power_conversion

    if plan is None:
        plan = _plan_evcs_probes(fields)
    assert plan is not None
    adapter = live.ehal_live.get_network_adapter()
    error: EhalWriteError | None = None
    for charger_id, ev, values in plan:
        voltage_v, phases = ev_nominal_power_conversion(ev)
        setpoint = build_probes_setpoint(values, adapter_id=str(adapter.cfg.adapter_id))
        result = adapter.write_evcs_setpoints(
            charger_id, setpoint, voltage_v=voltage_v, phases=phases
        )
        error = error or result
    return error


def _write_entity_scoped_probes(fields: dict[str, float]) -> EhalWriteError | None:
    if live.ehal_live.is_ehal_push_backend():
        adapter = live.ehal_live.get_push_adapter()
        writer = getattr(adapter, "write_mapped_fields", None)
        if callable(writer):
            return writer(fields)
        return adapter.write_setpoints(
            build_probes_setpoint(fields, adapter_id=str(adapter.cfg.adapter_id))
        )
    if live.ehal_live.is_openems_backend():
        return None
    live.ehal_live.require_loxone_backend()
    return _write_loxone_mapped_probes(fields)


def _write_flex_enable_probes(fields: dict[str, float]) -> EhalWriteError | None:
    if live.ehal_live.is_ehal_push_backend():
        return live.ehal_live.get_push_adapter().write_published_fields(fields)
    if live.ehal_live.is_openems_backend():
        return None
    live.ehal_live.require_loxone_backend()
    return _write_loxone_mapped_probes(fields)


def _marker_for_probe_field(field: str, targets: dict[str, str]) -> str:
    direct = str(targets.get(field) or "").strip()
    if direct:
        return direct
    canon = canonical_probe_field(field)
    for key, marker in targets.items():
        if canonical_probe_field(key) == canon and str(marker or "").strip():
            return str(marker).strip()
    return ""


def _loxone_probe_wire_value(field: str, value: Any) -> float:
    from ehal.field_registry import require_loxone_write

    kind = probe_kind(field)
    if kind == FORCE_ESS_ACTIVE_POWER:
        return float(require_loxone_write("set_ess_active_power", float(value)))
    if kind in LOXONE_KW_WRITE_FIELDS:
        return float(require_loxone_write(kind, float(value)))
    return float(value)


def _consumer_probe_publish_id(raw: str) -> str:
    from ehal.qualified_ids import field_kind, qualified_consumer_id
    from integrations.ehal_debug_mapping import (
        _consumer_type_for_qualified_id,
        _all_live_consumers,
        _consumer_is_ev,
    )

    cid, rest = raw.split(":", 1)
    cid = cid.strip()
    kind = field_kind(rest)
    consumer = next(
        (item for item in _all_live_consumers() if str(item.get("id") or "").strip() == cid),
        None,
    )
    if consumer is None:
        ctype = "ev" if kind.startswith("set_evcs_") else ""
        return qualified_consumer_id(cid, ctype, kind) if cid and kind else raw
    ctype = _consumer_type_for_qualified_id(consumer)
    if _consumer_is_ev(consumer) or kind.startswith("set_evcs_"):
        ctype = "ev"
    return qualified_consumer_id(cid, ctype, kind)


def _publish_id_for_probe(field: str) -> str:
    from ehal.ess_fields import parse_ess_entity_scoped
    from ehal.qualified_ids import NAMESPACES, field_kind, qualified_plant_id
    from integrations.ehal_debug_mapping import PLANT_LIVE_WRITE_FIELDS

    raw = str(field or "").strip()
    if not raw:
        return ""
    if parse_ess_entity_scoped(raw):
        return raw
    if raw in PLANT_LIVE_WRITE_FIELDS or field_kind(raw) in PLANT_LIVE_WRITE_FIELDS:
        return qualified_plant_id(raw)
    ns = raw.split(".", 1)[0]
    if ns in NAMESPACES and raw.count(".") >= 2:
        return raw
    if ":" not in raw:
        return canonical_probe_field(raw)
    return _consumer_probe_publish_id(raw)


def _write_loxone_mapped_probes(fields: dict[str, Any]) -> EhalWriteError | None:
    from integrations.loxone_writes import _publish_setpoint_traced

    targets = live.mapped_write_targets()
    for field, value in fields.items():
        qid = _publish_id_for_probe(str(field))
        if not qid:
            continue
        marker = _marker_for_probe_field(field, targets) or qid
        wire = _loxone_probe_wire_value(field, value)
        _publish_setpoint_traced(qid, wire, io_name=marker)
    return None
