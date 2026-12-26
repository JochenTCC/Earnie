"""One linear store level inside the MILP, shared by Live and the SE (HeatControl P4).

Design: internal doc heat-control-sg-ready § 8.1, § 8.4 (O1: inside the MILP) and § 8.6.

Per slot ``t`` of the book the level ``x`` [kWh] follows

    x[t+1] = (1 − a) · x[t] + a · ref + efficiency · e_gen[t] + e_rod[t] − drain[t] − spill[t]

- ``a`` = Δt · H / C: the store's leak toward ``ref``; ``drain`` already holds the loss at
  ``ref`` (Live: the loss at the band minimum, ``ref`` = 0). ``a`` = 0 is the loss-free level.
  With ``leak_above_ref_only`` the leak acts only on the part above ``ref`` (the building).
- ``spill`` ≤ ``spill_max``: heat that may stay out of the store (collector heat on a full
  store); it costs nothing.
- ``0 ≤ x ≤ capacity`` with slack at ``STORE_SLACK_PENALTY_CENT_PER_KWH``. A start outside the
  band moves the bound with the leak, so the start itself costs no slack.
- Optional terminal level: ``x[end] ≥ terminal_min`` (slack at the same price).
- Optional charge limit per slot below the capacity: the generator may not run on a slot whose
  level ends above it (room kept free for forecast collector heat). It uses the generator's
  existing on-variable, so it adds no binary. A limit at or above the capacity is none: the
  band's upper end holds as without it.

Sink segments (HeatControl P5, design § 8.2): with ``segments`` the band is split bottom-up
into parts with their own COP per slot, falling with the temperature. The generator's
electricity of a slot is split over the segments, ``Σ e_k = e_gen`` and
``heat = Σ cop_k · e_k``; the content ``s_k`` of a segment rises only by the heat put into
it and ``Σ s_k`` is the level. Filling takes the efficient segments first by cost. Draining
would keep the hot segments full and cycle the cheap ones, which the real store cannot do
(it cools from the top), so a segment may never be fuller than the one below it
(``s_k+1 / cap_k+1 ≤ s_k / cap_k``). That bounds the error without binaries: the plan can
hold at most the same fill fraction in a hot segment as in the one below while it recharges
the lower one at its COP. What is left of the error favours hot charges, so Live weighs a plan
with one against a capped plan at the physical fill order (``heat_hot_charge``).

The building as a second level (HeatControl P6, design § 8.1 and § 8.8): beside a store the
house is a level of its own, ``add_building_level``. It holds the heat [kWh] above the bottom
of the comfort band; the part above the target temperature's level leaks (below it the house
would lose less, a lower room temperature that must not count as a saving). The heat the house
gets from the store differs from what it needs to hold the target (``need``) by two flows per
slot, ``less`` ∈ [0, need] (the house takes less and cools) and ``extra`` ∈ [0, cap − need]
(it takes more and warms): the house gains ``extra − less``, the store loses it
(``add_store_level(..., house_flows_at=…)``). The store's drain keeps the house's need, so
without the flows both levels are those of normal operation.

No binaries; the level may never gain anything by sitting off the real value.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import pulp

STORE_SLACK_PENALTY_CENT_PER_KWH = 200.0
"""Heat [kWh] outside the store's band costs this much, so a band that cannot hold (a short
window, pulse limits, too little power) never makes the plan infeasible. Same value as the
import cap's slack; far above any price, so the plan only leaves the band when nothing else
works."""

STORE_SLACK_REPORT_KWH = 0.05
"""Slack below this is solver noise and not reported."""

LEAK_EXCESS_TIE_CENT_PER_KWH = 1e-3
"""Cost of the excess variable of a leak above its reference only (``leak_above_ref_only``):
without it a plan with nothing at stake could pick a larger excess and dump heat for free.
Far below any price, so it never decides between two real plans."""


@dataclass(frozen=True)
class StoreSegment:
    """One part of the band, bottom-up: its heat [kWh] and the COP of charging it per slot."""

    capacity_kwh: float
    cop: list[float]


@dataclass(frozen=True)
class StoreLevelModel:
    """Parameters of one store level over the matrix (lists indexed by matrix slot)."""

    capacity_kwh: float
    start_kwh: float
    efficiency: float
    drain_kwh: list[float]
    leak_per_slot: float = 0.0
    leak_ref_kwh: float = 0.0
    spill_max_kwh: list[float] = field(default_factory=list)
    terminal_min_kwh: float | None = None
    # Sink segments, bottom-up; their capacities add up to ``capacity_kwh``. Empty: one
    # efficiency for the whole band (``efficiency``).
    segments: tuple[StoreSegment, ...] = ()
    # Level per matrix slot up to which the generator may charge (below the capacity); other
    # heat and the content already there may lie above it. Empty, or an entry at or above the
    # capacity = no limit on that slot.
    charge_limit_kwh: list[float] = field(default_factory=list)
    # Level up to which the generator may charge on every slot (the comparison plan of
    # ``heat_hot_charge``); the band, its segments and the terminal level stay. None = none.
    charge_cap_kwh: float | None = None
    # HeatControl P6: the leak acts only on the level above ``leak_ref_kwh`` (the building:
    # below its target it would lose less heat, a lower room temperature and not a shift).
    leak_above_ref_only: bool = False
    reserve_kwh: float = 0.0
    reserve_cent_per_kwh: float = 0.0

    def __post_init__(self) -> None:
        if self.reserve_kwh < 0 or self.reserve_cent_per_kwh < 0:
            raise ValueError(
                f"Reserve und ihr Preis dürfen nicht negativ sein ({self.reserve_kwh:g} kWh, "
                f"{self.reserve_cent_per_kwh:g} ct/kWh)."
            )
        if self.leak_above_ref_only and self.segments:
            raise ValueError("Leck nur über dem Bezug ist mit Speichersegmenten nicht vorgesehen.")
        if self.capacity_kwh < 0:
            raise ValueError(f"Speicherkapazität darf nicht negativ sein ({self.capacity_kwh:g} kWh).")
        if not 0.0 <= self.leak_per_slot < 1.0:
            raise ValueError(f"Speicherverlust je Slot muss in [0, 1) liegen ({self.leak_per_slot:g}).")
        if self.efficiency <= 0:
            raise ValueError(f"Wirkungsgrad muss > 0 sein ({self.efficiency:g}).")
        self._check_segments()

    @property
    def limits_charge(self) -> bool:
        """The generator may not charge up to the capacity on every slot."""
        return bool(self.charge_limit_kwh) or self.charge_cap_kwh is not None

    def _check_segments(self) -> None:
        if not self.segments:
            return
        total = sum(segment.capacity_kwh for segment in self.segments)
        if any(segment.capacity_kwh <= 0 for segment in self.segments) or abs(
            total - self.capacity_kwh
        ) > 1e-6 * max(1.0, self.capacity_kwh):
            raise ValueError(
                f"Speichersegmente ({total:g} kWh) müssen positiv sein und zusammen die "
                f"Speicherkapazität ergeben ({self.capacity_kwh:g} kWh)."
            )
        slots = len(self.segments[0].cop)
        for index, segment in enumerate(self.segments):
            if len(segment.cop) != slots or any(cop <= 0 for cop in segment.cop):
                raise ValueError(
                    f"Speichersegment {index}: COP je Slot muss > 0 sein und für alle "
                    "Segmente gleich viele Slots haben."
                )
            if index and any(
                cop > below + 1e-9 for cop, below in zip(segment.cop, self.segments[index - 1].cop)
            ):
                raise ValueError(
                    f"Speichersegment {index}: der COP muss mit der Temperatur fallen "
                    "(er ist höher als im Segment darunter)."
                )


@dataclass
class StoreLevelVars:
    """Solver variables of one store level: level after each book slot, slack per slot."""

    levels: dict[int, Any]
    slack: dict[int, tuple[Any, Any]]
    terminal_slack: Any | None = None
    # With sink segments: generator electricity [kWh] per slot and segment (bottom-up).
    segment_charge: dict[int, list[Any]] = field(default_factory=dict)

    def segment_charge_kwh(self, slot: int) -> list[float]:
        return [_value(var) for var in self.segment_charge.get(slot, [])]

    def level_kwh(self, slot: int) -> float:
        return _value(self.levels[slot])

    def slack_kwh(self) -> float:
        """Largest distance [kWh] of the level from its band (a slot or the terminal level)."""
        worst = max(
            (_value(below) + _value(above) for below, above in self.slack.values()), default=0.0
        )
        if self.terminal_slack is not None:
            worst = max(worst, _value(self.terminal_slack))
        return worst


@dataclass(frozen=True)
class BuildingLevelModel:
    """The building as a leaky level beside a store (HeatControl P6), lists by matrix slot.

    ``capacity_kwh`` = C × (below + above) of the comfort band; the level is the heat above the
    band's bottom, ``target_kwh`` = C × below is the level at the target temperature; the leak
    acts on the heat above it only (``StoreLevelModel.leak_above_ref_only``).
    ``need_kwh``: heat per slot that holds the target in normal operation; ``charge_max_kwh``:
    the most heat per slot the emitters put into the house (a need above it still passes).
    """

    capacity_kwh: float
    start_kwh: float
    target_kwh: float
    leak_per_slot: float
    need_kwh: list[float]
    charge_max_kwh: list[float]
    terminal_min_kwh: float | None = None

    def __post_init__(self) -> None:
        if self.capacity_kwh <= 0:
            raise ValueError(
                f"Gebäude als Speicher: Kapazität muss > 0 sein ({self.capacity_kwh:g} kWh)."
            )
        if not 0.0 <= self.target_kwh <= self.capacity_kwh:
            raise ValueError(
                f"Gebäude als Speicher: Solltemperatur-Niveau {self.target_kwh:g} kWh liegt "
                f"außerhalb des Komfortbands (0–{self.capacity_kwh:g} kWh)."
            )
        if not 0.0 <= self.leak_per_slot < 1.0:
            raise ValueError(
                f"Gebäude als Speicher: Verlust je Slot muss in [0, 1) liegen ({self.leak_per_slot:g})."
            )
        if len(self.need_kwh) != len(self.charge_max_kwh):
            raise ValueError(
                f"Gebäude als Speicher: {len(self.need_kwh)} Wärmebedarfe für "
                f"{len(self.charge_max_kwh)} Ladegrenzen."
            )
        if any(value < 0 for value in self.need_kwh) or any(
            value < 0 for value in self.charge_max_kwh
        ):
            raise ValueError("Gebäude als Speicher: Wärmebedarf und Ladegrenze dürfen nicht negativ sein.")

    def level_model(self) -> StoreLevelModel:
        """The house as a store level: no drain of its own, the flows are its only heat."""
        return StoreLevelModel(
            capacity_kwh=self.capacity_kwh,
            start_kwh=self.start_kwh,
            efficiency=1.0,
            drain_kwh=[0.0] * len(self.need_kwh),
            leak_per_slot=self.leak_per_slot,
            leak_ref_kwh=self.target_kwh,
            terminal_min_kwh=self.terminal_min_kwh,
            leak_above_ref_only=True,
        )


@dataclass
class BuildingLevelVars:
    """Solver variables of the building level: its level and the two flows per slot."""

    level: StoreLevelVars
    less: dict[int, Any]
    extra: dict[int, Any]

    def flows_at(self, slot: int) -> tuple[Any, Any]:
        """(less, extra) of ``slot``; 0 where the slot has no flow."""
        return self.less.get(slot, 0.0), self.extra.get(slot, 0.0)

    def flow_kwh(self, slot: int) -> float:
        """Heat [kWh] the house got beyond its need on ``slot`` (negative: less)."""
        less, extra = self.flows_at(slot)
        return _number(extra) - _number(less)


def _number(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) else _value(value)


def add_building_level(
    model: Any, name: str, building: BuildingLevelModel, book: list[int]
) -> BuildingLevelVars:
    """Add the building's level over ``book``; pass ``flows_at`` to the store's level."""
    if not book:
        return BuildingLevelVars(level=StoreLevelVars(levels={}, slack={}), less={}, extra={})
    if book[-1] >= len(building.need_kwh):
        raise ValueError(
            f"Gebäude {name}: Wärmebedarf reicht nicht bis Slot {book[-1]} "
            f"(nur {len(building.need_kwh)} Slots)."
        )
    less: dict[int, Any] = {}
    extra: dict[int, Any] = {}
    for slot in book:
        need = float(building.need_kwh[slot])
        room = max(0.0, float(building.charge_max_kwh[slot]) - need)
        if need > 1e-12:
            less[slot] = pulp.LpVariable(f"{name}_less_{slot}", lowBound=0.0, upBound=need)
        if room > 1e-12:
            extra[slot] = pulp.LpVariable(f"{name}_extra_{slot}", lowBound=0.0, upBound=room)

    def heat_at(slot: int) -> Any:
        return extra.get(slot, 0.0) - less.get(slot, 0.0)

    level = add_store_level(model, name, building.level_model(), book, heat_at)
    return BuildingLevelVars(level=level, less=less, extra=extra)


def _value(var: Any) -> float:
    return float(getattr(var, "varValue", None) or 0.0)


def _bounds(store: StoreLevelModel, step: int) -> tuple[float, float, float]:
    """Band [lower, upper] after ``step + 1`` slots and the part of ``upper`` above the capacity.

    A start outside the band decays with the leak.
    """
    decay = (1.0 - store.leak_per_slot) ** (step + 1)
    drifted = store.leak_ref_kwh + (store.start_kwh - store.leak_ref_kwh) * decay
    upper = max(store.capacity_kwh, drifted)
    return min(0.0, drifted), upper, upper - store.capacity_kwh


def _start_fill(store: StoreLevelModel) -> list[float]:
    """Content of the segments at the start: the level inside the band, filled bottom-up."""
    left = min(max(store.start_kwh, 0.0), store.capacity_kwh)
    fill: list[float] = []
    for segment in store.segments:
        fill.append(min(left, segment.capacity_kwh))
        left -= fill[-1]
    return fill


def _is_zero(expr: Any) -> bool:
    return isinstance(expr, (int, float)) and abs(expr) < 1e-12


def _split_generator(
    model: Any,
    name: str,
    store: StoreLevelModel,
    slot: int,
    generator_kwh: Any,
    segment_charge: dict[int, list[Any]],
) -> list[Any]:
    """Split the generator's electricity of ``slot`` over the segments; heat per segment."""
    if _is_zero(generator_kwh):
        return [0.0 for _segment in store.segments]
    parts = [
        pulp.LpVariable(f"{name}_seg{index}_e_{slot}", lowBound=0.0)
        for index in range(len(store.segments))
    ]
    model.prob += pulp.lpSum(parts) == generator_kwh, f"{name}_seg_split_{slot}"
    segment_charge[slot] = parts
    return [segment.cop[slot] * part for segment, part in zip(store.segments, parts)]


def _add_segment_fill(
    model: Any,
    name: str,
    store: StoreLevelModel,
    slot: int,
    fill: list[Any],
    charge_heat: list[Any],
    removal_kwh: float,
    free_heat: Any,
    uncounted_max: Any,
    *,
    extra_removal: Any = 0.0,
) -> list[Any]:
    """Content of the segments after ``slot``; returns it for the next slot.

    Each segment has its own balance in two steps, so that a slot which drains and charges
    cannot refill a segment at its COP while a hotter one stays full:

        mid_k  = (1 − a) · s_k − d_k          Σ d_k = removal − unmet
        s_k'   = mid_k + cop_k · e_k + f_k − u_k     Σ f_k = free heat

    with the fill order (``s_k+1 / cap_k+1 ≤ s_k / cap_k``) on ``mid`` and on ``s'``.
    ``removal`` is the heat drawn (plus ``extra_removal``, the building's extra heat of
    HeatControl P6, a solver expression), ``free heat`` what is not the generator's (rods, collector
    heat, the leak toward a reference). ``unmet`` is draw from an empty store; it only leaves
    content standing, which never helps the plan. ``u`` is heat that does not fit (a level
    above the band); it is bounded by the band's slack and the drift of a start above the
    band, because uncounted heat would open room in the efficient segments. Only the top
    segment has it: by the fill order it is full only when all segments are.
    """
    segments = store.segments
    keep = 1.0 - store.leak_per_slot
    count = len(segments)

    def var(kind: str, index: int, **bounds: float) -> Any:
        return pulp.LpVariable(f"{name}_seg{index}_{kind}_{slot}", lowBound=0.0, **bounds)

    content = [var("s", index, upBound=segment.capacity_kwh) for index, segment in enumerate(segments)]
    # Variables only where there is something to distribute: fewer columns for the solver.
    drawn: list[Any] = [0.0] * count
    draws = removal_kwh > 1e-12 or not _is_zero(extra_removal)
    if draws:
        drawn = [var("d", index) for index in range(count)]
        unmet = pulp.LpVariable(f"{name}_seg_unmet_{slot}", lowBound=0.0)
        model.prob += (
            pulp.lpSum(drawn) == removal_kwh + extra_removal - unmet,
            f"{name}_seg_draw_{slot}",
        )
    free: list[Any] = [0.0] * count
    if not _is_zero(free_heat):
        free = [var("f", index) for index in range(count)]
        model.prob += pulp.lpSum(free) == free_heat, f"{name}_seg_free_{slot}"
    # Heat that does not fit: by the fill order the top segment is full only when all are.
    uncounted: list[Any] = [0.0] * count
    uncounted[-1] = var("u", count - 1)
    model.prob += uncounted[-1] <= uncounted_max, f"{name}_seg_uncounted_{slot}"
    mid = [keep * fill[index] - drawn[index] for index in range(count)]
    for index, segment in enumerate(segments):
        if draws:
            model.prob += mid[index] >= 0, f"{name}_seg{index}_mid_{slot}"
        model.prob += (
            content[index] == mid[index] + charge_heat[index] + free[index] - uncounted[index],
            f"{name}_seg{index}_balance_{slot}",
        )
        if index:
            lower = segments[index - 1].capacity_kwh
            if draws:  # without a draw the order of the slot before still holds
                model.prob += (
                    mid[index] * lower <= mid[index - 1] * segment.capacity_kwh,
                    f"{name}_seg{index}_order_mid_{slot}",
                )
            model.prob += (
                content[index] * lower <= content[index - 1] * segment.capacity_kwh,
                f"{name}_seg{index}_order_{slot}",
            )
    return content


def _reserve_penalty(
    model: Any, name: str, store: StoreLevelModel, slot: int, next_level: Any
) -> Any:
    """Cost [ct] of the level below ``store.reserve_kwh`` at the end of ``slot``."""
    if store.reserve_kwh <= 1e-9:
        return 0.0
    short = pulp.LpVariable(f"{name}_reserve_{slot}", lowBound=0.0)
    model.prob += next_level >= store.reserve_kwh - short, f"{name}_reserve_def_{slot}"
    return store.reserve_cent_per_kwh * short


def add_store_level(
    model: Any,
    name: str,
    store: StoreLevelModel,
    book: list[int],
    heat_kwh_at: Callable[[int], Any],
    *,
    generator_kwh_at: Callable[[int], Any] | None = None,
    generator_on_at: Callable[[int], Any] | None = None,
    house_flows_at: Callable[[int], tuple[Any, Any]] | None = None,
) -> StoreLevelVars:
    """Add the level of ``store`` over the slots ``book`` (ascending, contiguous) to ``model``.

    ``heat_kwh_at(slot)`` is the heat [kWh] put into the store on ``slot`` as an expression of
    the solver variables (generator × efficiency plus rods); 0 where nothing may run.

    With ``store.segments`` the generator comes separately: ``generator_kwh_at(slot)`` is its
    electricity [kWh] (0 where it may not run) and ``heat_kwh_at`` only the other heat (rods).

    With ``store.limits_charge``, ``generator_on_at(slot)`` is the generator's on-variable
    (0/1) of the slot.

    ``house_flows_at(slot)``: the building level's (less, extra) of the slot (HeatControl P6,
    ``BuildingLevelVars.flows_at``); the store gets ``less`` back and gives ``extra``.
    """
    if not book:
        return StoreLevelVars(levels={}, slack={})
    _check_store_book(name, store, book, generator_kwh_at, generator_on_at)
    fill: list[Any] = _start_fill(store)
    segment_charge: dict[int, list[Any]] = {}
    leak = store.leak_per_slot
    level: Any = store.start_kwh
    levels: dict[int, Any] = {}
    slack: dict[int, tuple[Any, Any]] = {}
    penalty = pulp.LpAffineExpression()
    reach: float | None = store.start_kwh
    for step, slot in enumerate(book):
        lower, upper, over = _bounds(store, step)
        spill_max = store.spill_max_kwh[slot] if slot < len(store.spill_max_kwh) else 0.0
        other_heat = heat_kwh_at(slot)
        inflow = other_heat - store.drain_kwh[slot]
        house_less, house_extra = (
            house_flows_at(slot) if house_flows_at is not None else (0.0, 0.0)
        )
        inflow = inflow + house_less - house_extra
        charge_heat: list[Any] = []
        if store.segments:
            charge_heat = _split_generator(
                model, name, store, slot, generator_kwh_at(slot), segment_charge
            )
            inflow = inflow + pulp.lpSum(charge_heat)
        spill: Any = 0.0
        if spill_max > 1e-12:
            spill = pulp.LpVariable(f"{name}_spill_{slot}", lowBound=0.0, upBound=spill_max)
            inflow = inflow - spill
        next_level = pulp.LpVariable(f"{name}_level_{slot}")
        model.prob += (
            next_level == _after_leak(model, name, store, slot, level) + inflow,
            f"{name}_balance_{slot}",
        )
        below = pulp.LpVariable(f"{name}_below_{slot}", lowBound=0.0)
        above = pulp.LpVariable(f"{name}_above_{slot}", lowBound=0.0)
        model.prob += next_level >= lower - below, f"{name}_floor_{slot}"
        model.prob += next_level <= upper + above, f"{name}_cap_{slot}"
        _add_charge_limit(model, name, store, slot, next_level, upper, above, generator_on_at)
        if store.charge_cap_kwh is not None:
            reach = _reach_without_charge(store, slot, reach, upper, other_heat, house_less)
            _add_charge_cap(
                model, name, store, slot, next_level, upper, above, generator_on_at, reach
            )
        penalty += STORE_SLACK_PENALTY_CENT_PER_KWH * (below + above)
        penalty += _reserve_penalty(model, name, store, slot, next_level)
        levels[slot] = next_level
        slack[slot] = (below, above)
        level = next_level
        if store.segments:
            free_heat, removal = _segment_free_and_removal(store, slot, other_heat, spill)
            fill = _add_segment_fill(
                model, name, store, slot, fill, charge_heat, removal, free_heat + house_less,
                above + over, extra_removal=house_extra,
            )
    terminal_slack = _add_terminal_level(model, name, store, level)
    if terminal_slack is not None:
        penalty += STORE_SLACK_PENALTY_CENT_PER_KWH * terminal_slack
    model.prob.objective += penalty
    return StoreLevelVars(
        levels=levels, slack=slack, terminal_slack=terminal_slack, segment_charge=segment_charge
    )


def _after_leak(model: Any, name: str, store: StoreLevelModel, slot: int, level: Any) -> Any:
    """The level after the slot's leak toward its reference, before any heat.

    With ``leak_above_ref_only`` only the part above the reference leaks: ``up ≥ x − ref``,
    ``up ≥ 0`` at a tiny cost, so ``up`` is the real excess. A larger one would only vent
    heat, which helps no plan except one that would otherwise leave its band.
    """
    leak = store.leak_per_slot
    if not store.leak_above_ref_only:
        return (1.0 - leak) * level + leak * store.leak_ref_kwh
    ref = float(store.leak_ref_kwh)
    if leak <= 0.0:
        return level
    if isinstance(level, (int, float)):
        return float(level) - leak * max(0.0, float(level) - ref)
    up = pulp.LpVariable(f"{name}_up_{slot}", lowBound=0.0)
    model.prob += up >= level - ref, f"{name}_up_def_{slot}"
    model.prob.objective += LEAK_EXCESS_TIE_CENT_PER_KWH * up
    return level - leak * up


def _check_store_book(
    name: str,
    store: StoreLevelModel,
    book: list[int],
    generator_kwh_at: Callable[[int], Any] | None,
    generator_on_at: Callable[[int], Any] | None,
) -> None:
    """Fail loud on a book or inputs the level cannot be built from."""
    if book != list(range(book[0], book[-1] + 1)):
        raise ValueError(f"Speicher {name}: Buchungsslots müssen lückenlos aufsteigen.")
    if book[-1] >= len(store.drain_kwh):
        raise ValueError(
            f"Speicher {name}: Wärmeentnahme reicht nicht bis Slot {book[-1]} "
            f"(nur {len(store.drain_kwh)} Slots)."
        )
    _check_generator_inputs(name, store, book, generator_kwh_at, generator_on_at)


def _check_generator_inputs(
    name: str,
    store: StoreLevelModel,
    book: list[int],
    generator_kwh_at: Callable[[int], Any] | None,
    generator_on_at: Callable[[int], Any] | None,
) -> None:
    """Segments need the generator's electricity, a charge limit its on-variable."""
    if store.segments and generator_kwh_at is None:
        raise ValueError(f"Speicher {name}: Segmente brauchen den Strom des Erzeugers je Slot.")
    if generator_kwh_at is not None and not store.segments:
        raise ValueError(f"Speicher {name}: Strom des Erzeugers ohne Segmente übergeben.")
    if store.segments and book[-1] >= len(store.segments[0].cop):
        raise ValueError(
            f"Speicher {name}: COP der Segmente reicht nicht bis Slot {book[-1]} "
            f"(nur {len(store.segments[0].cop)} Slots)."
        )
    if store.limits_charge and generator_on_at is None:
        raise ValueError(f"Speicher {name}: Ladegrenze braucht die Ein-Variable des Erzeugers.")


def _add_charge_limit(
    model: Any,
    name: str,
    store: StoreLevelModel,
    slot: int,
    next_level: Any,
    upper: float,
    above: Any,
    generator_on_at: Callable[[int], Any] | None,
) -> None:
    """Generator on → the level ends at or below the slot's charge limit; off → band top."""
    limits = store.charge_limit_kwh
    if slot < len(limits) and limits[slot] < store.capacity_kwh - 1e-9:
        limit = float(limits[slot])
        model.prob += (
            next_level <= upper - (upper - limit) * generator_on_at(slot) + above,
            f"{name}_charge_limit_{slot}",
        )


def _reach_without_charge(
    store: StoreLevelModel,
    slot: int,
    reach: float | None,
    upper: float,
    other_heat: Any,
    house_less: Any,
) -> float | None:
    """Highest level after ``slot`` under the charge cap: the cap, or what an earlier level
    keeps after leak and drain. None (for good) once it is unknown or the band's top is near.

    ``reach`` is the value of the slot before.
    """
    if reach is None or not _is_zero(other_heat):
        return None
    less = house_less if isinstance(house_less, (int, float)) else house_less.upBound
    leak = store.leak_per_slot
    kept = (1.0 - leak) * reach + leak * store.leak_ref_kwh - store.drain_kwh[slot] + float(less)
    highest = max(float(store.charge_cap_kwh), kept)
    return highest if highest < upper else None


def _add_charge_cap(
    model: Any,
    name: str,
    store: StoreLevelModel,
    slot: int,
    next_level: Any,
    upper: float,
    above: Any,
    generator_on_at: Callable[[int], Any],
    reach: float | None,
) -> None:
    """Generator on → the level ends at or below the cap; off → at most ``reach``.

    ``reach`` follows from the cap and removes no plan, but without it the solver often does not
    close the gap in time, and a capped plan far from its optimum loses the comparison.
    """
    cap = float(store.charge_cap_kwh)
    highest = upper if reach is None else reach
    model.prob += (
        next_level <= highest - (highest - cap) * generator_on_at(slot) + above,
        f"{name}_charge_cap_{slot}",
    )


def _segment_free_and_removal(
    store: StoreLevelModel, slot: int, other_heat: Any, spill: Any
) -> tuple[Any, float]:
    """(free heat, removal) of a slot for the segment fill.

    Heat that is not the generator's: rods, collector heat (a negative drain, less what is
    spilled) and the leak toward the reference.
    """
    drain = float(store.drain_kwh[slot])
    leak_in = store.leak_per_slot * float(store.leak_ref_kwh)
    free_heat = other_heat + max(0.0, -drain) + max(0.0, leak_in) - spill
    removal = max(0.0, drain) + max(0.0, -leak_in)
    return free_heat, removal


def _add_terminal_level(model: Any, name: str, store: StoreLevelModel, level: Any) -> Any | None:
    """Optional ``x[end] ≥ terminal_min`` with its slack variable (None without a terminal)."""
    if store.terminal_min_kwh is None:
        return None
    terminal_slack = pulp.LpVariable(f"{name}_terminal_below", lowBound=0.0)
    model.prob += (
        level >= float(store.terminal_min_kwh) - terminal_slack,
        f"{name}_terminal",
    )
    return terminal_slack
