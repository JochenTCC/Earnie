"""Device minimum SoC (``set_ess_min_soc``) that holds the virtual reserve floor.

Design: internal doc ``ess-min-soc-reserve-hold``. Pure logic, no I/O: the value the device
should hold, the hold latch after an appliance run, the write decision (change thresholds and
the daily cap) and how the plan treats a floor the device enforces.

Units: SoC in %, energy in kWh.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from house_config.powerstation import BACKING_VIRTUAL
from runtime_store.powerstation_reserves import (
    STATE_CHARGING,
    STATE_DISCHARGING,
    STATE_EMPTY,
    STATE_STANDBY,
)

from .reserve_price_floor import BASE_MIN_SOC_KEY, SOC_READING_RESOLUTION_PCT

# Battery params key: the minimum SoC (%) the device holds in this cycle.
DEVICE_MIN_SOC_KEY = "_device_min_soc"

# The device value has one decimal (Huawei 47082: gain 10).
RESOLUTION_PCT = 0.1
# A reserve changed state (start, stop, refill done): write from this difference on.
STEP_MIN_PCT = 0.1
# Same states, floor moved (capacity, min_soc, target edited, learned target): bundle small
# changes, write from this difference on.
DRIFT_MIN_PCT = 0.5

_EPS = 1e-9


def _ceil_to_resolution(value: float) -> float:
    return math.ceil(round(float(value) / RESOLUTION_PCT, 6) - _EPS) * RESOLUTION_PCT


def _round_pct(value: float) -> float:
    return round(float(value), 1)


@dataclass(frozen=True)
class MinSocTarget:
    """What the device should hold, and the state that produced it."""

    pct: float
    contributions_kwh: dict[str, float]
    hold_kwh: dict[str, float]
    reserve_states: dict[str, str]


def _virtual(reserves: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        (r for r in reserves if r.get("backing") == BACKING_VIRTUAL),
        key=lambda r: str(r.get("powerstation_id") or ""),
    )


def _state_contributions(
    virtual: list[dict[str, Any]],
    states: dict[str, str],
    latches: dict[str, float],
) -> tuple[dict[str, float], dict[str, float], list[dict[str, Any]]]:
    """Contributions known from the reserve states and latches; reserves still to latch."""
    contributions: dict[str, float] = {}
    new_latches: dict[str, float] = {}
    latching: list[dict[str, Any]] = []
    for reserve in virtual:
        ps_id = str(reserve["powerstation_id"])
        state = states[ps_id]
        target = max(0.0, float(reserve.get("target_kwh") or 0.0))
        if state == STATE_STANDBY:
            contributions[ps_id] = target
        elif state == STATE_DISCHARGING:
            contributions[ps_id] = 0.0
        elif state in (STATE_EMPTY, STATE_CHARGING):
            if ps_id in latches:
                held = min(target, max(0.0, latches[ps_id]))
                contributions[ps_id] = held
                new_latches[ps_id] = held
            else:
                latching.append(reserve)
        else:
            raise ValueError(f"set_ess_min_soc: Reserve {ps_id} hat unbekannten Zustand {state!r}")
    return contributions, new_latches, latching


def compute_target(
    *,
    base_min_soc: float,
    max_soc: float,
    capacity_kwh: float,
    reserves: list[dict[str, Any]],
    soc_reading: float,
    hold_kwh: dict[str, float] | None,
) -> MinSocTarget:
    """Device minimum SoC = base ``min_soc`` + the virtual reserves' contributions.

    Per reserve: full (``standby``) → its target; appliance running (``discharging``) → 0, so
    a start releases only its own share; refill pending (``empty`` / ``charging``) → the
    energy latched from the SoC reading the first time it is seen in that state, at most its
    target ("Min-SoC = current SoC" after a run). Rounded up to 0.1 %, clamped to
    ``[base_min_soc, max_soc − 0.1]``.
    """
    capacity = float(capacity_kwh)
    if capacity <= 0.0:
        raise ValueError(f"set_ess_min_soc: battery capacity {capacity} kWh must be > 0")
    base_kwh = float(base_min_soc) / 100.0 * capacity
    latches = {str(k): float(v) for k, v in (hold_kwh or {}).items()}
    virtual = _virtual(reserves)
    states = {str(r["powerstation_id"]): str(r.get("state") or STATE_EMPTY) for r in virtual}
    contributions, new_latches, latching = _state_contributions(virtual, states, latches)
    # Latch what the reading shows above the base and the other reserves (whole percent,
    # rounded down: the device must not sit above the true SoC).
    reading_kwh = math.floor(float(soc_reading) + _EPS) / 100.0 * capacity
    for reserve in latching:
        ps_id = str(reserve["powerstation_id"])
        target = max(0.0, float(reserve.get("target_kwh") or 0.0))
        room = reading_kwh - base_kwh - sum(contributions.values())
        held = min(target, max(0.0, room))
        contributions[ps_id] = held
        new_latches[ps_id] = held
    raw_pct = (base_kwh + sum(contributions.values())) / capacity * 100.0
    upper = float(max_soc) - RESOLUTION_PCT
    pct = _round_pct(min(upper, max(float(base_min_soc), _ceil_to_resolution(raw_pct))))
    return MinSocTarget(
        pct=pct,
        contributions_kwh=contributions,
        hold_kwh=new_latches,
        reserve_states=states,
    )


def change_reason(previous_states: dict[str, str], target: MinSocTarget) -> str | None:
    """German log/trace reason for a reserve state change; ``None`` when no state changed."""
    parts: list[str] = []
    for ps_id, state in sorted(target.reserve_states.items()):
        before = previous_states.get(ps_id)
        if before == state:
            continue
        if state == STATE_DISCHARGING:
            parts.append(f"Reserve {ps_id} freigegeben")
        elif state == STATE_STANDBY:
            parts.append(f"Reserve {ps_id} voll")
        elif before == STATE_DISCHARGING:
            parts.append(f"Reserve {ps_id} gehalten")
        elif before is None:
            parts.append(f"Reserve {ps_id} neu")
    removed = sorted(set(previous_states) - set(target.reserve_states))
    parts.extend(f"Reserve {ps_id} entfernt" for ps_id in removed)
    return ", ".join(parts) or None


@dataclass(frozen=True)
class MinSocDecision:
    """Write decision of one cycle."""

    target_pct: float
    last_pct: float | None
    write: bool
    blocked_by_cap: bool
    reason: str
    writes_today: int
    cap: int
    target: MinSocTarget | None = field(default=None, compare=False)
    # What the device holds before this cycle's write (read-back or last written value).
    device_pct: float | None = None

    @property
    def held_pct(self) -> float | None:
        """Minimum SoC the plan may rely on in this cycle.

        The write goes out after the solve and may fail: with a write decided, only the lower
        of the old and the new value is sure. A raise (refill done) therefore counts from the
        next cycle; until then Entladesperre / discharge cap hold the difference. ``None``
        (nothing sure, e.g. before the first write) leaves the plan on the old reserve hold.
        """
        if self.device_pct is None:
            return None
        if self.write:
            return min(self.target_pct, self.device_pct)
        return self.device_pct


def _write_reason_and_need(
    target_pct: float,
    last_pct: float | None,
    step_reason: str | None,
    startup: bool,
) -> tuple[str, bool]:
    """Reason of a write and whether the change reaches its threshold."""
    if last_pct is None:
        return ("Start" if startup else "erste Schreibung"), True
    diff = abs(float(target_pct) - float(last_pct))
    if step_reason is not None:
        reason, threshold = step_reason, STEP_MIN_PCT
    else:
        reason, threshold = ("Start" if startup else "Drift"), DRIFT_MIN_PCT
    return reason, diff + _EPS >= threshold


def decide_write(
    *,
    target_pct: float,
    last_pct: float | None,
    step_reason: str | None,
    writes_today: int,
    cap: int,
    startup: bool = False,
    target: MinSocTarget | None = None,
    device_pct: float | None = None,
) -> MinSocDecision:
    """Write only on a real change, and only below the daily cap.

    A reserve state change writes from ``STEP_MIN_PCT`` on, any other change (drift) from
    ``DRIFT_MIN_PCT`` on. No value written yet → write. Every attempt counts against ``cap``.
    ``device_pct`` (what the device holds, default: ``last_pct``) only feeds ``held_pct``.
    """
    if device_pct is None:
        device_pct = last_pct
    if int(cap) < 1:
        raise ValueError(f"set_ess_min_soc: Tageslimit {cap} muss >= 1 sein")
    reason, needed = _write_reason_and_need(target_pct, last_pct, step_reason, startup)
    blocked = needed and int(writes_today) >= int(cap)
    return MinSocDecision(
        target_pct=float(target_pct),
        last_pct=None if last_pct is None else float(last_pct),
        write=needed and not blocked,
        blocked_by_cap=blocked,
        reason=reason,
        writes_today=int(writes_today),
        cap=int(cap),
        target=target,
        device_pct=None if device_pct is None else float(device_pct),
    )


def _primary(battery_params: dict | list[dict]) -> dict | None:
    if isinstance(battery_params, list):
        return battery_params[0] if battery_params else None
    return battery_params


def base_min_soc(bat: dict) -> float:
    """Configured ``min_soc`` below the virtual reserve floor."""
    if BASE_MIN_SOC_KEY in bat:
        return float(bat[BASE_MIN_SOC_KEY])
    return float(bat["min_soc"])


def apply_device_min_soc(
    battery_params: dict | list[dict], pct: float | None
) -> dict | list[dict]:
    """Mark the primary battery with the minimum SoC its device holds (``None`` → unchanged)."""
    if pct is None:
        return battery_params
    if isinstance(battery_params, list):
        if not battery_params:
            return battery_params
        out = [dict(b) for b in battery_params]
        out[0][DEVICE_MIN_SOC_KEY] = float(pct)
        return out
    out_one = dict(battery_params)
    out_one[DEVICE_MIN_SOC_KEY] = float(pct)
    return out_one


def device_floor_kwh(bat: dict) -> float | None:
    """Energy (kWh) below which the device does not discharge; ``None`` without the channel."""
    if DEVICE_MIN_SOC_KEY not in bat:
        return None
    return float(bat[DEVICE_MIN_SOC_KEY]) / 100.0 * float(bat["battery_capacity_kwh"])


def device_bound_kwh(bat: dict, e_init: float) -> float | None:
    """Lower energy bound per slot from the device floor: ``min(device floor, start energy)``.

    The device does not discharge below its floor, so the plan must not either. A start below
    the device floor (reading truncation, the hold latch after a run) is not forced up: the
    device holds where it is, the reserve refill stays the price-aware floor's job.
    """
    floor = device_floor_kwh(bat)
    if floor is None:
        return None
    return min(floor, float(e_init))


def device_holds_floor(bat: dict, slot0_floor_kwh: float) -> bool:
    """The device's own minimum SoC covers the reserve floor of slot 0.

    ``slot0_floor_kwh`` is the price-aware floor before the tolerance band (P3): the band only
    keeps a whole-percent reading from causing pulses, which a device floor does not have.
    """
    floor = device_floor_kwh(bat)
    if floor is None:
        return False
    return float(slot0_floor_kwh) <= floor + 1e-6


def reserve_above_device_floor(bat: dict, floors_kwh: list[float], base_kwh: float) -> list[bool]:
    """Slots with a reserve floor that the device's own minimum SoC does not cover.

    ``floors_kwh`` is the price-aware floor before the tolerance band (``device_holds_floor``):
    the band can lower the plan's bound to the device minimum SoC while the reserve lies above.
    """
    return [f > base_kwh + _EPS and not device_holds_floor(bat, f) for f in floors_kwh]


def planned_mode_as_sent(
    mode: int, *, soc: float, battery_params: dict, reserve_above_device: bool
) -> int:
    """Mode the live cycle will send for a planned slot (``hold_mode_with_device_floor``).

    A planned Entladesperre at the device's own minimum SoC goes out as Automatik, so the plan
    in Chart 1 must show it that way too. ``reserve_above_device``: the device does not cover the
    slot's reserve floor (``reserve_above_device_floor``), which keeps the Entladesperre.
    """
    from .battery import MODE_AUTOMATIK, MODE_ENTLADESPERRE

    if mode != MODE_ENTLADESPERRE or DEVICE_MIN_SOC_KEY not in battery_params:
        return mode
    device = float(battery_params[DEVICE_MIN_SOC_KEY])
    if float(soc) > device + SOC_READING_RESOLUTION_PCT + _EPS:
        return mode
    if reserve_above_device:
        return mode
    return MODE_AUTOMATIK


def hold_mode_with_device_floor(
    control: tuple[int, float, float],
    *,
    soc_reading: float,
    battery_params: dict | list[dict],
    matrix: list[dict[str, Any]],
    dt_h: float,
) -> tuple[tuple[int, float, float], bool]:
    """Send a hold at the device floor as Automatik, so the inverter can sleep there.

    ``control`` is ``(mode, target_power_kw, target_soc)``. Entladesperre is replaced by
    Automatik (target SoC 99) when the reading is at most one reading step above the device
    minimum SoC and the device covers the reserve floor of slot 0. Above that band the hold is
    the plan's (price-driven) and stays Entladesperre. Returns the control and whether it was
    converted.
    """
    from .battery import MODE_AUTOMATIK, MODE_ENTLADESPERRE
    from .reserve_price_floor import effective_floor_kwh

    mode, _power, _target_soc = control
    bat = _primary(battery_params)
    if mode != MODE_ENTLADESPERRE or bat is None or DEVICE_MIN_SOC_KEY not in bat:
        return control, False
    device_pct = float(bat[DEVICE_MIN_SOC_KEY])
    if float(soc_reading) > device_pct + SOC_READING_RESOLUTION_PCT + _EPS:
        return control, False
    e_init = float(soc_reading) / 100.0 * float(bat["battery_capacity_kwh"])
    effective = effective_floor_kwh(bat, matrix, horizon=len(matrix), e_init=e_init, dt_h=dt_h)
    if effective is not None:
        plan = effective[0]
        if any(reserve_above_device_floor(bat, plan.floor_kwh[:1], plan.base_kwh)):
            return control, False
    return (MODE_AUTOMATIK, 0.0, 99.0), True
