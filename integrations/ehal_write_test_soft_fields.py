"""Write test rules of the heat pump and battery SoC setpoints."""
from __future__ import annotations

import logging

from ehal.flex_fields import KIND_SET_ENABLE, flex_ehal_slug
from ehal.heat_fields import (
    HEAT_SETPOINT_KINDS,
    KIND_SET_ROOM_OFFSET,
    KIND_SET_SG_READY_STATE,
    KIND_SET_STORE_TARGET,
    KIND_STORE_MAX,
    SG_READY_CHARGE,
    SG_READY_FORCED_CHARGE,
    SG_READY_NORMAL,
)
from ehal.qualified_ids import field_kind, parse_qualified_id
from integrations.ehal_write_test_ref import live

logger = logging.getLogger("integrations.ehal_write_test")

TARGET_SOC_KIND = "set_ess_target_soc"
MIN_SOC_KIND = "set_ess_min_soc"

SG_READY_PROBE_LABELS: dict[int, str] = {
    SG_READY_NORMAL: "2 Normalbetrieb",
    SG_READY_CHARGE: "3 Laden empfohlen",
    SG_READY_FORCED_CHARGE: "4 Laden erzwungen",
}
# [K]
ROOM_OFFSET_MAX_ABS_K = 1.0
# [%]
TARGET_SOC_NEUTRAL_PCT = 99.0

# [K], [°C] and states
FINE_READ_BACK_TOLERANCE = 0.05

_NEUTRAL_VALUES: dict[str, float] = {
    KIND_SET_ENABLE: 0.0,
    KIND_SET_SG_READY_STATE: float(SG_READY_NORMAL),
    KIND_SET_STORE_TARGET: 0.0,
    KIND_SET_ROOM_OFFSET: 0.0,
    TARGET_SOC_KIND: TARGET_SOC_NEUTRAL_PCT,
}


def heat_setpoint_kind(field: str) -> str | None:
    """Kind of a ``heatpump.<Kennung>.set_*`` setpoint other than ``set_enable``."""
    parsed = parse_qualified_id(field)
    if parsed and parsed.namespace == "heatpump" and parsed.kind in HEAT_SETPOINT_KINDS:
        return parsed.kind
    return None


def blocked_reason(kind: str) -> str:
    """Why the Schreibtest does not send this kind (German, for the UI); ``""`` if it does."""
    if kind == MIN_SOC_KIND:
        return (
            "Nicht testbar: Das Gerät speichert den Wert im Flash, Earnie schreibt ihn "
            "nur selbst und mit Tageslimit."
        )
    if kind == TARGET_SOC_KIND and live.ehal_live.is_openems_backend():
        return "Nicht testbar: OpenEMS hat keinen Kanal für den Ziel-SoC."
    return ""


def not_sendable(field: str, kind: str) -> bool:
    """The row only shows a reason: blocked kind, or a store target without a known maximum."""
    if blocked_reason(kind):
        return True
    return kind == KIND_SET_STORE_TARGET and soft_field_range(field, kind) is None


def soft_field_range(field: str, kind: str) -> tuple[float, float, str, str] | None:
    """``(min, max, unit, where the maximum comes from)``; ``None`` when no range is known."""
    if kind == TARGET_SOC_KIND:
        return 0.0, 100.0, "%", ""
    if kind == KIND_SET_ROOM_OFFSET:
        return -ROOM_OFFSET_MAX_ABS_K, ROOM_OFFSET_MAX_ABS_K, "K", ""
    if kind == KIND_SET_STORE_TARGET:
        maximum = _store_target_max_c(field)
        if maximum is not None:
            return 0.0, maximum[0], "°C", maximum[1]
    return None


STORE_MAX_UNKNOWN = (
    "Nicht testbar: Maximaltemperatur unbekannt. Im Hausprofil den Wärmespeicher anlegen "
    f"oder {KIND_STORE_MAX} zuordnen."
)


def _store_target_max_c(field: str) -> tuple[float, str] | None:
    from integrations.ehal_debug_mapping import _all_live_consumers
    from optimizer.thermal_coupled import normalize_heat_storage

    parsed = parse_qualified_id(field)
    consumer = next(
        (
            c
            for c in _all_live_consumers()
            if parsed and flex_ehal_slug(str(c.get("id") or "")) == parsed.kennung
        ),
        None,
    )
    if consumer is None:
        return None
    reported = live.ehal_live.fetch_heat_feedback(consumer, kinds=(KIND_STORE_MAX,))
    if reported.get(KIND_STORE_MAX) is not None:
        return float(reported[KIND_STORE_MAX]), "Regelung"
    storage = normalize_heat_storage(
        (consumer.get("thermal") or {}).get("heat_storage") or consumer.get("heat_storage")
    )
    if storage is None:
        return None
    return float(storage["setpoint_c"]) + float(storage["boost_k"]), "Hausprofil (Soll + Anhebung)"


def restore_neutral_setpoints() -> None:
    """Publish the neutral value over every published setpoint of ``_NEUTRAL_VALUES``."""
    from integrations.ehal_write import load_published, write_field

    for qualified_id, value in load_published().items():
        neutral = _NEUTRAL_VALUES.get(field_kind(qualified_id))
        if neutral is None or value == neutral:
            continue
        write_field(qualified_id, neutral)
        logger.info("Write-test restore: %s %g → %g", qualified_id, value, neutral)
