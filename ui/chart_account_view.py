"""Chart 2 account view: balances, gap, consumption (pure). Spec: internal doc ``chart2-account-view``."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

ANCHOR_NOW = "jetzt"
ANCHOR_START = "start"
ANCHOR_MODES = (ANCHOR_NOW, ANCHOR_START)

SLOT_COUNTED = "counted"
SLOT_SKIPPED = "skipped"
SLOT_NO_DATA = "no_data"
SLOT_PENDING = "pending"
SLOT_PLAN = "plan"
SLOT_STATES = (SLOT_COUNTED, SLOT_SKIPPED, SLOT_NO_DATA, SLOT_PENDING, SLOT_PLAN)
SLOT_STATES_MARKED = frozenset({SLOT_SKIPPED, SLOT_NO_DATA})

ENERGY_DIFF_MIN_KWH = 0.5
ENERGY_DIFF_MIN_SHARE = 0.02


@dataclass(frozen=True)
class AccountSlots:
    """Per-slot input [€, kWh] of one chart window, equal lengths; ``anchor``: slot boundary of *Jetzt*, 0…len."""

    with_eur: tuple[float, ...]
    without_eur: tuple[float, ...]
    baseline_kwh: tuple[float, ...]
    optimized_kwh: tuple[float, ...]
    states: tuple[str, ...]
    anchor: int
    baseline_after_window_kwh: float = 0.0
    optimized_after_window_kwh: float = 0.0

    def __post_init__(self) -> None:
        count = len(self.states)
        for name in ("with_eur", "without_eur", "baseline_kwh", "optimized_kwh"):
            values = getattr(self, name)
            if len(values) != count:
                raise ValueError(f"account view: {name} has {len(values)} slots, states {count}")
            for index, value in enumerate(values):
                if not math.isfinite(value):
                    raise ValueError(f"account view: {name}[{index}] is not a number ({value})")
        unknown = set(self.states) - set(SLOT_STATES)
        if unknown:
            raise ValueError(f"account view: unknown slot states {sorted(unknown)}")
        if not 0 <= self.anchor <= count:
            raise ValueError(f"account view: anchor {self.anchor} outside 0..{count}")
        for name in ("baseline_after_window_kwh", "optimized_after_window_kwh"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"account view: {name} is not a number")


@dataclass(frozen=True)
class AccountView:
    """Balances [€, falling = paying] at the ``len + 1`` slot boundaries, gap optimized − baseline, labels."""

    mode: str
    anchor: int
    optimized: tuple[float, ...]
    baseline: tuple[float, ...]
    gap: tuple[float, ...]
    consumption_gap_kwh: tuple[float, ...]
    saving_so_far_eur: float
    saving_after_eur: float
    plan_energy_diff_kwh: float
    plan_energy_kwh: float

    @property
    def slot_count(self) -> int:
        return len(self.optimized) - 1

    @property
    def has_past(self) -> bool:
        return self.anchor > 0

    @property
    def has_future(self) -> bool:
        return self.anchor < self.slot_count

    @property
    def saving_total_eur(self) -> float:
        return self.saving_so_far_eur + self.saving_after_eur

    @property
    def flag_energy_difference(self) -> bool:
        """True when the plan's two sides differ noticeably in consumption."""
        diff = abs(self.plan_energy_diff_kwh)
        return (
            self.has_future
            and diff >= ENERGY_DIFF_MIN_KWH
            and diff >= ENERGY_DIFF_MIN_SHARE * abs(self.plan_energy_kwh)
        )


def _balances(costs: Sequence[float]) -> list[float]:
    points = [0.0]
    for cost in costs:
        points.append(points[-1] - float(cost))
    return points


def build_account_view(slots: AccountSlots, mode: str) -> AccountView:
    if mode not in ANCHOR_MODES:
        raise ValueError(f"account view: unknown anchor mode {mode!r}")
    anchor = slots.anchor
    optimized = _balances(slots.with_eur)
    raw_baseline = _balances(slots.without_eur)
    savings = [b - a for a, b in zip(slots.with_eur, slots.without_eur)]
    so_far = sum(savings[:anchor])
    after = sum(savings[anchor:])
    shift = so_far if mode == ANCHOR_NOW else 0.0
    baseline = [value + shift for value in raw_baseline]
    gap = [optimized[k] - baseline[k] for k in range(len(optimized))]
    remaining = slots.baseline_after_window_kwh - slots.optimized_after_window_kwh
    consumption = [remaining]
    for base_kwh, opt_kwh in zip(reversed(slots.baseline_kwh), reversed(slots.optimized_kwh)):
        consumption.append(consumption[-1] + float(base_kwh) - float(opt_kwh))
    consumption.reverse()
    plan_energy = sum(slots.optimized_kwh[anchor:]) + slots.optimized_after_window_kwh
    return AccountView(
        mode=mode,
        anchor=anchor,
        optimized=tuple(optimized),
        baseline=tuple(baseline),
        gap=tuple(gap),
        consumption_gap_kwh=tuple(consumption),
        saving_so_far_eur=so_far,
        saving_after_eur=after,
        plan_energy_diff_kwh=consumption[anchor],
        plan_energy_kwh=plan_energy,
    )


@dataclass(frozen=True)
class GapRun:
    """One stretch between the two lines with one sign; ``saving``: the optimized line runs on top."""

    saving: bool
    positions: tuple[float, ...]
    optimized: tuple[float, ...]
    baseline: tuple[float, ...]


def _gap_sign(view: AccountView, k: int) -> bool | None:
    value = view.gap[k]
    if abs(value) < 1e-9:
        return None
    return value > 0


def _crossing_point(view: AccountView, k: int) -> tuple[float, float, float]:
    previous_diff = view.optimized[k - 1] - view.baseline[k - 1]
    diff = view.optimized[k] - view.baseline[k]
    fraction = previous_diff / (previous_diff - diff) if previous_diff != diff else 0.5
    cross_value = view.optimized[k - 1] + fraction * (view.optimized[k] - view.optimized[k - 1])
    return (k - 1 + fraction, cross_value, cross_value)


def gap_runs(view: AccountView) -> list[GapRun]:
    """The stretches between the two lines, split where the sign of the gap changes."""
    runs: list[GapRun] = []
    current: list[tuple[float, float, float]] = []
    sign: bool | None = None

    def close() -> None:
        nonlocal current, sign
        if sign is not None and len(current) >= 2:
            runs.append(
                GapRun(
                    saving=sign,
                    positions=tuple(p for p, _, _ in current),
                    optimized=tuple(o for _, o, _ in current),
                    baseline=tuple(b for _, _, b in current),
                )
            )
        current = []
        sign = None

    for k in range(len(view.optimized)):
        here = _gap_sign(view, k)
        point = (float(k), view.optimized[k], view.baseline[k])
        if here is None:
            if sign is not None:
                current.append(point)
                close()
            current = [point]
            continue
        if sign is None:
            sign = here
            current.append(point)
            continue
        if here == sign:
            current.append(point)
            continue
        crossing = _crossing_point(view, k)
        current.append(crossing)
        close()
        sign = here
        current = [crossing, point]
    close()
    return runs
