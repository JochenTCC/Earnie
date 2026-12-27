"""Measured power per consumer on the HA backend."""
from __future__ import annotations

import logging
from typing import Callable

from ehal.push_signals import pilot_id
from ehal.qualified_ids import field_kind
from integrations.ha_carrier_yaml import ehal_base_unit
from integrations.ha_units import from_ehal
from optimizer.consumer_power import uses_power_setpoint
from runtime_store.ehal_push_inbox import (
    STATE_DIGITAL_HELD,
    STATE_OK,
    STATE_ZERO_HELD,
)

logger = logging.getLogger(__name__)

KIND_POWER = "sens_power_act"
KIND_ACTIVE = "sens_consumer_active"
KIND_EVCS_POWER = "sens_evcs_active_power"

MEASURED_POWER_STATES = frozenset({STATE_OK, STATE_ZERO_HELD})
MEASURED_DIGITAL_STATES = MEASURED_POWER_STATES | {STATE_DIGITAL_HELD}

ReadValue = Callable[[str], "tuple[float | None, str]"]
ApplySign = Callable[[float, str], float]


def _is_ev(consumer: dict) -> bool:
    schedule = consumer.get("charging_schedule") or {}
    return consumer.get("type") == "ev" or bool(schedule.get("enabled"))


def pushed_power_kw(value: float, qid: str) -> float:
    """Pushed power of ``qid`` [kW]; a value without EHAL base unit is returned as is."""
    if ehal_base_unit(qid) is None:
        return value
    return from_ehal(field_kind(qid), value, "kW")


def _binding_qid(consumer: dict, kind: str) -> tuple[str, str] | None:
    cid = str(consumer.get("id") or "").strip()
    ctype = str(consumer.get("type") or "")
    for key in consumer.get("ehal_bindings") or {}:
        if field_kind(str(key)) != kind:
            continue
        qid = pilot_id("consumer", cid, str(key), ctype)
        if qid:
            return str(key), str(qid)
    return None


def _source(consumer: dict) -> tuple[str, str, str] | None:
    if _is_ev(consumer):
        found = _binding_qid(consumer, KIND_EVCS_POWER)
        return (KIND_EVCS_POWER, *found) if found else None
    found = _binding_qid(consumer, KIND_POWER)
    if found:
        return (KIND_POWER, *found)
    if not uses_power_setpoint(consumer):
        found = _binding_qid(consumer, KIND_ACTIVE)
        if found:
            return (KIND_ACTIVE, *found)
    return None


def _shared_qids(sources: dict[str, tuple[str, str, str]]) -> dict[str, list[str]]:
    by_qid: dict[str, list[str]] = {}
    for cid, (_kind, _key, qid) in sources.items():
        by_qid.setdefault(qid, []).append(cid)
    shared = {qid: cids for qid, cids in by_qid.items() if len(cids) > 1}
    if shared:
        logger.warning(
            "HA consumer power: %s share one push signal; they get no power of their own.",
            "; ".join(f"{qid}: {', '.join(cids)}" for qid, cids in sorted(shared.items())),
        )
    return shared


def _measured_kw(
    consumer: dict,
    source: tuple[str, str, str],
    *,
    read_value: ReadValue,
    apply_sign: ApplySign,
) -> float | None:
    kind, key, qid = source
    value, state = read_value(qid)
    if value is None:
        return None
    if kind == KIND_ACTIVE:
        if state not in MEASURED_DIGITAL_STATES:
            return None
        return round(float(consumer["nominal_power_kw"]) if float(value) >= 0.5 else 0.0, 3)
    if state not in MEASURED_POWER_STATES:
        return None
    return round(pushed_power_kw(apply_sign(float(value), key), qid), 3)


def read_ha_flex_chart_kw(
    consumers: list[dict],
    *,
    read_value: ReadValue,
    apply_sign: ApplySign,
) -> dict[str, float]:
    """``{consumer id: kW}`` of consumers with a measured value and an unshared push signal."""
    sources: dict[str, tuple[str, str, str]] = {}
    for consumer in consumers:
        source = _source(consumer)
        if source is not None:
            sources[str(consumer["id"])] = source
    shared = _shared_qids(sources)
    by_id = {str(c["id"]): c for c in consumers}
    out: dict[str, float] = {}
    for cid, source in sources.items():
        if source[2] in shared:
            continue
        kw = _measured_kw(by_id[cid], source, read_value=read_value, apply_sign=apply_sign)
        if kw is not None:
            out[cid] = kw
    return out


def _live_readers() -> tuple[ReadValue, ApplySign]:
    from integrations.ehal_live import get_push_adapter
    from integrations.ha_push_read import apply_push_sign
    from runtime_store.ehal_push_inbox import read_push_value

    sign = dict(getattr(get_push_adapter().cfg, "sign", {}) or {})
    return read_push_value, lambda value, key: apply_push_sign(value, sign=sign, adapter_field=key)


def read_ha_flex_chart_kw_live() -> dict[str, float]:
    """``read_ha_flex_chart_kw`` with the configured consumers, push inbox and sign map."""
    import config

    read_value, apply_sign = _live_readers()
    return read_ha_flex_chart_kw(
        config.get_flexible_consumers(), read_value=read_value, apply_sign=apply_sign
    )


def read_ha_measured_flex_kw(
    consumers: list[dict],
    *,
    read_value: ReadValue,
    apply_sign: ApplySign,
) -> dict[str, float]:
    """Like ``read_ha_flex_chart_kw``, with a warning for bound consumers without value."""
    out = read_ha_flex_chart_kw(consumers, read_value=read_value, apply_sign=apply_sign)
    missing = [
        str(consumer["id"])
        for consumer in consumers
        if str(consumer["id"]) not in out and _source(consumer) is not None
    ]
    if missing:
        logger.warning(
            "EHAL: keine gemessene Leistung für %s — ihre Leistung bleibt in der Grundlast.",
            ", ".join(f"'{cid}'" for cid in missing),
        )
    return out


def read_ha_measured_flex_kw_live(consumers: list[dict]) -> dict[str, float]:
    """``read_ha_measured_flex_kw`` with the push inbox and the adapter's sign map."""
    read_value, apply_sign = _live_readers()
    return read_ha_measured_flex_kw(consumers, read_value=read_value, apply_sign=apply_sign)
