"""EHAL field lists for mapping and adapters, independent of the hub."""
from __future__ import annotations

TELEMETRY_REQUIRED: tuple[str, ...] = (
    "sens_grid_power_active",
)

TELEMETRY_ESS_SOC_KIND: tuple[str, ...] = ("sens_ess_soc",)

TELEMETRY_OPTIONAL_CORE: tuple[str, ...] = (
    "sens_ess_power",
    "sens_evcs_active_power",
    "sens_power_consumers",
    "get_grid_export_power_limit",
    "get_ess_soc_min",
    "get_ess_soc_max",
    "get_ess_max_charge_power",
    "get_ess_max_discharge_power",
)

TELEMETRY_OPTIONAL_HA: tuple[str, ...] = TELEMETRY_OPTIONAL_CORE

TELEMETRY_OPTIONAL_STATIC_HUB: tuple[str, ...] = (
    "sens_ess_power",
    "sens_evcs_active_power",
    "sens_power_consumers",
    "sens_temperature_outside",
    "sens_absent_mode",
    "get_grid_export_power_limit",
    "get_ess_soc_min",
    "get_ess_soc_max",
    "get_ess_max_charge_power",
    "get_ess_max_discharge_power",
)

TELEMETRY_BINARY_OPTIONAL: tuple[str, ...] = (
    "sens_absent_mode",
)

TELEMETRY_ENERGY_OPTIONAL: tuple[str, ...] = (
    "sens_pv_energy",
    "sens_grid_energy_import",
    "sens_grid_energy_export",
)

# Numeric values of ``set_evcs_mode`` on number-only backends.
EVCS_MODE_VALUES: dict[str, float] = {"off": 0.0, "pv": 1.0, "now": 2.0}

SETPOINT_FIELDS: tuple[str, ...] = (
    "set_ess_active_power",
    "set_ess_charge_power_limit",
    "set_ess_discharge_power_limit",
    "set_ess_mode",
    "set_ess_source_select",
    "set_ess_target_soc",
    "set_ess_min_soc",
    "set_evcs_max_current",
    "set_evcs_mode",
    "set_grid_export_power_limit",
)

HA_MAP_FIELDS: tuple[str, ...] = (
    TELEMETRY_REQUIRED
    + TELEMETRY_ESS_SOC_KIND
    + TELEMETRY_OPTIONAL_HA
    + TELEMETRY_BINARY_OPTIONAL
    + TELEMETRY_ENERGY_OPTIONAL
    + SETPOINT_FIELDS
)

STATIC_HUB_MAP_FIELDS: tuple[str, ...] = (
    TELEMETRY_REQUIRED
    + TELEMETRY_ESS_SOC_KIND
    + TELEMETRY_OPTIONAL_STATIC_HUB
    + SETPOINT_FIELDS
)

TELEMETRY_OPTIONAL_LOXONE = TELEMETRY_OPTIONAL_STATIC_HUB
LOXONE_MAP_FIELDS = STATIC_HUB_MAP_FIELDS
