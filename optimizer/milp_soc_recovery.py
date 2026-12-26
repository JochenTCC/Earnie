"""Start SoC outside the battery's limits."""
from __future__ import annotations

import pulp

from .milp_horizon_types import _GridBatteryVars
from .reserve_price_floor import BASE_MIN_SOC_KEY as VIRTUAL_RESERVE_BASE_MIN_SOC_KEY

_ENERGY_TOLERANCE_KWH = 1e-9


def _add_one_sided_recovery(
    prob: pulp.LpProblem,
    slug: str,
    energy: list,
    locked_power: list,
    *,
    e_start: float,
    e_limits: list[float],
    below: bool,
    due_slot: int | None = None,
) -> None:
    side = "low" if below else "high"
    recovered = [
        pulp.LpVariable(f"soc_recovered_{side}_{slug}_{t}", cat=pulp.LpBinary)
        for t in range(len(energy))
    ]
    for t, e_var in enumerate(energy):
        e_limit = e_limits[t]
        if below:
            e_var.lowBound = e_start
            prob += (
                e_var >= e_start + (e_limit - e_start) * recovered[t],
                f"soc_recovery_{side}_{slug}_{t}",
            )
        else:
            e_var.upBound = e_start
            prob += (
                e_var <= e_start - (e_start - e_limit) * recovered[t],
                f"soc_recovery_{side}_{slug}_{t}",
            )
        max_power = float(locked_power[t].upBound)
        if t == 0:
            prob += locked_power[t] <= 0.0, f"soc_recovery_lock_{side}_{slug}_{t}"
            continue
        prob += recovered[t] >= recovered[t - 1], f"soc_recovery_keep_{side}_{slug}_{t}"
        prob += (
            locked_power[t] <= max_power * recovered[t - 1],
            f"soc_recovery_lock_{side}_{slug}_{t}",
        )
    if due_slot is not None:
        prob += recovered[due_slot] == 1, f"soc_recovery_due_{side}_{slug}"


def add_soc_recovery_constraints(
    prob: pulp.LpProblem,
    grid_vars: _GridBatteryVars,
    e_init_by_ess: dict[str, float],
) -> dict[str, tuple[float, float]]:
    """Add the recovery constraints; returns (lowest, highest) SoC (%) per battery outside its limits."""
    widened: dict[str, tuple[float, float]] = {}
    for ess_id in grid_vars.ess_ids:
        params = grid_vars.battery_params_by_id[ess_id]
        capacity = float(params.get("battery_capacity_kwh") or 0.0)
        if capacity <= 0.0:
            continue
        energy = grid_vars.e_batt_by_ess[ess_id]
        if not energy:
            continue
        lows = [float(e.lowBound) for e in energy]
        highs = [float(e.upBound) for e in energy]
        e_max = max(highs)
        base_min_soc = params.get(VIRTUAL_RESERVE_BASE_MIN_SOC_KEY)
        e_min = (
            float(base_min_soc) / 100.0 * capacity if base_min_soc is not None else min(lows)
        )
        e_start = float(e_init_by_ess[ess_id])
        slug = ess_id.replace("-", "_")
        if e_start < e_min - _ENERGY_TOLERANCE_KWH:
            due_slot = next(
                (t for t, low in enumerate(lows) if low > e_min + _ENERGY_TOLERANCE_KWH),
                None,
            )
            _add_one_sided_recovery(
                prob,
                slug,
                energy,
                grid_vars.p_discharge_by_ess[ess_id],
                e_start=e_start,
                e_limits=lows,
                below=True,
                due_slot=due_slot,
            )
        elif e_start > e_max + _ENERGY_TOLERANCE_KWH:
            _add_one_sided_recovery(
                prob,
                slug,
                energy,
                grid_vars.p_charge_by_ess[ess_id],
                e_start=e_start,
                e_limits=highs,
                below=False,
            )
        else:
            continue
        start_percent = e_start / capacity * 100.0
        widened[ess_id] = (
            min(e_min / capacity * 100.0, start_percent),
            max(e_max / capacity * 100.0, start_percent),
        )
    return widened
