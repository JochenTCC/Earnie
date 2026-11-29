"""Battery η and standby metrics for Analyse Verbrauch & Kosten."""
from __future__ import annotations

import math
from dataclasses import dataclass

from ui.consumer_cost_analysis_data import SLOT_DURATION_HOURS, PeriodTotals


def measured_battery_efficiency(
    charge_kwh: float, discharge_kwh: float
) -> float | None:
    """η = sqrt(E_discharge / E_charge); None if either energy is not positive."""
    charge = float(charge_kwh)
    discharge = float(discharge_kwh)
    if charge <= 0.0 or discharge <= 0.0:
        return None
    return math.sqrt(discharge / charge)


def configured_standby_kwh(standby_power_kw: float, slot_count: int) -> float:
    """HK standby energy for the window: standby_power_kw × hours."""
    power = max(0.0, float(standby_power_kw or 0.0))
    slots = max(0, int(slot_count))
    return round(power * slots * SLOT_DURATION_HOURS, 4)


def residual_standby_kwh(
    charge_kwh: float,
    discharge_kwh: float,
    eta_nominal: float,
) -> float:
    """Standby residual B after peeling roundtrip with nominal η.

    B = max(0, E_charge × η_nom² − E_discharge). Invalid η → no peel (η² = 0).
    """
    charge = float(charge_kwh)
    discharge = float(discharge_kwh)
    eta = float(eta_nominal)
    eta_sq = eta * eta if eta > 0.0 else 0.0
    return round(max(0.0, charge * eta_sq - discharge), 4)


def standby_diff_significant(
    a_kwh: float,
    b_kwh: float,
    *,
    threshold: float = 0.20,
) -> bool:
    """True when relative |A−B|/max(A,B) exceeds threshold (both sides matter)."""
    a = float(a_kwh)
    b = float(b_kwh)
    peak = max(a, b, 0.0)
    if peak <= 1e-12:
        return False
    return abs(a - b) / peak > float(threshold)


def recommended_standby_power_kw(standby_b_kwh: float, slot_count: int) -> float | None:
    """Implied HK standby_power_kw from residual B ÷ window hours."""
    slots = max(0, int(slot_count))
    hours = slots * SLOT_DURATION_HOURS
    if hours <= 1e-12:
        return None
    return round(max(0.0, float(standby_b_kwh)) / hours, 4)


def stored_energy_delta_kwh(
    soc_start_percent: float | None,
    soc_end_percent: float | None,
    capacity_kwh: float | None,
) -> float | None:
    """Change of the stored energy over the window; None without both SoCs or a capacity."""
    if soc_start_percent is None or soc_end_percent is None:
        return None
    capacity = float(capacity_kwh or 0.0)
    if capacity <= 0.0:
        return None
    return round((float(soc_end_percent) - float(soc_start_percent)) / 100.0 * capacity, 4)


def cycled_energies_kwh(
    charge_kwh: float,
    discharge_kwh: float,
    stored_delta_kwh: float | None,
    eta_nominal: float,
) -> tuple[float, float]:
    """Charge and discharge that took part in roundtrips within the window.

    A rising SoC keeps part of the charge in the battery: ``ΔE / η`` of the charge
    (AC side) is no loss. A falling SoC fed part of the discharge from the stock at
    the window start: ``|ΔE| · η`` of the discharge (AC side) was not charged here.
    Both use the nominal path η. Without a stored delta the energies stay as measured.
    """
    charge = max(0.0, float(charge_kwh))
    discharge = max(0.0, float(discharge_kwh))
    if stored_delta_kwh is None:
        return charge, discharge
    delta = float(stored_delta_kwh)
    eta = float(eta_nominal)
    if delta >= 0.0:
        if eta <= 0.0:
            return charge, discharge
        return max(0.0, charge - delta / eta), discharge
    return charge, max(0.0, discharge + delta * max(eta, 0.0))


@dataclass(frozen=True)
class BatteryPeriodMetrics:
    """Measured η plus configured (A) and residual (B) standby for a window.

    ``charge_kwh`` / ``discharge_kwh`` are the measured battery energies (before the flow
    allocation of the chart); η and B use them minus ``stored_delta_kwh`` (None: no SoC
    at both window edges, so no SoC correction). ``clipped_discharge_kwh`` is measured
    discharge the chart flows leave out because PV and grid already cover the load.
    """

    eta_measured: float | None
    eta_nominal: float
    standby_a_kwh: float
    standby_b_kwh: float
    standby_nominal_kw: float
    recommended_standby_kw: float | None
    standby_hint: bool
    charge_kwh: float
    discharge_kwh: float
    stored_delta_kwh: float | None
    soc_start_percent: float | None
    soc_end_percent: float | None
    clipped_discharge_kwh: float


def build_battery_period_metrics(
    totals: PeriodTotals,
    *,
    eta_nominal: float,
    standby_power_kw: float,
    capacity_kwh: float | None,
) -> BatteryPeriodMetrics:
    """Derive chart/caption metrics from period totals and live HK params."""
    charge = float(totals.battery_power_charge_kwh)
    discharge = float(totals.battery_power_discharge_kwh)
    eta_nom = float(eta_nominal)
    standby_kw = max(0.0, float(standby_power_kw or 0.0))
    stored = stored_energy_delta_kwh(
        totals.soc_start_percent, totals.soc_end_percent, capacity_kwh
    )
    cycled_charge, cycled_discharge = cycled_energies_kwh(
        charge, discharge, stored, eta_nom
    )
    standby_a = configured_standby_kwh(standby_kw, totals.slot_count)
    standby_b = residual_standby_kwh(cycled_charge, cycled_discharge, eta_nom)
    return BatteryPeriodMetrics(
        eta_measured=measured_battery_efficiency(cycled_charge, cycled_discharge),
        eta_nominal=eta_nom,
        standby_a_kwh=standby_a,
        standby_b_kwh=standby_b,
        standby_nominal_kw=standby_kw,
        recommended_standby_kw=recommended_standby_power_kw(
            standby_b, totals.slot_count
        ),
        standby_hint=standby_diff_significant(standby_a, standby_b),
        charge_kwh=round(charge, 4),
        discharge_kwh=round(discharge, 4),
        stored_delta_kwh=stored,
        soc_start_percent=totals.soc_start_percent if stored is not None else None,
        soc_end_percent=totals.soc_end_percent if stored is not None else None,
        clipped_discharge_kwh=round(
            max(0.0, discharge - float(totals.battery_discharge_kwh)), 4
        ),
    )
