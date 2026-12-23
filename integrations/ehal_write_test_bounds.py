"""Clamp / bounds helpers for EHAL-Com Schreibtest probes."""
from __future__ import annotations

import math
from typing import Any

from ehal.field_registry import require_loxone_write
from ehal.heat_fields import KIND_SET_SG_READY_STATE
from integrations.loxone_adapter import EVCS_MODE_VALUES
from integrations.ehal_write_test_soft_fields import (
    FINE_READ_BACK_TOLERANCE,
    HEAT_SETPOINT_KINDS,
    SG_READY_PROBE_LABELS,
    STORE_MAX_UNKNOWN,
    TARGET_SOC_KIND,
    blocked_reason,
    heat_setpoint_kind,
    soft_field_range,
)
from optimizer.export_power_limit import EXPORT_LIMIT_UNCONSTRAINED_W

SAFE_PROBE_FIELDS: tuple[str, ...] = (
    "set_ess_mode",
    "set_ess_charge_power_limit",
    "set_ess_discharge_power_limit",
    "set_ess_source_select",
    "set_grid_export_power_limit",
    "set_inv_ac_power_limit",
    "set_evcs_max_current",
    "set_evcs_mode",
)

FORCE_ESS_ACTIVE_POWER = "set_ess_active_power"
ACTIVE_POWER_MAX_ABS_W = 200.0
DEFAULT_EVCS_PROBE_CAP_A = 6.0
DEFAULT_ROUNDTRIP_WAIT_S = 1.5

LIMIT_FIELDS = frozenset(
    {
        "set_ess_charge_power_limit",
        "set_ess_discharge_power_limit",
        "set_inv_ac_power_limit",
    }
)
EXPORT_LIMIT_FIELD = "set_grid_export_power_limit"
SOURCE_SELECT_FIELD = "set_ess_source_select"
FLEX_SET_ENABLE_KIND = "set_enable"
LOXONE_KW_WRITE_FIELDS = frozenset(
    {
        "set_ess_active_power",
        "set_ess_charge_power_limit",
        "set_ess_discharge_power_limit",
        EXPORT_LIMIT_FIELD,
        "set_inv_ac_power_limit",
    }
)

# Numeric setpoints whose range comes from ``soft_field_range``.
SOFT_RANGE_KINDS = frozenset(HEAT_SETPOINT_KINDS) - {KIND_SET_SG_READY_STATE} | {TARGET_SOC_KIND}


class WriteTestClampError(ValueError):
    """Raised when a probe value is outside allowed bounds or force is required."""


def limit_power_bound_kw(field: str, default_kw: float) -> tuple[float, str]:
    """Upper bound (kW) for a power-limit probe and where it comes from.

    Entity-scoped battery fields use that battery's ``max_power_kw`` (live scenario),
    inverter fields the inverter's ``max_ac_power_kw`` (components). When the entity
    has no own value, the live battery's maximum (``default_kw``) applies and the
    returned source says so, so the UI can show it.
    """
    from ehal.ess_fields import parse_ess_entity_scoped
    from ehal.inverter_fields import inv_field_kind

    name = canonical_probe_field(field)
    ess = parse_ess_entity_scoped(name)
    if ess is not None:
        own = _battery_own_bound_kw(ess[0])
    elif inv_field_kind(name):
        own = _inverter_own_bound_kw(name)
    else:
        own = None
    if own is not None:
        return own
    return float(default_kw), "Live-Batterie"


def _battery_own_bound_kw(battery_id: str) -> tuple[float, str] | None:
    """First battery with this id and a positive ``max_power_kw`` (else ``None``)."""
    import config

    for battery in config.get_battery_params_list():
        if str(battery.get("id") or "") == battery_id:
            kw = float(battery.get("max_power_kw") or 0.0)
            if kw > 0.0:
                return kw, f"Batterie {battery_id}"
    return None


def _inverter_own_bound_kw(name: str) -> tuple[float, str] | None:
    """``max_ac_power_kw`` of the one matching inverter (else ``None``)."""
    import config
    from ehal.inverter_fields import parse_inv_entity_scoped

    inv = parse_inv_entity_scoped(name)
    inverters = [i for i in config.get_inverters() if isinstance(i, dict)]
    if inv is not None:
        inverters = [i for i in inverters if str(i.get("id") or "") == inv[0]]
    if len(inverters) != 1:
        return None
    kw = float(inverters[0].get("max_ac_power_kw") or 0.0)
    if kw > 0.0:
        return kw, f"Wechselrichter {inverters[0].get('id')}"
    return None


def canonical_probe_field(field: str) -> str:
    """Strip consumer prefix (``{id}:set_…`` → ``set_…``); keep entity-scoped."""
    name = str(field or "").strip()
    if ":" in name:
        name = name.split(":", 1)[1]
    return name


def probe_kind(field: str) -> str:
    """Wire kind for clamp/bounds (entity-scoped / flex → kind; else canonical)."""
    from ehal.ess_fields import ess_field_kind
    from ehal.flex_fields import flex_field_kind
    from ehal.inverter_fields import inv_field_kind
    from ehal.qualified_ids import evcs_field_kind, qualified_plant_id

    name = canonical_probe_field(field)
    kind = ess_field_kind(name) or inv_field_kind(name) or evcs_field_kind(name)
    if kind:
        return kind
    flex_kind = flex_field_kind(name)
    if flex_kind:
        return flex_kind
    if name == qualified_plant_id(EXPORT_LIMIT_FIELD):
        return EXPORT_LIMIT_FIELD
    return heat_setpoint_kind(name) or name


def clamp_probe_value(
    field: str,
    value: Any,
    *,
    max_power_kw: float,
    ev_nominal_a: float | None = None,
    force_ess_active: bool = False,
) -> float | int | str:
    """Clamp/validate a probe value; raise WriteTestClampError on illegal force use."""
    kind = probe_kind(field)
    blocked = blocked_reason(kind)
    if blocked:
        raise WriteTestClampError(f"{field}: {blocked}")
    if kind == FORCE_ESS_ACTIVE_POWER:
        return _clamp_ess_active_power(value, force_ess_active=force_ess_active)

    if kind == "set_ess_mode":
        return _clamp_ess_mode(value)

    if kind in LIMIT_FIELDS:
        bound_kw, _source = limit_power_bound_kw(field, max_power_kw)
        max_w = max(0.0, abs(bound_kw) * 1000.0)
        return _clamp_power_w(value, kind, max_w)

    if kind == EXPORT_LIMIT_FIELD:
        return _clamp_power_w(value, kind, float(EXPORT_LIMIT_UNCONSTRAINED_W))

    if kind == "set_evcs_max_current":
        return _clamp_evcs_max_current(value, ev_nominal_a)

    if kind == "set_evcs_mode":
        return _clamp_evcs_mode(value)

    if kind in (SOURCE_SELECT_FIELD, FLEX_SET_ENABLE_KIND):
        return _clamp_binary_select(value, kind)

    if kind == KIND_SET_SG_READY_STATE:
        return _clamp_sg_ready_state(value)

    if kind in SOFT_RANGE_KINDS:
        return _clamp_soft_range(field, kind, value)

    raise WriteTestClampError(f"Feld nicht als Schreibtest-Probe erlaubt: {kind}")


def _clamp_sg_ready_state(value: Any) -> int:
    raw = float(value)
    if raw not in SG_READY_PROBE_LABELS:
        raise WriteTestClampError(
            f"{KIND_SET_SG_READY_STATE} muss 2, 3 oder 4 sein (angegeben {value!r})."
        )
    return int(raw)


def _clamp_soft_range(field: str, kind: str, value: Any) -> float:
    bounds = soft_field_range(field, kind)
    if bounds is None:
        raise WriteTestClampError(f"{field}: {STORE_MAX_UNKNOWN}")
    low, high, unit, _source = bounds
    raw = float(value)
    if not math.isfinite(raw) or raw < low - 1e-9 or raw > high + 1e-9:
        raise WriteTestClampError(
            f"{kind} muss in {low:g}…{high:g} {unit} liegen (angegeben {raw:g})."
        )
    return max(low, min(high, raw))


def _clamp_ess_active_power(value: Any, *, force_ess_active: bool) -> float:
    if not force_ess_active:
        raise WriteTestClampError(
            "set_ess_active_power erfordert die Force-Freigabe "
            f"(max ±{ACTIVE_POWER_MAX_ABS_W:g} W)."
        )
    raw = float(value)
    if abs(raw) > ACTIVE_POWER_MAX_ABS_W + 1e-9:
        raise WriteTestClampError(
            f"set_ess_active_power außerhalb ±{ACTIVE_POWER_MAX_ABS_W:g} W "
            f"(angegeben {raw:g})."
        )
    return max(-ACTIVE_POWER_MAX_ABS_W, min(ACTIVE_POWER_MAX_ABS_W, raw))


def _clamp_power_w(value: Any, kind: str, max_w: float) -> float:
    raw = float(value)
    if raw < 0 or raw > max_w + 1e-9:
        raise WriteTestClampError(
            f"{kind} muss in 0…{max_w:g} W liegen (angegeben {raw:g})."
        )
    return max(0.0, min(max_w, raw))


def _clamp_evcs_max_current(value: Any, ev_nominal_a: float | None) -> float:
    cap = DEFAULT_EVCS_PROBE_CAP_A
    if ev_nominal_a is not None and float(ev_nominal_a) > 0:
        cap = min(float(ev_nominal_a), DEFAULT_EVCS_PROBE_CAP_A)
    raw = float(value)
    if raw < 0 or raw > cap + 1e-9:
        raise WriteTestClampError(
            f"set_evcs_max_current muss in 0…{cap:g} A liegen (angegeben {raw:g})."
        )
    return max(0.0, min(cap, raw))


def _clamp_evcs_mode(value: Any) -> str:
    mode = str(value or "").strip().lower()
    if mode not in EVCS_MODE_VALUES:
        raise WriteTestClampError(
            f"set_evcs_mode muss off|pv|now sein (angegeben {value!r})."
        )
    return mode


def _clamp_binary_select(value: Any, kind: str) -> float:
    try:
        raw = float(value)
    except (TypeError, ValueError) as exc:
        raise WriteTestClampError(f"{kind} ungültig: {value!r}") from exc
    if raw not in (0.0, 1.0):
        raise WriteTestClampError(f"{kind} muss 0 oder 1 sein (angegeben {value!r}).")
    return raw


def _clamp_ess_mode(value: Any) -> int:
    if isinstance(value, str) and value.strip().lower() in ("automatik", "auto", "0"):
        return 0
    try:
        mode = int(float(value))
    except (TypeError, ValueError) as exc:
        raise WriteTestClampError(f"set_ess_mode ungültig: {value!r}") from exc
    if mode not in (0, 1, 2):
        raise WriteTestClampError(
            f"set_ess_mode muss 0|1|2 sein (angegeben {mode})."
        )
    return mode


def values_match(written: Any, read_back: Any, *, abs_tol: float = 1.0) -> bool:
    """Numeric abs≤1 or relative≤1%; modes compared as int/str."""
    if read_back is None:
        return False
    if isinstance(written, str) or isinstance(read_back, str):
        return str(written).strip().lower() == str(read_back).strip().lower()
    try:
        a = float(written)
        b = float(read_back)
    except (TypeError, ValueError):
        return written == read_back
    if abs(a - b) <= abs_tol:
        return True
    scale = max(abs(a), abs(b), 1e-9)
    return abs(a - b) / scale <= 0.01


def read_back_tolerance(field: str) -> float:
    """``abs_tol`` for ``values_match``: ±1 for W and A, finer for K, °C and states."""
    return FINE_READ_BACK_TOLERANCE if probe_kind(field) in HEAT_SETPOINT_KINDS else 1.0


def expected_loxone_wire_value(field: str, ehal_value: Any) -> Any:
    """Value as stored on Loxone Merker (for unit-aware compare helpers/tests)."""
    kind = probe_kind(field)
    if kind == "set_ess_active_power":
        return require_loxone_write("set_ess_active_power", float(ehal_value))
    if kind in LIMIT_FIELDS or kind == EXPORT_LIMIT_FIELD:
        return require_loxone_write(kind, float(ehal_value))
    return ehal_value


def _soft_value_bounds(
    field: str, kind: str
) -> tuple[float | None, float | None, str] | None:
    """``probe_value_bounds`` of blocked, heat pump and SoC kinds; ``None`` for the others."""
    blocked = blocked_reason(kind)
    if blocked:
        return None, None, blocked
    if kind in SOFT_RANGE_KINDS:
        bounds = soft_field_range(field, kind)
        return bounds[:3] if bounds is not None else (None, None, STORE_MAX_UNKNOWN)
    if kind == KIND_SET_SG_READY_STATE:
        return None, None, " / ".join(SG_READY_PROBE_LABELS.values())
    return None


def probe_value_bounds(
    field: str,
    *,
    max_power_kw: float,
    ev_nominal_a: float | None = None,
    force_ess_active: bool = False,
) -> tuple[float | None, float | None, str]:
    """Return (min, max, unit_hint) for UI number inputs; modes return (None, None, …).

    A field that cannot be sent also has no range; the third value is then the reason.
    """
    kind = probe_kind(field)
    soft = _soft_value_bounds(field, kind)
    if soft is not None:
        return soft
    if kind == FORCE_ESS_ACTIVE_POWER and force_ess_active:
        return -ACTIVE_POWER_MAX_ABS_W, ACTIVE_POWER_MAX_ABS_W, "W"
    if kind in LIMIT_FIELDS:
        bound_kw, _source = limit_power_bound_kw(field, max_power_kw)
        max_w = max(0.0, abs(bound_kw) * 1000.0)
        return 0.0, max_w, "W"
    if kind == EXPORT_LIMIT_FIELD:
        return 0.0, float(EXPORT_LIMIT_UNCONSTRAINED_W), "W"
    if kind == "set_evcs_max_current":
        cap = DEFAULT_EVCS_PROBE_CAP_A
        if ev_nominal_a is not None and float(ev_nominal_a) > 0:
            cap = min(float(ev_nominal_a), DEFAULT_EVCS_PROBE_CAP_A)
        return 0.0, cap, "A"
    if kind == "set_ess_mode":
        return None, None, "0=Automatik / 1=Laden / 2=Entladen"
    if kind == SOURCE_SELECT_FIELD:
        return None, None, "0=Netz / 1=Batterie"
    if kind == FLEX_SET_ENABLE_KIND:
        return None, None, "0=Aus / 1=Ein"
    if kind == "set_evcs_mode":
        return None, None, "off|pv|now"
    return None, None, ""
