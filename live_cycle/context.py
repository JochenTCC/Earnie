"""Run context and phase results of one optimization cycle (``main._main_cycle``).

Plain containers: each phase returns one, the orchestrator passes it on explicitly. No
defaults that could stand in for a missing value, no logic.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from runtime_store.cycle_timing import CycleTimer


@dataclass(frozen=True)
class CycleRun:
    """How this cycle runs: trigger, timer and early-start tick (P0)."""

    run_trigger: str
    timing: CycleTimer
    tick: datetime | None
    out_of_band: bool
    early_start: bool


@dataclass(frozen=True)
class CycleInputs:
    """Inputs read before planning (P1–P6).

    ``reported_soc`` is the SoC as ``read_ess_soc`` returned it (not converted); the
    plausibility check (P7) may correct it.
    """

    reported_soc: Any
    soc_by_id: dict | None
    planning_window: Any
    optimization_matrix: list
    pv_forecast_sources: Any
    pv_forecast_primary: Any
    pv_forecast_kw_for_log: float
    sunrise_soc_min_index: Any
    live_power: dict | None
    flex_kw_for_matrix: dict[str, float]
    pv_snow_log: Any


@dataclass(frozen=True)
class ConsumerSetup:
    """Consumers of this cycle with their targets and thermal state (P8)."""

    current_hour: int
    targets: dict
    live_consumers: list
    absent_status: dict
    thermal_observability: list
    # Every live consumer before the absent-mode filter: the measurement for
    # cons_data covers them all, otherwise a skipped consumer's load is booked
    # as baseload and planned again as unnamed Grundlast.
    measured_consumers: list


@dataclass(frozen=True)
class PreparedPlan:
    """Everything the solve needs besides the inputs (P10)."""

    optimization_matrix: list
    targets: dict
    charging_contexts: dict
    filter_contexts: Any
    consumer_remaining: dict
    delivery_plausibility: dict
    telemetry: dict | None
    battery_params: Any
    active_reserves: list
    min_soc_cycle: Any
    standby_packs: list
    standby_plans: dict
    export_ctx: dict
    import_ctx: dict


@dataclass(frozen=True)
class SolveResult:
    """MILP decision for slot 0 and the plan (P11)."""

    mode: Any
    target_power: Any
    target_soc: Any
    consumer_powers: dict
    consumer_pv_follow: dict
    milp_plan: Any
    urgent_obs: Any
    solve_log: list


@dataclass(frozen=True)
class ControlDecision:
    """Control values derived from the plan (P14a); mode / power / SoC after the device floor."""

    mode: Any
    target_power: Any
    target_soc: Any
    plant_curtail_kw: float
    heat_storage_targets: dict
    heat_forced_charge: frozenset
    export_cap: Any
    primary_battery: dict
    battery_plan_kw: Any
    automatik_discharge_cap: float | None
    # HeatControl P6: room offset per heat pump (K); a heat pump without one gets 0.
    room_offsets: dict


@dataclass(frozen=True)
class PowerstationSetpoints:
    """Powerstation charge and source setpoints of slot 0 and their write records (P14b)."""

    phys_charge: dict
    standby_sources: dict
    writes: Any


@dataclass(frozen=True)
class SetpointWrites:
    """Write records of the backend dispatch (P14d); ``None`` where nothing was sent."""

    ehal_writes: list[dict] | None
    loxone_writes: list[dict] | None


@dataclass(frozen=True)
class LiveMeasurement:
    """Live power and measured flexible loads after the writes (P14f)."""

    live_power: dict | None
    total_kw: float | None
    flex_kw: dict
    flex_chart_kw: dict
    measured_ids: set[str]
    booking_kw: dict
    """Live power per consumer for the delivery booking (``register_consumer_delivery``)."""


@dataclass(frozen=True)
class SavingsForecast:
    """Savings forecast of the sent plan (P15); ``None`` values when there is none."""

    horizon_schedule: Any
    savings_info: dict | None
    savings_snapshot: dict | None


@dataclass(frozen=True)
class CycleOutputs:
    """What persistence needs besides the phase results.

    The orchestrator's own values (SoC to plan with, closed interval, PV delta, recorder
    token) and the sent snapshot and delivery registration of the writes (P14g–h).
    """

    current_soc: Any
    closed_interval: dict | None
    pv_delta: float
    recorder_token: Any
    loxone_sent: dict
    delivery_compliance: Any
