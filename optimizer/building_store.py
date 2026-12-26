"""The building as a store (HeatControl P6): comfort band, capacity and charge rate.

Design: internal doc heat-control-sg-ready § 8.8. Shared by the Szenarien-Explorer
(``optimizer.hp_store``) and Live (``optimizer.thermal_live_building``); the level itself is
``optimizer.thermal_store_model.add_building_level``.

- **Comfort band** (O3, decided 2026-12-15): ``comfort_below_k`` / ``comfort_above_k`` around
  ``target_temp_c`` in the house's ``thermal`` block, constant over the day. Both 0 (the
  default): no building level, everything as before.
- **Participating rooms:** ``comfort_area_share`` of the living area takes part; capacity,
  envelope loss, need and charge rate scale with it, the time constant ``C / H`` does not.
- **Charge rate** (decided 2026-12-15): the heat into the participating rooms is capped by the
  heat pump's heat power (input power × COP) × the share: the emitters are sized for that load.
  ``building_charge_max_kw`` is the one place of the rule, so a tighter rate (a study, a later
  calibration from the room sensor) replaces this function only.
"""
from __future__ import annotations

from dataclasses import dataclass

from optimizer.thermal_house import house_capacity_kwh_per_k


@dataclass(frozen=True)
class ComfortBand:
    below_k: float
    above_k: float
    area_share: float

    @property
    def width_k(self) -> float:
        return self.below_k + self.above_k


def comfort_band(thermal: dict) -> ComfortBand | None:
    """The house's comfort band for Earnie, None when it is off (both sides 0)."""
    from house_config.profile_schema_defaults import house_thermal_default

    def number(key: str) -> float:
        raw = thermal.get(key)
        return float(house_thermal_default(key) if raw in (None, "") else raw)

    below, above = number("comfort_below_k"), number("comfort_above_k")
    share = number("comfort_area_share")
    if below < 0.0 or above < 0.0:
        raise ValueError(
            f"Komfortband darf nicht negativ sein (kälter {below:g} K, wärmer {above:g} K)."
        )
    from house_config.house_thermal import COMFORT_AREA_SHARE_MIN

    if not COMFORT_AREA_SHARE_MIN <= share <= 1.0:
        raise ValueError(
            f"comfort_area_share muss zwischen {COMFORT_AREA_SHARE_MIN:g} und 1 liegen "
            f"(ist {share:g})."
        )
    if below + above <= 0.0:
        return None
    return ComfortBand(below_k=below, above_k=above, area_share=share)


def building_capacity_kwh_per_k(thermal: dict, band: ComfortBand) -> float:
    """Heat capacity [kWh/K] of the participating rooms (living area × building mass × share)."""
    living = float(thermal.get("living_area_m2", 0.0) or 0.0)
    capacity = house_capacity_kwh_per_k(living, thermal.get("building_mass")) * band.area_share
    if capacity <= 0.0:
        raise ValueError(
            "Komfortband (Gebäude als Speicher) braucht eine Wohnfläche > 0 und eine Bauweise."
        )
    return capacity


def building_charge_max_kw(heat_power_kw: float, band: ComfortBand) -> float:
    """Most heat [kW] the emitters put into the participating rooms: the heat pump's heat power."""
    return max(0.0, float(heat_power_kw)) * band.area_share


def building_leak_per_slot(heat_loss_kw_per_k: float, capacity_kwh_per_k: float, dt_h: float,
                           band: ComfortBand) -> float:
    """Leak per slot of the participating rooms: Δt × H × share / C (C is already scaled)."""
    if heat_loss_kw_per_k <= 0.0:
        raise ValueError(
            "Gebäude als Speicher braucht den Wärmeverlust des Hauses H > 0 "
            f"(ist {heat_loss_kw_per_k:g} kW/K)."
        )
    leak = float(dt_h) * float(heat_loss_kw_per_k) * band.area_share / capacity_kwh_per_k
    if not 0.0 <= leak < 1.0:
        raise ValueError(
            f"Gebäude als Speicher: Verlust je Slot {leak:g} ist nicht in [0, 1) "
            f"(H {heat_loss_kw_per_k:g} kW/K, C {capacity_kwh_per_k:g} kWh/K)."
        )
    return leak
