"""Per-phase grid meter fields ``grid.meter.<kind>`` (device detection, dev only).
V line-to-neutral, A, W (+ = import), var, power factor; internal doc ``nilm-grid-phase-logging``.
"""
from __future__ import annotations

from ehal.qualified_ids import field_kind, qualified_grid_id

PHASES: tuple[str, ...] = ("l1", "l2", "l3")

GRID_PHASE_KINDS: tuple[str, ...] = (
    *(f"sens_grid_voltage_{p}" for p in PHASES),
    *(f"sens_grid_current_{p}" for p in PHASES),
    *(f"sens_grid_power_active_{p}" for p in PHASES),
    "sens_grid_power_reactive",
    "sens_grid_power_factor",
)

GRID_PHASE_LOG_KINDS: tuple[str, ...] = ("sens_grid_power_active",) + GRID_PHASE_KINDS


def grid_phase_ids() -> tuple[str, ...]:
    """Qualified exchange IDs (``grid.meter.<kind>``) of the per-phase fields."""
    return tuple(qualified_grid_id(kind) for kind in GRID_PHASE_KINDS)


def grid_phase_log_ids() -> frozenset[str]:
    """Qualified IDs written to the device-detection log (per-phase + total power)."""
    return frozenset(qualified_grid_id(kind) for kind in GRID_PHASE_LOG_KINDS)


def is_grid_phase_kind(field: str) -> bool:
    return field_kind(field) in GRID_PHASE_KINDS
