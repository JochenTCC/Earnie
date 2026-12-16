"""Shared names and small helpers of the HA push carrier YAML package (Binding P5c).

Split from ``integrations.ha_carrier_yaml`` (2.8 quality gate); that module stays the
import facade and re-exports these names.
"""
from __future__ import annotations

import json
import re

from ehal.push_signals import Signal
from ehal.qualified_ids import field_kind
from integrations.ha_units import QUANTITY_BASE_UNIT, field_quantity

STATUS_SENSOR_ENTITY = "sensor.earnie_ehal_status"
STATUS_SENSOR_NAME = "earnie_ehal_status"
_LOGGER = "earnie_ha_carrier"
# status.json unreachable for this long -> a forced active power is released (issue #60).
DEFAULT_WATCHDOG_TIMEOUT_S = 300.0
WATCHDOG_AUTOMATION_ID = "earnie_watchdog_release_force"


def entity_placeholder(ehal_id: str) -> str:
    """``ENTITY_*`` placeholder for a qualified EHAL ID (no real entity_ids)."""
    text = re.sub(r"[^A-Za-z0-9]+", "_", str(ehal_id).strip()).strip("_")
    return f"ENTITY_{text}" if text else "ENTITY_unknown"


def set_value_action(entity: str) -> str:
    """Templated HA action: ``number`` and ``input_number`` targets need their own domain.

    The real entity_id is only entered in Home Assistant (``ENTITY_*`` placeholder), so
    the domain is taken from it at run time instead of being fixed when generating.
    """
    return "{{ " + repr(entity) + ".split('.')[0] }}.set_value"


def rest_command_name(sig: Signal) -> str:
    """HA ``rest_command`` key for a read / heartbeat signal."""
    return sig.title.replace("Push_", "earnie_push_").lower()


def ehal_base_unit(ehal_id: str) -> str | None:
    """Canonical EHAL unit for a field, or ``None`` when unconstrained."""
    qty = field_quantity(field_kind(ehal_id))
    return QUANTITY_BASE_UNIT.get(qty) if qty else None


def _q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def _time_pattern_lines(repeat_s: float) -> list[str]:
    sec = max(1, int(round(repeat_s)))
    if sec >= 60 and sec % 60 == 0:
        return ["      - trigger: time_pattern", f'        minutes: "/{sec // 60}"']
    if sec >= 60:
        return ["      - trigger: time_pattern", '        minutes: "/1"']
    return ["      - trigger: time_pattern", f'        seconds: "/{sec}"']


def _sanitize_id(ehal_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", str(ehal_id).strip()).strip("_").lower()


def _active_power_write_ids(writes: list[Signal]) -> list[str]:
    return [s.ehal_id for s in writes if field_kind(s.ehal_id) == "set_ess_active_power"]


# Signals the watchdog sets to a fixed value while Earnie is unreachable. The value is part
# of the signal's meaning, not a user setting: SG-Ready 2 = normal (HeatControl P2), store
# charge target 0 = no target (P3), room offset 0 = no shift (P6), source select 0 = grid
# pass-through (an island on the battery would drain it while nobody watches).
MODE_FAIL_SAFE_VALUES: dict[str, int] = {
    "set_sg_ready_state": 2,
    "set_temperature_heat_storage_target": 0,
    "set_temperature_room_offset": 0,
    "set_ess_source_select": 0,
}
# ``set_ess_mode`` follows the battery's other fail-safe values (``ess_mode_fail_safe``).
ESS_MODE_KIND = "set_ess_mode"


def _mode_fail_safe_ids(writes: list[Signal]) -> list[str]:
    return [
        s.ehal_id
        for s in writes
        if field_kind(s.ehal_id) in MODE_FAIL_SAFE_VALUES or field_kind(s.ehal_id) == ESS_MODE_KIND
    ]


def _sibling_id(ehal_id: str, kind: str) -> str:
    """Same entity scope, other field: ``ess.house.set_ess_mode`` → ``ess.house.<kind>``."""
    scope, sep, _ = str(ehal_id).rpartition(".")
    return f"{scope}{sep}{kind}"


# Fail-safe values the battery mode is derived from (``ess_mode_fail_safe``).
_ESS_MODE_INPUT_KINDS = ("set_ess_active_power", "set_ess_discharge_power_limit")


def ess_mode_id_for(ehal_id: str) -> str | None:
    """The battery's mode ID when ``ehal_id`` is an input of ``ess_mode_fail_safe``."""
    if field_kind(ehal_id) not in _ESS_MODE_INPUT_KINDS:
        return None
    return _sibling_id(ehal_id, ESS_MODE_KIND)


def ess_mode_fail_safe(mode_id: str, values: dict[str, float]) -> int:
    """Mode the watchdog writes with the battery's fail-safe values, as Earnie would publish it.

    No value: 0 = Automatik (the inverter runs on its own; Earnie's own release state). A
    fail-safe active power or discharge limit 0 is mapped like a planned force or
    Entladesperre (``map_ess_setpoints``), so a sticky mode never contradicts them.
    """
    from integrations.loxone_ess_setpoints import map_ess_setpoints
    from optimizer.battery import (
        MODE_AUTOMATIK,
        MODE_ENTLADESPERRE,
        MODE_ZWANGS_ENTLADEN,
        MODE_ZWANGS_LADEN,
    )

    active_w = values.get(_sibling_id(mode_id, "set_ess_active_power"))
    discharge_w = values.get(_sibling_id(mode_id, "set_ess_discharge_power_limit"))
    if active_w is not None and active_w < 0:
        mode = MODE_ZWANGS_LADEN
    elif active_w is not None and active_w > 0:
        mode = MODE_ZWANGS_ENTLADEN
    elif discharge_w == 0:
        mode = MODE_ENTLADESPERRE
    else:
        mode = MODE_AUTOMATIK
    # Only the mode hint is used; it does not depend on the power or the limits.
    return map_ess_setpoints(mode, 0.0, 0.0, 0.0)[3]


def mode_fail_safe_value(
    ehal_id: str, values: dict[str, float], boolean_invert: dict[str, str]
) -> int:
    """Fixed watchdog value of a mode signal from ``_mode_fail_safe_ids``, as HA must get it.

    ``boolean_invert`` is ``ehal.ha.boolean_invert`` of ``config.json``: Earnie flips a
    signal listed there before it publishes it, and the setpoint automation writes the
    published value unchanged. The watchdog writes past Earnie, so it applies the same flip;
    otherwise an inverted source select would go to the battery island instead of the grid.
    """
    from integrations.ha_adapter_core import BOOLEAN_INVERT_FIELDS, apply_boolean_invert

    kind = field_kind(ehal_id)
    if kind == ESS_MODE_KIND:
        return ess_mode_fail_safe(ehal_id, values)
    value = MODE_FAIL_SAFE_VALUES[kind]
    if kind in BOOLEAN_INVERT_FIELDS:
        # Same lookup as the push write path: ``ha_adapter_write`` publishes the source
        # select under its flat name, so a qualified key in ``boolean_invert`` is never read
        # there and must not flip the watchdog either.
        mode = boolean_invert.get(kind)
        value = int(apply_boolean_invert(value, mode))
    return value
