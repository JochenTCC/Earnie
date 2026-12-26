"""SE: heat store of a heat pump."""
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

HP_STORE_START_KEY = "_hp_store_start_kwh"
HP_STORE_CONTEXT_KEY = "hp_store_balance"
_HOUSE_CARRY_SUFFIX = "::building"


def house_carry_key(hp_id: str) -> str:
    """Key of a heat pump's carried building level in ``HP_STORE_START_KEY``'s dict."""
    return f"{hp_id}{_HOUSE_CARRY_SUFFIX}"


@dataclass(frozen=True)
class HpHouseBalance:
    """The building beside a heat pump's store, SE."""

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
        """Capacity of the planned level."""
        return self.store_kwh if self.store_kwh > 0.0 else self.house_kwh


@dataclass(frozen=True)
class HpStoreBalance:
    """``drain_kwh``: heat per slot; ``cop``: heat per kWh of electricity per slot."""

    capacity_kwh: float
    start_kwh: float
    cop: list[float]
    drain_kwh: list[float]
    leak_per_slot: float = 0.0
    leak_ref_kwh: float = 0.0
    house: HpHouseBalance | None = None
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
            efficiency=1.0,
            drain_kwh=list(self.drain_kwh if drain_kwh is None else drain_kwh),
            leak_per_slot=self.leak_per_slot,
            leak_ref_kwh=self.leak_ref_kwh,
            leak_above_ref_only=self.leak_above_ref_only,
        )

    def after_leak_kwh(self, level_kwh: float) -> float:
        """Level [kWh] after one slot's leak."""
        return leak_kwh_after(
            level_kwh, self.leak_per_slot, self.leak_ref_kwh, above_only=self.leak_above_ref_only
        )


def leak_kwh_after(level_kwh: float, leak: float, ref_kwh: float, *, above_only: bool) -> float:
    """Level [kWh] after one slot's leak toward ``ref_kwh``."""
    if above_only:
        return level_kwh - leak * max(0.0, level_kwh - ref_kwh)
    return (1.0 - leak) * level_kwh + leak * ref_kwh


def hp_store_capacity(source: dict) -> HpStoreCapacity:
    """Capacity [kWh] of a heat pump's thermal block."""
    thermal = source.get("thermal") or source
    storage = normalize_heat_storage(thermal.get("heat_storage"))
    store_kwh = (
        0.0
        if storage is None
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
    thermal = source.get("thermal") or source
    storage = normalize_heat_storage(thermal.get("heat_storage"))
    if storage is None:
        return 0.0, None
    capacity_per_k = capacity_kwh_per_k_from_volume(storage["volume_liters"])
    leak = DEFAULT_DT_H * float(storage["heat_loss_kw_per_k"]) / capacity_per_k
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
    """Balance of one heat pump over the matrix."""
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
    """Level after one booked slot."""
    raw = balance.after_leak_kwh(level_kwh) + heat_kwh - balance.drain_kwh[slot]
    return min(balance.capacity_kwh, max(0.0, raw))


def house_flow_bounds_kwh(balance: HpStoreBalance, house_kwh: float, slot: int) -> tuple[float, float, float]:
    """(house level without the flow, least flow, most flow) of a slot."""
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
    """(store, house) level [kWh] after one booked slot."""
    if balance.house is None:
        return next_hp_level_kwh(balance, level_kwh, heat_kwh, slot), house_kwh
    store_free = balance.after_leak_kwh(level_kwh) + heat_kwh - balance.drain_kwh[slot]
    house_free, least, most = house_flow_bounds_kwh(balance, house_kwh, slot)
    flow = max(0.0, store_free - balance.leak_ref_kwh)
    flow = min(flow, store_free)
    flow = min(most, max(least, flow))
    store = min(balance.capacity_kwh, max(0.0, store_free - flow))
    house = min(balance.house.capacity_kwh, max(0.0, house_free + flow))
    return store, house
