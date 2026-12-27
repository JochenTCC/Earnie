"""Constraints of EVs that are not assigned to a wallbox."""
from __future__ import annotations

import logging
from itertools import combinations
from typing import Any

import pulp

from house_config.wallboxes import VIEW_DYNAMIC_KEY, VIEW_POOL_KEY, wallbox_max_power_kw

from .milp_consumer_vars import _flex_power_at_t
from .milp_horizon_types import MilpHorizonModel

logger = logging.getLogger(__name__)

MAX_POOL_WALLBOXES = 8


def _pool_evs(model: MilpHorizonModel) -> list[dict[str, Any]]:
    return [
        c
        for c in model.planned_consumers
        if c.get(VIEW_POOL_KEY) and str(c["id"]) in model.consumer_on
    ]


def _groups(evs: list[dict[str, Any]]) -> list[tuple[list[dict[str, Any]], list[str]]]:
    remaining = list(evs)
    out: list[tuple[list[dict[str, Any]], list[str]]] = []
    while remaining:
        group = [remaining.pop(0)]
        boxes = set(group[0][VIEW_POOL_KEY])
        grew = True
        while grew:
            grew = False
            for ev in list(remaining):
                if boxes & set(ev[VIEW_POOL_KEY]):
                    group.append(ev)
                    boxes |= set(ev[VIEW_POOL_KEY])
                    remaining.remove(ev)
                    grew = True
        out.append((group, sorted(boxes)))
    return out


def _wallbox_max_kw(evs: list[dict[str, Any]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for ev in evs:
        for wallbox in ev.get(VIEW_DYNAMIC_KEY) or []:
            out.setdefault(wallbox["id"], wallbox_max_power_kw(wallbox))
    return out


def _check_group_size(group: list[dict[str, Any]], boxes: list[str]) -> None:
    if len(boxes) > MAX_POOL_WALLBOXES:
        raise ValueError(
            f"Dynamische E-Autos {sorted(str(e['id']) for e in group)} teilen sich "
            f"{len(boxes)} Wallboxen; die Pool-Planung unterstützt höchstens "
            f"{MAX_POOL_WALLBOXES} Wallboxen je Gruppe."
        )


def _binding_subsets(
    group: list[dict[str, Any]], boxes: list[str]
) -> list[tuple[tuple[str, ...], list[dict[str, Any]]]]:
    subsets: list[tuple[tuple[str, ...], list[dict[str, Any]]]] = []
    for size in range(1, len(boxes) + 1):
        for subset in combinations(boxes, size):
            inside = set(subset)
            members = [e for e in group if set(e[VIEW_POOL_KEY]) <= inside]
            if not members:
                continue
            full = size == len(boxes)
            if len(members) > size or (full and len(members) > 1):
                subsets.append((subset, members))
    return subsets


def _add_slot_constraints(
    model: MilpHorizonModel,
    subsets: list[tuple[tuple[str, ...], list[dict[str, Any]]]],
    n_boxes: int,
    max_kw: dict[str, float],
    t: int,
) -> int:
    added = 0
    for subset, members in subsets:
        if len(members) > len(subset):
            model.prob += (
                pulp.lpSum(model.consumer_on[str(e["id"])][t] for e in members)
                <= len(subset),
                f"ev_pool_n_{'_'.join(subset)}_{t}",
            )
            added += 1
        if len(subset) == n_boxes and len(members) > 1:
            model.prob += (
                pulp.lpSum(
                    _flex_power_at_t(
                        e,
                        model.consumer_on,
                        model.consumer_p,
                        model.consumer_milp_charge_kw[str(e["id"])],
                        t,
                    )
                    for e in members
                )
                <= sum(max_kw[w] for w in subset),
                f"ev_pool_kw_{'_'.join(subset)}_{t}",
            )
            added += 1
    return added


def add_ev_pool_constraints(model: MilpHorizonModel) -> int:
    """Add the pool constraints for every slot; returns the number of constraints."""
    evs = _pool_evs(model)
    if not evs:
        return 0
    max_kw = _wallbox_max_kw(evs)
    added = 0
    for group, boxes in _groups(evs):
        _check_group_size(group, boxes)
        subsets = _binding_subsets(group, boxes)
        for t in range(model.horizon):
            added += _add_slot_constraints(model, subsets, len(boxes), max_kw, t)
    logger.debug("MILP: %s Pool-Nebenbedingungen für dynamische E-Autos.", added)
    return added
