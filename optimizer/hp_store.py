"""SE: how far a heat pump may shift its heat against the year model, per slot and across windows.

The MILP may move a heat pump's day energy inside its window. Without a limit any store, and no
store at all, allowed the same shift. Here the heat the pump (and a heating rod beside it) delivers
fills a level, the year model's heat of the slot empties it, and the level stays between 0 and the
capacity on every slot of the book (``optimizer.thermal_store_model``, shared with Live):

- with a store: the store's band, volume × (tolerance + boost) (``heat_storage``), with the
  store's leak (``heat_loss_kw_per_k``) toward the middle of the normal band. The house is a
  passive level (HeatControl P4, design § 8.6 D1): Earnie cannot charge it before P6, so its
  comfort band no longer adds capacity.
- without a store: the house's mass, ``house_capacity_kwh_per_k`` (living area × building mass) ×
  the comfort band ``house_tolerance_c``; the pump heats the house directly. No leak yet.
- with the comfort band for Earnie (HeatControl P6, ``optimizer.building_store``,
  ``comfort_below_k`` / ``comfort_above_k``): beside a store the house is a second, leaky level
  (``HpHouseBalance``); its need is the year model's heat less the hot water, the store's drain
  keeps it, and the MILP moves heat between the two within the charge rate. Without a store the
  one level is the comfort band (participating rooms × band); the house leaks only above the
  target (a lower room temperature is no shift). The L2 rules and the carry between windows split the heat by one rule
  (``next_hp_levels_kwh``): the store holds its reference level, the house takes what is above
  it and gives heat back only when the store would run empty.

Without carried level the window starts at the reference level: a pump that follows the year
model stays there.

The pump's heat per kWh of electricity follows the slot (SUSI P7, stage 3): ``cop`` per slot is
the year model's COP of that hour (``HouseYearResult.hourly_cop``), the same for the drain
(model electricity × COP) and for the pump's heat in the MILP, so heat made in a warm slot
costs less electricity. Sources without a COP by the hour (direct electric heating, a measured
profile CSV, the HDD path) carry their constant efficiency in every slot.

The SE carries the level from window to window like the SoC. Live builds its own store level
from the measured store (``thermal_live_store``) and never reads this module. The reference
rules of L2 keep the same balance (``sim_reference_flex.RuleHpStore``, rule-based-reference § 4.8).
"""
from __future__ import annotations

from dataclasses import dataclass

from optimizer.building_store import (
    ComfortBand,
    building_capacity_kwh_per_k,
    building_charge_max_kw,
    building_leak_per_slot,
    comfort_band,
)
from optimizer.slot_duration import DEFAULT_DT_H
from optimizer.thermal_coupled import normalize_heat_storage
from optimizer.thermal_house import DEFAULT_HOUSE_TOLERANCE_C, house_capacity_kwh_per_k
from optimizer.thermal_model import capacity_kwh_per_k_from_volume
from optimizer.thermal_store_model import BuildingLevelModel, StoreLevelModel

# Key in the scenario settings of ``planning_scenario_scope``: heat pump id → level at the window's start.
HP_STORE_START_KEY = "_hp_store_start_kwh"
HP_STORE_CONTEXT_KEY = "hp_store_balance"
# Carried building level (HeatControl P6) in the same dict as the store's, under its own key.
_HOUSE_CARRY_SUFFIX = "::building"


def house_carry_key(hp_id: str) -> str:
    """Key of a heat pump's carried building level in ``HP_STORE_START_KEY``'s dict."""
    return f"{hp_id}{_HOUSE_CARRY_SUFFIX}"


@dataclass(frozen=True)
class HpHouseBalance:
    """The building beside a heat pump's store (HeatControl P6), SE.

    Level = heat [kWh] above the bottom of the comfort band of the participating rooms;
    ``target_kwh`` is the level at the target temperature; only the heat above it leaks. The need of
    a slot is ``share`` × (the year model's heat − the hot water of the slot): the heat that
    holds the target in normal operation. ``charge_max_kwh``: most heat per slot into the
    participating rooms (``building_charge_max_kw``).
    """

    capacity_kwh: float
    start_kwh: float
    target_kwh: float
    leak_per_slot: float
    area_share: float
    hot_water_kwh: float
    charge_max_kwh: list[float]

    def need_kwh(self, drain_kwh: list[float]) -> list[float]:
        return [self.area_share * max(0.0, float(d) - self.hot_water_kwh) for d in drain_kwh]

    def building_model(self, drain_kwh: list[float]) -> BuildingLevelModel:
        need = self.need_kwh(drain_kwh)
        return BuildingLevelModel(
            capacity_kwh=self.capacity_kwh,
            start_kwh=self.start_kwh,
            target_kwh=self.target_kwh,
            leak_per_slot=self.leak_per_slot,
            need_kwh=need,
            charge_max_kwh=list(self.charge_max_kwh[: len(need)])
            + [0.0] * max(0, len(need) - len(self.charge_max_kwh)),
        )


@dataclass(frozen=True)
class HpStoreCapacity:
    """Heat [kWh] the store's band and the house's comfort band hold."""

    store_kwh: float
    house_kwh: float

    @property
    def total_kwh(self) -> float:
        return self.store_kwh + self.house_kwh

    @property
    def level_kwh(self) -> float:
        """Capacity of the planned level: the store where there is one, else the house (D1)."""
        return self.store_kwh if self.store_kwh > 0.0 else self.house_kwh


@dataclass(frozen=True)
class HpStoreBalance:
    """``drain_kwh``: the year model's heat per slot of the matrix; ``cop``: the pump's heat per
    kWh of electricity per slot (SUSI P7).

    ``leak_per_slot`` / ``leak_ref_kwh``: the store's loss toward the middle of its normal band
    (0 without a store).
    """

    capacity_kwh: float
    start_kwh: float
    cop: list[float]
    drain_kwh: list[float]
    leak_per_slot: float = 0.0
    leak_ref_kwh: float = 0.0
    # HeatControl P6: the building as a second level beside the store (None: passive house).
    house: HpHouseBalance | None = None
    # HeatControl P6 without a store: the level is the building, its leak acts only above the
    # target (``StoreLevelModel.leak_above_ref_only``).
    leak_above_ref_only: bool = False

    def __post_init__(self) -> None:
        if len(self.cop) != len(self.drain_kwh) or any(not cop > 0.0 for cop in self.cop):
            raise ValueError(
                f"Wärmepumpen-Speicher: COP je Slot muss > 0 sein und für jeden der "
                f"{len(self.drain_kwh)} Slots vorliegen ({len(self.cop)} Werte)."
            )

    def store_model(self, drain_kwh: list[float] | None = None) -> StoreLevelModel:
        return StoreLevelModel(
            capacity_kwh=self.capacity_kwh,
            start_kwh=self.start_kwh,
            # The pump's heat enters already converted with the slot's COP (``cop``).
            efficiency=1.0,
            drain_kwh=list(self.drain_kwh if drain_kwh is None else drain_kwh),
            leak_per_slot=self.leak_per_slot,
            leak_ref_kwh=self.leak_ref_kwh,
            leak_above_ref_only=self.leak_above_ref_only,
        )

    def after_leak_kwh(self, level_kwh: float) -> float:
        """The level after one slot's leak, before heat and drain (same rule as the MILP)."""
        return leak_kwh_after(
            level_kwh, self.leak_per_slot, self.leak_ref_kwh, above_only=self.leak_above_ref_only
        )


def leak_kwh_after(level_kwh: float, leak: float, ref_kwh: float, *, above_only: bool) -> float:
    """A level after one slot's leak toward ``ref_kwh`` (above it only, for the building)."""
    if above_only:
        return level_kwh - leak * max(0.0, level_kwh - ref_kwh)
    return (1.0 - leak) * level_kwh + leak * ref_kwh


def hp_store_capacity(source: dict) -> HpStoreCapacity:
    """Store band plus house mass of a heat pump's thermal block. Neither of them fails loud."""
    thermal = source.get("thermal") or source
    storage = normalize_heat_storage(thermal.get("heat_storage"))
    store_kwh = (
        0.0
        if storage is None
        # Band below the setpoint plus the fixed boost above it (HeatControl P2).
        else capacity_kwh_per_k_from_volume(storage["volume_liters"])
        * (storage["tolerance_c"] + storage["boost_k"])
    )
    living = float(thermal.get("living_area_m2", 0.0) or 0.0)
    tol_raw = thermal.get("house_tolerance_c")
    tolerance = DEFAULT_HOUSE_TOLERANCE_C if tol_raw in (None, "") else max(0.0, float(tol_raw))
    house_kwh = house_capacity_kwh_per_k(living, thermal.get("building_mass")) * tolerance
    if store_kwh + house_kwh <= 0.0:
        raise ValueError(
            f"Wärmepumpe '{source.get('id')}': keine Speichergrenze für den Szenarien-Explorer "
            "(weder Wärmespeicher noch Wohnfläche mit Komfortband)."
        )
    return HpStoreCapacity(store_kwh=store_kwh, house_kwh=house_kwh)


def _store_leak(source: dict) -> tuple[float, float]:
    """(leak per slot, reference level [kWh]) of the store; (0, None) without a store."""
    thermal = source.get("thermal") or source
    storage = normalize_heat_storage(thermal.get("heat_storage"))
    if storage is None:
        return 0.0, None
    capacity_per_k = capacity_kwh_per_k_from_volume(storage["volume_liters"])
    leak = DEFAULT_DT_H * float(storage["heat_loss_kw_per_k"]) / capacity_per_k
    # The year model's heat already holds the loss of normal operation, which stays between the
    # band minimum and the setpoint: the leak acts on the distance from the middle of that band.
    return leak, capacity_per_k * float(storage["tolerance_c"]) / 2.0


def hp_store_balance(
    hp_id: str,
    source: dict,
    slot_energy_kwh: list[float],
    cop: list[float],
    *,
    start_levels_kwh: dict[str, float] | None,
    house_heat_loss_kw_per_k: float | None = None,
    input_power_kw: float | None = None,
) -> HpStoreBalance:
    """Balance of one heat pump over the matrix; ``slot_energy_kwh`` is its year-model electricity,
    ``cop`` its heat per kWh of electricity per slot.

    With the comfort band for Earnie (HeatControl P6) ``house_heat_loss_kw_per_k`` (the house's
    envelope H) is needed, beside a store also ``input_power_kw`` (the charge rate); missing
    either fails loud.
    """
    if len(cop) != len(slot_energy_kwh):
        raise ValueError(
            f"Wärmepumpe '{hp_id}': {len(cop)} COP-Werte für {len(slot_energy_kwh)} Slots."
        )
    thermal = source.get("thermal") or source
    band = comfort_band(thermal)
    cop_values = [float(value) for value in cop]
    drain = [float(kwh) * float(value) for kwh, value in zip(slot_energy_kwh, cop)]
    carried_levels = start_levels_kwh or {}
    if band is not None and normalize_heat_storage(thermal.get("heat_storage")) is None:
        return _house_only_comfort_balance(
            hp_id, thermal, band, cop_values, drain, carried_levels, house_heat_loss_kw_per_k
        )
    capacity = hp_store_capacity(source).level_kwh
    leak, ref = _store_leak(source)
    reference = capacity / 2.0 if ref is None else min(ref, capacity)
    carried = carried_levels.get(hp_id)
    start = reference if carried is None else min(max(0.0, float(carried)), capacity)
    house = None
    if band is not None:
        house = _house_beside_store(
            hp_id, thermal, band, cop_values, carried_levels, house_heat_loss_kw_per_k,
            input_power_kw,
        )
    return HpStoreBalance(
        capacity_kwh=capacity,
        start_kwh=start,
        cop=cop_values,
        drain_kwh=drain,
        leak_per_slot=leak,
        leak_ref_kwh=reference,
        house=house,
    )


def _require_heat_loss(hp_id: str, heat_loss_kw_per_k: float | None) -> float:
    if heat_loss_kw_per_k is None or float(heat_loss_kw_per_k) <= 0.0:
        raise ValueError(
            f"Wärmepumpe '{hp_id}': Komfortband (Gebäude als Speicher) braucht den "
            "Wärmeverlust des Hauses H."
        )
    return float(heat_loss_kw_per_k)


def _house_level_start(
    key: str, carried_levels: dict[str, float], target: float, capacity: float
) -> float:
    """The carried level under ``key`` inside the band, else the target's level."""
    carried = carried_levels.get(key)
    return target if carried is None else min(max(0.0, float(carried)), capacity)


def _house_only_comfort_balance(
    hp_id: str,
    thermal: dict,
    band: ComfortBand,
    cop: list[float],
    drain: list[float],
    carried_levels: dict[str, float],
    heat_loss_kw_per_k: float | None,
) -> HpStoreBalance:
    """No store: the one level is the comfort band of the participating rooms, with their leak."""
    per_k = building_capacity_kwh_per_k(thermal, band)
    leak = building_leak_per_slot(
        _require_heat_loss(hp_id, heat_loss_kw_per_k), per_k, DEFAULT_DT_H, band
    )
    capacity = per_k * band.width_k
    target = per_k * band.below_k
    return HpStoreBalance(
        capacity_kwh=capacity,
        start_kwh=_house_level_start(hp_id, carried_levels, target, capacity),
        cop=cop,
        drain_kwh=drain,
        leak_per_slot=leak,
        leak_ref_kwh=target,
        leak_above_ref_only=True,
    )


def _house_beside_store(
    hp_id: str,
    thermal: dict,
    band: ComfortBand,
    cop: list[float],
    carried_levels: dict[str, float],
    heat_loss_kw_per_k: float | None,
    input_power_kw: float | None,
) -> HpHouseBalance:
    from data.heating_need import warm_water_kwh_week

    if input_power_kw is None or float(input_power_kw) <= 0.0:
        raise ValueError(
            f"Wärmepumpe '{hp_id}': Komfortband (Gebäude als Speicher) braucht die "
            "Leistung der Wärmepumpe."
        )
    per_k = building_capacity_kwh_per_k(thermal, band)
    leak = building_leak_per_slot(
        _require_heat_loss(hp_id, heat_loss_kw_per_k), per_k, DEFAULT_DT_H, band
    )
    capacity = per_k * band.width_k
    target = per_k * band.below_k
    persons = int(thermal.get("persons", 2) or 2)
    return HpHouseBalance(
        capacity_kwh=capacity,
        start_kwh=_house_level_start(
            house_carry_key(hp_id), carried_levels, target, capacity
        ),
        target_kwh=target,
        leak_per_slot=leak,
        area_share=band.area_share,
        hot_water_kwh=warm_water_kwh_week(persons) / 7.0 / 24.0 * DEFAULT_DT_H,
        charge_max_kwh=[
            building_charge_max_kw(float(input_power_kw) * value, band) * DEFAULT_DT_H
            for value in cop
        ],
    )


def next_hp_level_kwh(balance: HpStoreBalance, level_kwh: float, heat_kwh: float, slot: int) -> float:
    """Level after one booked slot; the clamp only absorbs solver noise and a booking off the plan."""
    raw = balance.after_leak_kwh(level_kwh) + heat_kwh - balance.drain_kwh[slot]
    return min(balance.capacity_kwh, max(0.0, raw))


def house_flow_bounds_kwh(balance: HpStoreBalance, house_kwh: float, slot: int) -> tuple[float, float, float]:
    """(house level without the flow, least flow, most flow) of a slot (HeatControl P6).

    The flow is the heat the house gets beyond its need (negative: less); it keeps the house
    inside its band and within its need and charge rate.
    """
    house = balance.house
    if house is None:
        return 0.0, 0.0, 0.0
    need = house.need_kwh([balance.drain_kwh[slot]])[0]
    charge_max = house.charge_max_kwh[slot] if slot < len(house.charge_max_kwh) else 0.0
    free = leak_kwh_after(house_kwh, house.leak_per_slot, house.target_kwh, above_only=True)
    least = max(-need, -free)
    most = max(least, min(max(0.0, charge_max - need), house.capacity_kwh - free))
    return free, least, most


def next_hp_levels_kwh(
    balance: HpStoreBalance, level_kwh: float, house_kwh: float, heat_kwh: float, slot: int
) -> tuple[float, float]:
    """(store, house) after one booked slot, by the rule of the L2 reference and the carry.

    The store holds its reference level: what it holds above it goes into the house; the house
    gives heat back only when the store would run empty. Without a house: the store alone.
    """
    if balance.house is None:
        return next_hp_level_kwh(balance, level_kwh, heat_kwh, slot), house_kwh
    store_free = balance.after_leak_kwh(level_kwh) + heat_kwh - balance.drain_kwh[slot]
    house_free, least, most = house_flow_bounds_kwh(balance, house_kwh, slot)
    flow = max(0.0, store_free - balance.leak_ref_kwh)
    flow = min(flow, store_free)  # an emptying store takes heat back from the house
    flow = min(most, max(least, flow))
    store = min(balance.capacity_kwh, max(0.0, store_free - flow))
    house = min(balance.house.capacity_kwh, max(0.0, house_free + flow))
    return store, house
