"""TypedDict models mirroring share/ehal/*.schema.json (schema_version 4)."""

from __future__ import annotations

from typing import NotRequired, TypedDict

EHAL_SCHEMA_VERSION = 4

# Legacy M1 unprefixed telemetry names — rejected, no longer remapped to §C.
# Flat plant SoC is also rejected: use ess.{id}.sens_ess_soc.
REMOVED_TELEMETRY_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "grid_power_active",
        "pv_production_active",
        "ess_soc",
        "ess_power",
        "evcs_active_power",
        "sens_ess_soc",
    }
)


class EhalEnvelope(TypedDict):
    schema_version: int
    ts: str
    adapter_id: str


class EhalTelemetry(TypedDict):
    schema_version: int
    ts: str
    adapter_id: str
    sens_grid_power_active: float
    sens_ess_power: NotRequired[float | None]
    sens_evcs_active_power: NotRequired[float | None]
    sens_power_consumers: NotRequired[float | None]
    sens_evcs_connected: NotRequired[bool | None]
    sens_evcs_soc_act: NotRequired[float | None]
    get_evcs_nominal_current: NotRequired[float | None]
    sens_evcs_bat_capacity: NotRequired[float | None]
    get_evcs_ready_by_time: NotRequired[str | None]
    get_evcs_limit_soc: NotRequired[float | None]
    get_evcs_soc_min_immediate: NotRequired[float | None]
    get_grid_export_power_limit: NotRequired[float | None]
    get_ess_soc_min: NotRequired[float | None]
    get_ess_soc_max: NotRequired[float | None]
    get_ess_max_charge_power: NotRequired[float | None]
    get_ess_max_discharge_power: NotRequired[float | None]
    sens_inv_power_ac: NotRequired[float | None]
    sens_inv_power_pv: NotRequired[float | None]
    get_inv_max_ac_power: NotRequired[float | None]
    get_inv_max_pv_power: NotRequired[float | None]


class EhalSetpoint(TypedDict):
    schema_version: int
    ts: str
    adapter_id: str
    set_ess_active_power: NotRequired[float]
    set_ess_charge_power_limit: NotRequired[float]
    set_ess_discharge_power_limit: NotRequired[float]
    set_ess_mode: NotRequired[str | float]
    set_ess_source_select: NotRequired[float]
    set_ess_target_soc: NotRequired[float]
    set_ess_min_soc: NotRequired[float]
    set_evcs_max_current: NotRequired[float]
    set_evcs_mode: NotRequired[str]
    set_grid_export_power_limit: NotRequired[float]
    set_inv_ac_power_limit: NotRequired[float]


class EhalCapabilities(TypedDict):
    schema_version: int
    ts: str
    adapter_id: str
    supports_ess_write: bool
    supports_evcs_current: bool
    supports_ess_source_select: NotRequired[bool]
    supports_inv_power_limit: NotRequired[bool]


class EhalWriteError(TypedDict):
    schema_version: int
    ts: str
    adapter_id: str
    failed_fields: list[str]
    message: str
    retryable: bool
    hub_status: NotRequired[str | None]


def canonicalize_ha_entity_keys(
    entities: dict[str, str],
    *,
    keep_empty: bool = False,
) -> dict[str, str]:
    """Validate HA entity keys: §C names only; legacy unprefixed names raise."""
    removed = sorted(
        str(key) for key in entities if str(key) in REMOVED_TELEMETRY_FIELD_NAMES
    )
    if removed:
        raise ValueError(
            "Kritischer Konfigurationsfehler: entfernte EHAL-Feldnamen "
            f"{', '.join(removed)} — kanonische §C-Namen (sens_*/set_*/get_*) verwenden; "
            "SoC nur als ess.{id}.sens_ess_soc."
        )
    out: dict[str, str] = {}
    for key, value in entities.items():
        name = str(value or "").strip()
        if name or keep_empty:
            out[str(key)] = name
    return out
