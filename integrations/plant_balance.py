"""Topology P2: generator-side coverage and derived house-load balance."""
from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

from ehal.ess_fields import ess_field
from ehal.required_signals import grid_tied_house_batteries  # noqa: F401  (re-export)

DEFAULT_BALANCE_TOLERANCE_PCT = 5.0
DEFAULT_BALANCE_TOLERANCE_W = 100.0

# A battery outside the Live scenario that reports more than this is running, not idle.
LEFT_OUT_BATTERY_MIN_W = 50.0

ReadEssPowerW = Callable[[str], float | None]

logger = logging.getLogger(__name__)
_left_out_warned: set[str] = set()


def plant_batteries(
    batteries: list[dict],
    inverters: list[dict],
    *,
    to_w: Callable[[float], float | None],
) -> list[dict]:
    """``batteries`` of the Live scenario: only these are the running plant.

    ``components.json`` may hold more, e.g. one to compare with in the Scenario Explorer.
    Without a resolved Live scenario all of them count. Raises ``ValueError`` when the
    scenario names a battery that ``batteries`` does not have.

    A left-out battery that reports power is logged once: its power would count as house
    load. ``to_w`` converts a value of the push inbox to W.
    """
    from house_config.ess_bindings import live_battery_ids

    live_ids = live_battery_ids()
    if live_ids is None:
        return batteries
    by_id = {str(b.get("id") or "").strip(): b for b in batteries}
    unknown = sorted(live_ids - by_id.keys())
    if unknown:
        raise ValueError(
            "Cannot derive plant sens_ess_power: the Live scenario names batteries that "
            f"components.json does not have ({', '.join(unknown)})."
        )
    left_out = [b for bid, b in by_id.items() if bid not in live_ids]
    for bat in grid_tied_house_batteries(left_out, inverters):
        _warn_when_running(str(bat.get("id") or "").strip(), to_w)
    return [b for bid, b in by_id.items() if bid in live_ids]


def _warn_when_running(battery_id: str, to_w: Callable[[float], float | None]) -> None:
    from runtime_store.loxone_push_inbox import read_push_value

    if not battery_id or battery_id in _left_out_warned:
        return
    raw, _state = read_push_value(ess_field(battery_id, "sens_ess_power"))
    power_w = None if raw is None else to_w(raw)
    if power_w is None or abs(power_w) < LEFT_OUT_BATTERY_MIN_W:
        return
    _left_out_warned.add(battery_id)
    logger.warning(
        "Batterie '%s' meldet %.0f W, gehört aber nicht zum Ist-Szenario: Ihre Leistung zählt "
        "als Hauslast. Ist sie in Betrieb, gehört sie ins Ist-Szenario.",
        battery_id,
        power_w,
    )


def balance_tolerances_from_plant(
    plant: Mapping[str, Any] | None,
) -> tuple[float, float]:
    """Return (pct, w) from plant or Topology P2 defaults."""
    raw = plant if isinstance(plant, Mapping) else {}
    pct = raw.get("balance_tolerance_pct")
    watts = raw.get("balance_tolerance_w")
    try:
        pct_f = (
            float(pct)
            if pct is not None and pct != ""
            else DEFAULT_BALANCE_TOLERANCE_PCT
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"plant.balance_tolerance_pct ungültig: {pct!r}."
        ) from exc
    try:
        w_f = (
            float(watts)
            if watts is not None and watts != ""
            else DEFAULT_BALANCE_TOLERANCE_W
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"plant.balance_tolerance_w ungültig: {watts!r}."
        ) from exc
    if pct_f < 0.0:
        raise ValueError("plant.balance_tolerance_pct muss >= 0 sein.")
    if w_f < 0.0:
        raise ValueError("plant.balance_tolerance_w muss >= 0 sein.")
    return pct_f, w_f


def sum_grid_tied_house_ess_power_w(
    *,
    batteries: list[dict],
    inverters: list[dict],
    read_power_w: ReadEssPowerW,
) -> float:
    """Plant ``sens_ess_power`` = Σ grid-tied house ``ess.{id}.sens_ess_power``.

    Zero eligible batteries → ``0.0``. Missing binding/value for any eligible
    battery fails loud (same pattern as plant PV derive).
    """
    eligible = grid_tied_house_batteries(batteries, inverters)
    if not eligible:
        return 0.0
    total = 0.0
    missing: list[str] = []
    for bat in eligible:
        bid = str(bat.get("id") or "").strip()
        if not bid:
            missing.append("?")
            continue
        value = read_power_w(bid)
        if value is None:
            missing.append(bid)
            continue
        total += float(value)
    if missing:
        fields = ", ".join(ess_field(bid, "sens_ess_power") for bid in missing)
        raise ValueError(
            "Cannot derive plant sens_ess_power: incomplete grid-tied house "
            f"ESS power coverage (missing: {fields}). Map "
            "ess.{id}.sens_ess_power for every grid-tied house battery."
        )
    return total


def derive_sens_power_consumers_w(
    telemetry: dict[str, Any],
    *,
    plant_pv_w: float,
    tolerance_pct: float = DEFAULT_BALANCE_TOLERANCE_PCT,
    tolerance_w: float = DEFAULT_BALANCE_TOLERANCE_W,
) -> float:
    """House load W: mapped value if present, else PV + grid + ESS with tolerance.

    ``plant_pv_w`` is plant AC PV from ``derive_plant_pv_ac_w`` (not a telemetry
    field). EHAL signs: grid ``+`` = import, ESS ``+`` = discharge.
    Raw balance below ``-max(w, pct/100 · P_PV)`` is a telemetry error, not ``0``.
    """
    mapped = telemetry.get("sens_power_consumers")
    if mapped is not None:
        return max(0.0, float(mapped))
    pv = max(0.0, float(plant_pv_w))
    grid = float(telemetry["sens_grid_power_active"])
    # Battery-less plants may omit ESS (→ 0). Plants with grid-tied house
    # batteries must set sens_ess_power via sum_grid_tied_house_ess_power_w.
    ess = float(telemetry.get("sens_ess_power") or 0.0)
    raw = pv + grid + ess
    floor = -max(float(tolerance_w), float(tolerance_pct) / 100.0 * pv)
    if raw < floor:
        raise ValueError(
            "House balance telemetry error: derived load "
            f"{raw:.1f} W is below floor {floor:.1f} W "
            f"(tolerance_pct={tolerance_pct}, tolerance_w={tolerance_w}, "
            f"P_PV={pv:.1f} W)."
        )
    if raw < 0.0:
        return 0.0
    return raw
