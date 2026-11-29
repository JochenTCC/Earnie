"""PV snow switch: scaled forecast and release check (``docs/dev/pv-snow-switch.md``).

The factor multiplies the raw per-plane weather forecast in every planning slot; slot 0
is overwritten with the measured plant PV afterwards (``live_consumption``), as before.

Errors of the switch never stop a daemon cycle: :func:`run_daemon_check` logs them as
ERROR and returns ``{"error": …}`` for the run log; the matrix then uses the unscaled
forecast (``live_planning_matrix._snow_factors_for_planning``), and the Monitor panel
shows the error.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from runtime_store import pv_snow_state

logger = logging.getLogger(__name__)

# Release rule (decided 2026-11-29: constants, not configuration).
RELEASE_SHARE = 0.5
RELEASE_QUARTER_HOURS = 3
JUDGEABLE_KW_PER_KWP = 0.1


def apply_snow_factors(
    by_system: dict[str, list[float]],
    factors: dict[str, float],
) -> dict[str, list[float]]:
    """Per-plane series × factor for the marked planes; other planes unchanged."""
    unknown = sorted(set(factors) - set(by_system))
    if unknown:
        raise ValueError(
            f"Schnee-Schalter: PV-Fläche(n) {', '.join(unknown)} ohne PV-Prognose."
        )
    return {
        sid: (
            [round(float(v) * factors[sid], 3) for v in series]
            if sid in factors
            else list(series)
        )
        for sid, series in by_system.items()
    }


def markable_planes(pv_systems: list[dict]) -> list[dict]:
    """Planes the switch can mark: with an inverter (release check) and kWp > 0."""
    return [
        p
        for p in pv_systems
        if str(p.get("inverter_id") or "").strip() and float(p.get("pv_kwp") or 0.0) > 0.0
    ]


def quarter_hour_start(now: datetime) -> datetime:
    return now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)


@dataclass
class GroupCheck:
    """One measurement group of the release check (a plane or an inverter)."""

    planes: list[str]
    source: str  # measured field id, or why the group cannot be measured
    measured_kw: float | None = None
    expected_kw: float = 0.0
    kwp: float = 0.0
    judgeable: bool = False
    share: float | None = None


@dataclass
class ReleaseResult:
    state: dict[str, Any]
    released: list[tuple[str, str]] = field(default_factory=list)
    groups: list[GroupCheck] = field(default_factory=list)


def _pv_key(pid: str) -> str:
    from ehal.pv_fields import pv_field

    return pv_field(pid, "sens_pv_production_active")


def _inv_key(iid: str) -> str:
    from ehal.inverter_fields import inv_field

    return inv_field(iid, "sens_inv_power_pv")


def build_groups(
    marked: list[str],
    *,
    pv_systems: list[dict],
    raw_kw: dict[str, float],
    scoped_live_w: dict[str, float],
) -> list[GroupCheck]:
    """Measurement groups of the marked (configured) planes.

    A plane with its own pushed / read ``pv.{id}.sens_pv_production_active`` is its own
    group; the others are grouped by inverter, measured = inverter PV minus the other
    planes on it (their own measurement if present, else their raw forecast). A group
    that cannot be measured keeps ``measured_kw`` None (named in ``source``).
    """
    by_id = {str(p["id"]): p for p in pv_systems}

    def _own_kw(pid: str) -> float | None:
        value = scoped_live_w.get(_pv_key(pid))
        return None if value is None else max(0.0, float(value)) / 1000.0

    def _kwp(pid: str) -> float:
        return float(by_id[pid].get("pv_kwp") or 0.0)

    groups: list[GroupCheck] = []
    by_inverter: dict[str, list[str]] = {}
    for pid in marked:
        own = _own_kw(pid)
        if own is not None:
            groups.append(
                GroupCheck(
                    planes=[pid],
                    source=_pv_key(pid),
                    measured_kw=own if pid in raw_kw else None,
                    expected_kw=float(raw_kw.get(pid, 0.0)),
                    kwp=_kwp(pid),
                )
            )
            continue
        iid = str(by_id[pid].get("inverter_id") or "").strip()
        if not iid:
            groups.append(GroupCheck(planes=[pid], source="kein Wechselrichter"))
            continue
        by_inverter.setdefault(iid, []).append(pid)

    for iid, planes in sorted(by_inverter.items()):
        group = GroupCheck(
            planes=sorted(planes),
            source=_inv_key(iid),
            expected_kw=sum(float(raw_kw.get(p, 0.0)) for p in planes),
            kwp=sum(_kwp(p) for p in planes),
        )
        inv_w = scoped_live_w.get(_inv_key(iid))
        others = [
            pid
            for pid, pv in by_id.items()
            if str(pv.get("inverter_id") or "").strip() == iid and pid not in planes
        ]
        missing_raw = sorted(
            {p for p in planes if p not in raw_kw}
            | {p for p in others if p not in raw_kw and _own_kw(p) is None}
        )
        if missing_raw:
            group.source = f"Rohprognose fehlt: {', '.join(missing_raw)}"
        elif inv_w is not None:
            other_kw = 0.0
            for pid in others:
                own = _own_kw(pid)
                other_kw += own if own is not None else float(raw_kw[pid])
            group.measured_kw = max(0.0, float(inv_w) / 1000.0 - other_kw)
        groups.append(group)
    return groups


def evaluate_release(
    state: dict[str, Any],
    *,
    now: datetime,
    pv_systems: list[dict],
    raw_slot0_kw: dict[str, float],
    scoped_live_w: dict[str, float],
) -> ReleaseResult:
    """Time limit, removed planes and the measured-share rule at ``now``.

    The share rule counts judged quarter-hours: the first judged cycle of a quarter-hour
    counts (or resets), later cycles in the same quarter-hour are ignored.
    """
    known = {str(p["id"]) for p in pv_systems}
    state, released = pv_snow_state.expire(state, now=now, known_planes=known)
    marked = sorted(state["planes"])
    if not marked:
        return ReleaseResult(state=state, released=released)
    groups = build_groups(
        marked, pv_systems=pv_systems, raw_kw=raw_slot0_kw, scoped_live_w=scoped_live_w
    )
    slot = quarter_hour_start(now).isoformat()
    planes = {k: dict(v) for k, v in state["planes"].items()}
    to_release: list[str] = []
    for group in groups:
        if group.measured_kw is None:
            logger.warning(
                "PV-Schnee-Schalter %s: kein Messwert (%s) — nicht bewertbar.",
                ", ".join(group.planes),
                group.source,
            )
            continue
        group.judgeable = (
            group.kwp > 0.0
            and group.expected_kw > 0.0
            and group.expected_kw >= JUDGEABLE_KW_PER_KWP * group.kwp
        )
        if not group.judgeable:
            continue
        group.share = group.measured_kw / group.expected_kw
        for pid in group.planes:
            if planes[pid]["last_counted_slot"] == slot:
                continue
            planes[pid]["last_counted_slot"] = slot
            if group.share >= RELEASE_SHARE:
                planes[pid]["good_cycles"] = int(planes[pid]["good_cycles"]) + 1
            else:
                planes[pid]["good_cycles"] = 0
        if all(planes[p]["good_cycles"] >= RELEASE_QUARTER_HOURS for p in group.planes):
            to_release.extend(group.planes)
    state = {"planes": planes, "history": list(state["history"])}
    if to_release:
        state = pv_snow_state.release(
            state, to_release, now=now, reason=pv_snow_state.REASON_MEASURED_SHARE
        )
        released.extend((p, pv_snow_state.REASON_MEASURED_SHARE) for p in to_release)
    return ReleaseResult(state=state, released=released, groups=groups)


def run_log_entry(state: dict[str, Any], *, now: datetime) -> dict[str, Any] | None:
    """``pv_snow`` field of the optimization history row (None when inactive)."""
    factors = pv_snow_state.active_factors(state, now=now)
    if not factors:
        return None
    return {
        "planes": factors,
        "until": {p: state["planes"][p]["until"] for p in sorted(factors)},
    }


def run_daemon_check(optimization_matrix: list) -> dict[str, Any] | None:
    """Release check of one daemon cycle; persists the state, returns the run-log field.

    Never raises: an error is logged as ERROR and returned as ``{"error": …}`` so the
    cycle goes on planning and writing setpoints.
    """
    try:
        return _run_daemon_check(optimization_matrix)
    except Exception as exc:  # noqa: BLE001 — the switch must not stop the cycle
        logger.error("PV-Schnee-Schalter: Prüfung fehlgeschlagen: %s", exc, exc_info=True)
        return {"error": str(exc)}


def _run_daemon_check(optimization_matrix: list) -> dict[str, Any] | None:
    from zoneinfo import ZoneInfo

    import config
    from integrations import ehal_live
    from runtime_store.planning_clock import planning_now

    base = pv_snow_state.load_state()
    if not base["planes"]:
        return None
    now = planning_now(ZoneInfo(config.get_planning_timezone()))
    pv_systems = list(config.get_planning_pv_systems())
    row0 = optimization_matrix[0] if optimization_matrix else {}
    # Without an active factor at matrix time the per-plane series of slot 0 is raw.
    raw = row0.get("expected_p_pv_by_system_raw")
    if raw is None:
        raw = row0.get("expected_p_pv_by_system") or {}
    scoped = ehal_live.collect_scoped_pv_live_w()
    result = evaluate_release(
        base,
        now=now,
        pv_systems=pv_systems,
        raw_slot0_kw={str(k): float(v) for k, v in raw.items()},
        scoped_live_w=scoped,
    )
    for group in result.groups:
        if group.share is not None:
            logger.info(
                "PV-Schnee-Schalter %s: gemessen %.2f kW / Prognose %.2f kW = %.0f %% (%s).",
                ", ".join(group.planes),
                group.measured_kw,
                group.expected_kw,
                group.share * 100.0,
                group.source,
            )
    # Re-read right before saving: a UI click during the live read must not be lost.
    merged = pv_snow_state.merge_daemon_result(
        pv_snow_state.load_state(), base, result.state
    )
    pv_snow_state.save_state(merged)
    for plane, reason in result.released:
        if plane not in merged["planes"]:
            logger.info("PV-Schnee-Schalter beendet (%s): %s.", plane, reason)
    return run_log_entry(merged, now=now)
