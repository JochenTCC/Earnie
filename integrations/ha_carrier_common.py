"""Shared names and helpers of the HA push YAML package."""
from __future__ import annotations

import json
import re

from ehal.push_signals import Signal
from ehal.qualified_ids import field_kind
from integrations.ha_units import QUANTITY_BASE_UNIT, field_quantity

STATUS_SENSOR_ENTITY = "sensor.earnie_ehal_status"
STATUS_SENSOR_NAME = "earnie_ehal_status"
_LOGGER = "earnie_ha_carrier"
# [s], issue #60
DEFAULT_WATCHDOG_TIMEOUT_S = 300.0
WATCHDOG_AUTOMATION_ID = "earnie_watchdog_release_force"


def entity_placeholder(ehal_id: str) -> str:
    """``ENTITY_*`` placeholder for a qualified EHAL ID (no real entity_ids)."""
    text = re.sub(r"[^A-Za-z0-9]+", "_", str(ehal_id).strip()).strip("_")
    return f"ENTITY_{text}" if text else "ENTITY_unknown"


def set_value_action(entity: str) -> str:
    """Templated HA ``set_value`` action in the domain of the target entity."""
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


# SG-Ready 2 = normal; store target 0 = none; room offset 0 = none; source select 0 = grid
MODE_FAIL_SAFE_VALUES: dict[str, int] = {
    "set_sg_ready_state": 2,
    "set_temperature_heat_storage_target": 0,
    "set_temperature_room_offset": 0,
    "set_ess_source_select": 0,
}
ESS_MODE_KIND = "set_ess_mode"


def _mode_fail_safe_ids(writes: list[Signal]) -> list[str]:
    return [
        s.ehal_id
        for s in writes
        if field_kind(s.ehal_id) in MODE_FAIL_SAFE_VALUES or field_kind(s.ehal_id) == ESS_MODE_KIND
    ]


def _sibling_id(ehal_id: str, kind: str) -> str:
    scope, sep, _ = str(ehal_id).rpartition(".")
    return f"{scope}{sep}{kind}"


_ESS_MODE_INPUT_KINDS = ("set_ess_active_power", "set_ess_discharge_power_limit")


def ess_mode_id_for(ehal_id: str) -> str | None:
    """The battery's mode ID when ``ehal_id`` is an input of ``ess_mode_fail_safe``."""
    if field_kind(ehal_id) not in _ESS_MODE_INPUT_KINDS:
        return None
    return _sibling_id(ehal_id, ESS_MODE_KIND)


def ess_mode_fail_safe(mode_id: str, values: dict[str, float]) -> int:
    """Battery mode the watchdog writes, matching the fail-safe power and discharge limit values."""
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
    return map_ess_setpoints(mode, 0.0, 0.0, 0.0)[3]


def mode_fail_safe_value(
    ehal_id: str, values: dict[str, float], boolean_invert: dict[str, str]
) -> int:
    """Watchdog value of a mode signal as HA gets it (``boolean_invert`` applied)."""
    from integrations.ha_adapter_core import BOOLEAN_INVERT_FIELDS, apply_boolean_invert

    kind = field_kind(ehal_id)
    if kind == ESS_MODE_KIND:
        return ess_mode_fail_safe(ehal_id, values)
    value = MODE_FAIL_SAFE_VALUES[kind]
    if kind in BOOLEAN_INVERT_FIELDS:
        mode = boolean_invert.get(kind)
        value = int(apply_boolean_invert(value, mode))
    return value
