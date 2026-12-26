"""Home Assistant adapter core: config, errors, constants and helpers."""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from ehal.ess_fields import ess_field, is_plant_flat_ess_field, parse_ess_entity_scoped
from integrations.ha_units import to_ehal

logger = logging.getLogger("integrations.ha_adapter")

# Modes: ehal (identity) or invert (0↔1, on↔off)
BOOLEAN_INVERT_FIELDS = frozenset({"set_ess_source_select"})
_NONNEG_TELEMETRY = frozenset(
    {
        "sens_evcs_active_power",
        "sens_power_consumers",
        "get_ess_max_charge_power",
        "get_ess_max_discharge_power",
        "sens_inv_power_pv",
    }
)


@dataclass
class _HaWriteOutcome:
    failed: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)
    hub_status: str | None = None
    skipped: list[str] = field(default_factory=list)
    unconfigured: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class HaConfig:
    base_url: str
    token: str
    adapter_id: str
    entities: dict[str, str] = field(default_factory=dict)
    sign: dict[str, str] = field(default_factory=dict)
    # per field: ehal (default) or invert (0↔1)
    boolean_invert: dict[str, str] = field(default_factory=dict)
    timeout_sec: float = 10.0
    ha_ess_force: dict[str, Any] | None = None
    transport: str = "push"
    push_read_qids: dict[str, str] = field(default_factory=dict)
    setpoint_qids: dict[str, str] = field(default_factory=dict)
    live_battery_id: str = ""

    def battery_field(self, kind: str) -> str:
        """``ess.<live battery>.<kind>`` for a bare ESS kind, any other field unchanged."""
        if (
            not self.live_battery_id
            or kind in self.entities
            or kind == "set_ess_source_select"
            or not is_plant_flat_ess_field(kind)
        ):
            return kind
        return ess_field(self.live_battery_id, kind)

    def live_battery_entities(self) -> dict[str, str]:
        """``entities`` without those of other batteries and powerstations."""
        if not self.live_battery_id:
            return self.entities
        return {
            key: value
            for key, value in self.entities.items()
            if (parse_ess_entity_scoped(key) or (self.live_battery_id,))[0] == self.live_battery_id
        }


def apply_boolean_invert(value: float | int | bool, mode: str | None) -> float:
    """Map EHAL 0/1 through optional invert for HA switch/binary polarity."""
    numeric = 1.0 if bool(float(value)) else 0.0
    if str(mode or "ehal").strip().lower() == "invert":
        return 0.0 if numeric >= 0.5 else 1.0
    return numeric


class HaHttpError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _utc_ts() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def apply_sign(value: float, mode: str | None) -> float:
    """Apply configured sign mode: ehal (noop) or negate."""
    if str(mode or "ehal").strip().lower() == "negate":
        return -float(value)
    return float(value)


def _parse_ha_number(state: str) -> float:
    text = str(state).strip().replace(",", ".")
    if text.lower() in ("", "unavailable", "unknown", "none"):
        raise ValueError(f"HA state is not numeric: {state!r}")
    return float(text)


def parse_ha_field_value(field_name: str, state: str, *, unit: str | None) -> float:
    """HA state in the EHAL base unit; ``UnitMismatchError`` if the unit is of another quantity."""
    return to_ehal(field_name, _parse_ha_number(state), unit)


def entity_domain(entity_id: str) -> str:
    return str(entity_id).split(".", 1)[0].strip().lower()


def _safe_json_or_text(response: Any) -> Any:
    try:
        return response.json()
    except ValueError:
        return getattr(response, "text", None)
