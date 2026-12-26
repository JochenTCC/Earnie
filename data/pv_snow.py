"""PV snow switch: scaled forecast and release check (internal doc ``pv-snow-switch``).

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
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from typing import Any

from runtime_store import pv_snow_state

logger = logging.getLogger(__name__)

# Release rule (decided 2026-11-29: constants, not configuration).
RELEASE_SHARE = 0.5
RELEASE_QUARTER_HOURS = 3
JUDGEABLE_KW_PER_KWP = 0.1


def apply_snow_factors(
    by_system: dict[str, list[float]],
    entries: dict[str, tuple[float, datetime]],
    *,
    slot_starts: list[datetime],
) -> dict[str, list[float]]:
    """Per-plane series × factor for the marked planes, only in slots before ``until``.

    ``entries``: plane id → (factor, until). Slots that start at or after a plane's
    ``until`` keep the raw forecast: the switch has ended by then at the latest. Other
    planes stay unchanged.
    """
    unknown = sorted(set(entries) - set(by_system))
    if unknown:
        raise ValueError(
            f"Schnee-Schalter: PV-Fläche(n) {', '.join(unknown)} ohne PV-Prognose."
        )
    for sid, series in by_system.items():
        if sid in entries and len(series) != len(slot_starts):
            raise ValueError(
                f"Schnee-Schalter: PV-Prognose von '{sid}' hat {len(series)} Werte, "
                f"Planung {len(slot_starts)} Slots."
            )
    out: dict[str, list[float]] = {}
    for sid, series in by_system.items():
        if sid not in entries:
            out[sid] = list(series)
            continue
        factor, until = entries[sid]
        out[sid] = [
            round(float(v) * factor, 3) if start < until else float(v)
            for v, start in zip(series, slot_starts)
        ]
    return out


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
    groups: list[GroupCheck] = []
    by_inverter: dict[str, list[str]] = {}
    for pid in marked:
        own = _own_kw(pid, scoped_live_w)
        if own is not None:
            groups.append(
                GroupCheck(
                    planes=[pid],
                    source=_pv_key(pid),
                    measured_kw=own if pid in raw_kw else None,
                    expected_kw=float(raw_kw.get(pid, 0.0)),
                    kwp=_plane_kwp(by_id, pid),
                )
            )
            continue
        iid = str(by_id[pid].get("inverter_id") or "").strip()
        if not iid:
            groups.append(GroupCheck(planes=[pid], source="kein Wechselrichter"))
            continue
        by_inverter.setdefault(iid, []).append(pid)

    for iid, planes in sorted(by_inverter.items()):
        groups.append(
            _inverter_group(
                iid, planes, by_id=by_id, raw_kw=raw_kw, scoped_live_w=scoped_live_w
            )
        )
    return groups


def _own_kw(pid: str, scoped_live_w: dict[str, float]) -> float | None:
    """The plane's own measured PV in kW (floored at 0); None without a measurement."""
    value = scoped_live_w.get(_pv_key(pid))
    return None if value is None else max(0.0, float(value)) / 1000.0


def _plane_kwp(by_id: dict[str, dict], pid: str) -> float:
    return float(by_id[pid].get("pv_kwp") or 0.0)


def _inverter_group(
    iid: str,
    planes: list[str],
    *,
    by_id: dict[str, dict],
    raw_kw: dict[str, float],
    scoped_live_w: dict[str, float],
) -> GroupCheck:
    """Group of the marked planes on inverter ``iid`` without their own measurement."""
    group = GroupCheck(
        planes=sorted(planes),
        source=_inv_key(iid),
        expected_kw=sum(float(raw_kw.get(p, 0.0)) for p in planes),
        kwp=sum(_plane_kwp(by_id, p) for p in planes),
    )
    inv_w = scoped_live_w.get(_inv_key(iid))
    others = [
        pid
        for pid, pv in by_id.items()
        if str(pv.get("inverter_id") or "").strip() == iid and pid not in planes
    ]
    missing_raw = sorted(
        {p for p in planes if p not in raw_kw}
        | {p for p in others if p not in raw_kw and _own_kw(p, scoped_live_w) is None}
    )
    if missing_raw:
        group.source = f"Rohprognose fehlt: {', '.join(missing_raw)}"
    elif inv_w is not None:
        other_kw = 0.0
        for pid in others:
            own = _own_kw(pid, scoped_live_w)
            other_kw += own if own is not None else float(raw_kw[pid])
        group.measured_kw = max(0.0, float(inv_w) / 1000.0 - other_kw)
    return group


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
        if _judge_group(group, planes, slot=slot):
            to_release.extend(group.planes)
    state = {"planes": planes, "history": list(state["history"])}
    if to_release:
        state = pv_snow_state.release(
            state, to_release, now=now, reason=pv_snow_state.REASON_MEASURED_SHARE
        )
        released.extend((p, pv_snow_state.REASON_MEASURED_SHARE) for p in to_release)
    return ReleaseResult(state=state, released=released, groups=groups)


def _judge_group(group: GroupCheck, planes: dict[str, dict], *, slot: str) -> bool:
    """Share rule for one measured group; True when all its planes reached the release count.

    Sets ``group.judgeable`` / ``group.share`` and counts (or resets) the quarter-hour
    ``slot`` once per plane in ``planes`` (updated in place).
    """
    group.judgeable = (
        group.kwp > 0.0
        and group.expected_kw > 0.0
        and group.expected_kw >= JUDGEABLE_KW_PER_KWP * group.kwp
    )
    if not group.judgeable:
        return False
    group.share = group.measured_kw / group.expected_kw
    for pid in group.planes:
        if planes[pid]["last_counted_slot"] == slot:
            continue
        planes[pid]["last_counted_slot"] = slot
        if group.share >= RELEASE_SHARE:
            planes[pid]["good_cycles"] = int(planes[pid]["good_cycles"]) + 1
        else:
            planes[pid]["good_cycles"] = 0
    return all(planes[p]["good_cycles"] >= RELEASE_QUARTER_HOURS for p in group.planes)


# --- frost-free day (decided 2026-11-29) ---------------------------------------

FREEZING_C = 0.0
FROST_DAY_MIN_SAMPLE_SHARE = 0.8
FORECAST_DAYS_MAX = 15  # Open-Meteo serves up to 16 days from today

SOURCE_MEASURED = "sens_temperature_outside"
SOURCE_OPEN_METEO = "open_meteo"

END_FORECAST_FROST_FREE = "forecast_frost_free_day"
END_NO_FROST_FREE_DAY = "no_frost_free_day_in_forecast"
END_NO_FORECAST = "no_forecast"


def quarter_hours_in_day(day: date, tz: tzinfo) -> int:
    """Quarter-hours of the local calendar day (92 / 96 / 100 on DST days)."""
    start = datetime.combine(day, time(0), tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz).astimezone(
        timezone.utc
    )
    return int((end - start) / timedelta(minutes=15))


def _since_date(entry: dict[str, Any], plane: str, tz: tzinfo) -> date:
    return pv_snow_state.plane_since(entry, plane).astimezone(tz).date()


def sample_frost(
    state: dict[str, Any], *, now: datetime, temp_c: float | None
) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """One outdoor sample per quarter-hour per plane; release after a frost-free day.

    A finished calendar day D (planning timezone) counts when D lies after the activation
    day and has samples for at least 80 % of its quarter-hours; it releases the plane when
    no sample was below 0 °C. A day with too few samples does not count (WARNING).
    ``temp_c`` None (no source) adds no sample.
    """
    tz = now.tzinfo
    slot = quarter_hour_start(now).isoformat()
    today = now.date()
    planes = {k: dict(v) for k, v in state["planes"].items()}
    to_release: list[str] = []
    for plane, entry in sorted(planes.items()):
        bucket = entry["frost_day"]
        if bucket is not None and bucket["date"] != today.isoformat():
            if _finished_day_releases(plane, entry, bucket, tz):
                to_release.append(plane)
                continue
            bucket = None
        _record_frost_sample(entry, bucket, temp_c=temp_c, slot=slot, today=today)
    out = {"planes": planes, "history": list(state["history"])}
    if to_release:
        out = pv_snow_state.release(
            out, to_release, now=now, reason=pv_snow_state.REASON_FROST_FREE_DAY
        )
    return out, [(p, pv_snow_state.REASON_FROST_FREE_DAY) for p in to_release]


def _finished_day_releases(
    plane: str, entry: dict[str, Any], bucket: dict[str, Any], tz: tzinfo
) -> bool:
    """True when the finished day of ``bucket`` counts and had no frost sample.

    A day not after the activation day never counts; one with too few samples is
    logged (WARNING) and does not count either.
    """
    day = date.fromisoformat(bucket["date"])
    total = quarter_hours_in_day(day, tz)
    if day <= _since_date(entry, plane, tz):
        return False
    if bucket["samples"] < FROST_DAY_MIN_SAMPLE_SHARE * total:
        logger.warning(
            "PV-Schnee-Schalter %s: %s zählt nicht für die Frosttag-Regel — nur "
            "%d von %d Viertelstunden mit Außentemperatur.",
            plane,
            day.isoformat(),
            bucket["samples"],
            total,
        )
        return False
    return not bucket["frost"]


def _record_frost_sample(
    entry: dict[str, Any],
    bucket: dict[str, Any] | None,
    *,
    temp_c: float | None,
    slot: str,
    today: date,
) -> None:
    """Store today's bucket in ``entry``, plus the sample when this quarter-hour has none yet."""
    if temp_c is None or entry["last_temp_slot"] == slot:
        entry["frost_day"] = bucket
        return
    if bucket is None:
        bucket = {"date": today.isoformat(), "frost": False, "samples": 0}
    entry["frost_day"] = {
        "date": bucket["date"],
        "frost": bool(bucket["frost"] or float(temp_c) < FREEZING_C),
        "samples": int(bucket["samples"]) + 1,
    }
    entry["last_temp_slot"] = slot


def read_outdoor_now_c(now: datetime) -> tuple[float | None, str | None]:
    """Measured ``sens_temperature_outside`` if readable, else Open-Meteo for this hour.

    "Measured" is the plant binding of the house profile read from the EHAL push inbox
    (Loxone push, HA push carrier). Without a binding (or on backends without a push value,
    e.g. OpenEMS) Earnie uses Open-Meteo; a mapped binding without a value is logged.
    """
    from data.outdoor_forecast import get_hourly_outdoor_forecast_c

    measured = _read_measured_outdoor_c()
    if measured is not None:
        return float(measured), SOURCE_MEASURED
    try:
        hour = now.replace(minute=0, second=0, microsecond=0)
        value = get_hourly_outdoor_forecast_c(horizon=1, start=hour)[0]
    except Exception as exc:  # noqa: BLE001 — no sample this quarter-hour, logged
        logger.warning(
            "PV-Schnee-Schalter: keine Außentemperatur (Sensor nicht gemappt/lesbar, "
            "Open-Meteo: %s) — keine Frost-Probe.",
            exc,
        )
        return None, None
    return float(value), SOURCE_OPEN_METEO


def _read_measured_outdoor_c() -> float | None:
    """``sens_temperature_outside`` of the house profile; None when unmapped or no value."""
    from house_config.profiles_store import load_default_house_profiles_doc
    from integrations.ehal_live import read_optional_temp_c
    from settings.ehal_marker_resolve import marker_sens_temperature_outside

    try:
        house = load_default_house_profiles_doc()
        if house is None:
            logger.warning(
                "PV-Schnee-Schalter: house_profiles nicht geladen — Außentemperatur aus "
                "Open-Meteo."
            )
            return None
        address = marker_sens_temperature_outside(house_doc=house)
        if not address:
            return None  # not mapped: Open-Meteo by design (documented)
        value = read_optional_temp_c(address)
    except Exception as exc:  # noqa: BLE001 — sample from Open-Meteo instead, logged
        logger.warning(
            "PV-Schnee-Schalter: sens_temperature_outside nicht lesbar (%s) — Open-Meteo.", exc
        )
        return None
    if value is None:
        logger.warning(
            "PV-Schnee-Schalter: sens_temperature_outside (%s) ohne Wert — Open-Meteo.",
            address,
        )
        return None
    return float(value)


def fetch_day_forecasts(now: datetime, *, days: int) -> dict[date, list[float]]:
    """Open-Meteo hourly °C per local day from today 00:00 (complete days only)."""
    from data.outdoor_forecast import get_hourly_outdoor_forecast_c

    # Wall clock (naive): every day has its 24 hours here, also at a clock change.
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    values = get_hourly_outdoor_forecast_c(horizon=24 * days, start=midnight)
    return {
        now.date() + timedelta(days=idx): [float(v) for v in values[idx * 24 : idx * 24 + 24]]
        for idx in range(len(values) // 24)
    }


def planned_end(
    entry: dict[str, Any],
    plane: str,
    *,
    now: datetime,
    day_forecasts: dict[date, list[float]] | None,
) -> tuple[datetime, str]:
    """When the planner stops treating ``plane`` as covered.

    End of the first day D after the activation day that is frost-free: for today the
    samples seen so far plus the forecast from the current hour on, for later days the
    whole-day forecast. None found → the safety limit ``until``. ``day_forecasts`` None
    (forecast failed, logged by :func:`planned_ends`) → ``until`` as well.
    """
    tz = now.tzinfo
    until = pv_snow_state.plane_until(entry, plane)
    if day_forecasts is None:
        return until, END_NO_FORECAST
    since_day = _since_date(entry, plane, tz)
    bucket = entry["frost_day"]
    for day in sorted(day_forecasts):
        if day <= since_day or day < now.date():
            continue
        temps = day_forecasts[day]
        if day == now.date():
            seen_frost = bool(
                bucket is not None and bucket["date"] == day.isoformat() and bucket["frost"]
            )
            frost = seen_frost or any(t < FREEZING_C for t in temps[now.hour :])
        else:
            frost = any(t < FREEZING_C for t in temps)
        if not frost:
            end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=tz)
            if end < until:
                return end, END_FORECAST_FROST_FREE
            break
    return until, END_NO_FROST_FREE_DAY


def planned_ends(
    state: dict[str, Any], *, now: datetime
) -> dict[str, tuple[datetime, str]]:
    """Planned end per active plane; one forecast fetch for all planes."""
    active = pv_snow_state.active_factors(state, now=now)
    if not active:
        return {}
    last_until = max(pv_snow_state.plane_until(state["planes"][p], p) for p in active)
    days = max(1, min(FORECAST_DAYS_MAX, (last_until.date() - now.date()).days + 1))
    forecasts: dict[date, list[float]] | None
    try:
        forecasts = fetch_day_forecasts(now, days=days)
    except Exception as exc:  # noqa: BLE001 — planning goes on until the safety limit
        logger.warning(
            "PV-Schnee-Schalter: Temperaturprognose nicht verfügbar (%s) — Planung ohne PV "
            "bis zur Sicherheitsgrenze.",
            exc,
        )
        forecasts = None
    return {
        p: planned_end(state["planes"][p], p, now=now, day_forecasts=forecasts)
        for p in sorted(active)
    }


PANEL_FROST_DAYS = 2  # today and tomorrow (decided 2026-12-10)


def frost_today_or_tomorrow(now: datetime) -> bool:
    """True when the Open-Meteo forecast has an hour below 0 °C today or tomorrow.

    Decides whether the Monitor panel shows the switch (whole days, so a frosty night
    that has already passed still counts today). Raises when the forecast cannot be
    fetched or lacks one of the days; the panel then shows itself with a hint.
    """
    days = fetch_day_forecasts(now, days=PANEL_FROST_DAYS)
    wanted = [now.date() + timedelta(days=i) for i in range(PANEL_FROST_DAYS)]
    missing = [d.isoformat() for d in wanted if d not in days]
    if missing:
        raise ValueError(f"Temperaturprognose ohne {', '.join(missing)}")
    return any(t < FREEZING_C for d in wanted for t in days[d])


def run_log_entry(state: dict[str, Any], *, now: datetime) -> dict[str, Any] | None:
    """``pv_snow`` field of the optimization history row (None when inactive)."""
    factors = pv_snow_state.active_factors(state, now=now)
    if not factors:
        return None
    return {
        "planes": factors,
        "until": {p: state["planes"][p]["until"] for p in sorted(factors)},
        "planned_end": {p: state["planes"][p]["planned_end"] for p in sorted(factors)},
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
    state, released = result.state, list(result.released)
    if state["planes"]:
        temp_c, temp_source = read_outdoor_now_c(now)
        if temp_c is not None:
            logger.info(
                "PV-Schnee-Schalter: Außentemperatur %.1f °C (%s).", temp_c, temp_source
            )
        state, frost_released = sample_frost(state, now=now, temp_c=temp_c)
        released.extend(frost_released)
    for plane, (end, reason) in planned_ends(state, now=now).items():
        state["planes"][plane]["planned_end"] = end.isoformat()
        state["planes"][plane]["planned_end_reason"] = reason
    # Re-read right before saving: a UI click during the live read must not be lost.
    merged = pv_snow_state.merge_daemon_result(pv_snow_state.load_state(), base, state)
    pv_snow_state.save_state(merged)
    for plane, reason in released:
        if plane not in merged["planes"]:
            logger.info("PV-Schnee-Schalter beendet (%s): %s.", plane, reason)
    return run_log_entry(merged, now=now)
