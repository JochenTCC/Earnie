"""High-rate plant/flex power sampling for QH slot-mean Produktiv-Log Ist."""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta
from typing import Any, Callable

from data.live_consumption import build_consumption_snapshot
from optimizer.schedule import QUARTER_HOUR_MINUTES
from optimizer.slot_duration import DEFAULT_DT_H
from runtime_store.deferred_state import DeferredState
from runtime_store.file_metadata import stamp_payload, strip_metadata
from runtime_store.persist_paths import power_interval_sampler_state_file
from runtime_store.power_sampler_counters import (  # noqa: F401 — re-exported
    GRID_IMPORT_SOURCE_COUNTER,
    GRID_IMPORT_SOURCE_MEAN,
    IMPORT_CHANGE_INTERVAL_KEY,
    IMPORT_CHANGED_AT_KEY,
    IMPORT_PUSHED_AT_KEY,
    MIN_IMPORT_WINDOW_SEC,
    _grid_import_from_counter,
    _grid_import_from_samples,
    _import_knots,
    _note_energy_open_anchor,
    _note_import_knot,
    _overlay_energy_counters,
    _parse_push_ts,
    _prune_import_knots,
)
from runtime_store.power_sample_log import (  # noqa: F401 — re-exported
    FIELD_GRID_POWER,
    SAMPLE_LOG_DIRNAME,
    _log_raw_sample,
    sample_log_days,
    sample_log_dir,
)
from runtime_store.power_sampler_samples import (  # noqa: F401 — re-exported
    _append_sample,
    _closing_slot_start,
    _drop_up_to_closed_slot,
    _iso,
    _max_sample_gap_sec,
    _mean_flex,
    _mean_float,
    _parse_ts,
    _sample_from_snapshot,
    _sample_instant,
    _samples_in_interval,
    _utc_instant,
)

logger = logging.getLogger(__name__)

SAMPLE_INTERVAL_SEC = 30
MIN_SAMPLE_COUNT_FOR_MEAN = 3
_SAMPLER_SCHEMA = 1

_PLANT_KEYS = ("pv_kw", "grid_kw", "battery_kw", "house_kw", "baseload_kw", "flex_sum_kw")

# The signal thread ticks while the cycle thread closes slots and adds its decision sample
# (internal doc signal-thread). Every load-change-save of the state file holds this lock, so no
# caller saves over another's change; live reads stay outside it, so a slow read never holds
# up the cycle.
_state_lock = threading.RLock()


def _state_path() -> str:
    return power_interval_sampler_state_file()


def _write_state(path: str, data: dict[str, Any]) -> None:
    payload = stamp_payload(strip_metadata(data), schema_version=_SAMPLER_SCHEMA)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    # Temp file + replace: a stop during the write must not leave a cut-off state file.
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    os.replace(tmp, path)


def _read_state(path: str) -> dict[str, Any]:
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return _empty_state()
    try:
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
        return strip_metadata(raw) if isinstance(raw, dict) else _empty_state()
    except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.warning("power_interval_sampler: state unreadable (%s) — reset.", exc)
        return _empty_state()


def _empty_state() -> dict[str, Any]:
    return {
        "sample_interval_sec": SAMPLE_INTERVAL_SEC,
        "last_tick_at": None,
        "samples": [],
        "energy_anchors": {},
        "import_knots": [],
    }


_STATE = DeferredState(read=_read_state, write=_write_state)


def _load_state(path: str) -> dict[str, Any]:
    return _STATE.load(path)


def _save_state(path: str, data: dict[str, Any], *, now: bool) -> None:
    """``now``: a slot was closed or opened; samples alone wait (``DEFERRED_SAVE_SEC``)."""
    _STATE.save(path, data, now=now)


def _default_read_energy() -> dict[str, dict[str, float]] | None:
    """Plant/flex energy totals: Loxone VO inbox or HA energy entities (2.6.c / Q6)."""
    try:
        import config
        from integrations import ehal_live
        from integrations.loxone_meter_energy import (
            load_live_plant,
            load_live_profile_consumers,
            read_flex_energy_readings,
            read_plant_energy_readings,
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("power_interval_sampler: energy imports failed: %s", exc)
        return None
    if ehal_live.is_ha_backend():
        return _read_ha_energy(ehal_live)
    if ehal_live.is_ehal_network_backend():
        # OpenEMS (and other network backends): no energy side channel yet.
        return None
    if str(config.get("EHAL_BACKEND") or "loxone").strip().lower() not in (
        "",
        "loxone",
        "none",
    ):
        return None
    return _read_loxone_energy(
        load_live_plant,
        read_plant_energy_readings,
        load_live_profile_consumers,
        read_flex_energy_readings,
    )


def _read_ha_energy(ehal_live: Any) -> dict[str, Any] | None:
    """HA energy entities, with the push time of the import counter where the adapter has it."""
    try:
        from integrations.ha_meter_energy import read_ha_plant_energy
        from integrations.loxone_meter_energy import FIELD_GRID_IMPORT

        readings = read_ha_plant_energy()
    except Exception as exc:  # noqa: BLE001
        logger.debug("power_interval_sampler: HA energy read failed: %s", exc)
        return None
    if not readings:
        return readings
    # read_ha_plant_energy had the adapter; its import id names the inbox row.
    try:
        qids = getattr(ehal_live.get_ha_adapter().cfg, "push_read_qids", None) or {}
    except Exception as exc:  # noqa: BLE001 — the counters themselves are read
        # Once per process: the sampler ticks every 30 s.
        log = logger.debug if _HA_PUSH_ID_WARNED else logger.warning
        log(
            "power_interval_sampler: HA-Adapter für die Push-Zeit des Bezugszählers nicht "
            "verfügbar (%s) — Zählerstände ohne Push-Zeit.",
            exc,
        )
        _note_ha_push_id_warned()
        return readings
    return _with_import_push_time(readings, qids.get(FIELD_GRID_IMPORT))


def _read_loxone_energy(
    load_live_plant: Callable[[], Any],
    read_plant_energy_readings: Callable[[Any], Any],
    load_live_profile_consumers: Callable[[], Any],
    read_flex_energy_readings: Callable[[Any], Any],
) -> dict[str, Any] | None:
    """Plant and flex counters of the Loxone VO inbox."""
    readings: dict[str, Any] = {}
    try:
        plant = load_live_plant()
        plant_readings = read_plant_energy_readings(plant)
        if plant_readings:
            readings.update(plant_readings)
    except Exception as exc:  # noqa: BLE001
        logger.debug("power_interval_sampler: plant energy load failed: %s", exc)
    try:
        consumers = load_live_profile_consumers()
        flex_readings = read_flex_energy_readings(consumers)
        if flex_readings:
            readings["flex"] = flex_readings
    except Exception as exc:  # noqa: BLE001
        logger.debug("power_interval_sampler: flex energy load failed: %s", exc)
    from ehal.qualified_ids import qualified_plant_id
    from integrations.loxone_meter_energy import FIELD_GRID_IMPORT

    return _with_import_push_time(readings or None, qualified_plant_id(FIELD_GRID_IMPORT))


_HA_PUSH_ID_WARNED = False


def _note_ha_push_id_warned() -> None:
    global _HA_PUSH_ID_WARNED
    _HA_PUSH_ID_WARNED = True


def _with_import_push_time(
    readings: dict[str, Any] | None, import_id: str | None
) -> dict[str, Any] | None:
    """Add when the import counter value arrived and since when it holds it, so the slot
    boundaries can be interpolated."""
    from integrations.loxone_meter_energy import CHANNEL_GRID
    from runtime_store.ehal_push_inbox import push_change_info, push_last_ts

    grid = (readings or {}).get(CHANNEL_GRID)
    if not isinstance(grid, dict) or "total" not in grid or not import_id:
        return readings
    pushed_at = push_last_ts(import_id)
    if pushed_at is None:
        return readings
    extra: dict[str, Any] = {IMPORT_PUSHED_AT_KEY: pushed_at}
    changed_at, change_interval_s = push_change_info(import_id)
    if changed_at is None:
        _warn_change_time_unknown(import_id)
    else:
        extra[IMPORT_CHANGED_AT_KEY] = changed_at
        extra[IMPORT_CHANGE_INTERVAL_KEY] = change_interval_s
    return {**readings, CHANNEL_GRID: {**grid, **extra}}


_CHANGE_TIME_UNKNOWN_WARNED = False


def _warn_change_time_unknown(import_id: str) -> None:
    global _CHANGE_TIME_UNKNOWN_WARNED
    if _CHANGE_TIME_UNKNOWN_WARNED:
        return
    _CHANGE_TIME_UNKNOWN_WARNED = True
    logger.warning(
        "power_interval_sampler: %s carries no change time (inbox or Shadow feed of an older "
        "version) — counter reads count as unchanged up to the read, a slowly reporting "
        "counter shifts import into the next quarter hour.",
        import_id,
    )


def _read_energy_once(
    read_energy: Callable[[], dict[str, dict[str, float]] | None] | None,
) -> dict[str, Any] | None:
    reader = read_energy if read_energy is not None else _default_read_energy
    try:
        return reader()
    except Exception as exc:  # noqa: BLE001
        logger.debug("power_interval_sampler: energy read failed: %s", exc)
        return None


COARSE_COUNTER_MAX_AGE = timedelta(days=1)


def coarse_counter_channels(
    *,
    state_path: str | None = None,
    now: datetime | None = None,
) -> dict[str, str]:
    """Channels whose counter was too coarse in the last day: ``{channel: last seen}``."""
    with _state_lock:
        state = _load_state(state_path or _state_path())
    moment = now or datetime.now()
    moment = moment.replace(tzinfo=None) if moment.tzinfo else moment
    out: dict[str, str] = {}
    for channel, seen_at in (state.get("coarse_counters") or {}).items():
        seen = _parse_ts(seen_at)
        if seen is not None and moment - seen <= COARSE_COUNTER_MAX_AGE:
            out[str(channel)] = str(seen_at)
    return out


def mismatched_counter_channels(
    *,
    state_path: str | None = None,
    now: datetime | None = None,
) -> dict[str, dict[str, Any]]:
    """Counters that did not match the power mean in the last day.

    ``{channel: {seen, counter_kw, mean_kw}}`` of the latest such slot per channel.
    """
    with _state_lock:
        state = _load_state(state_path or _state_path())
    moment = now or datetime.now()
    moment = moment.replace(tzinfo=None) if moment.tzinfo else moment
    out: dict[str, dict[str, Any]] = {}
    for channel, entry in (state.get("mismatched_counters") or {}).items():
        if not isinstance(entry, dict):
            continue
        seen = _parse_ts(entry.get("seen"))
        if seen is not None and moment - seen <= COARSE_COUNTER_MAX_AGE:
            out[str(channel)] = dict(entry)
    return out


def _several_house_batteries() -> bool:
    """The plant SoC needs each battery's SoC only with more than one house battery."""
    import config
    from optimizer.sim_horizon_chart_soc import house_balance_batteries

    return len(house_balance_batteries(config.get_battery_params_list())) >= 2


def _read_live_sample(
    *,
    now: datetime,
    read_plant: Callable[[], dict[str, float] | None] | None = None,
    read_soc: Callable[[], float | None] | None = None,
    read_flex_chart: Callable[[], dict[str, float]] | None = None,
    read_soc_by_id: Callable[[], dict[str, float]] | None = None,
) -> dict[str, Any] | None:
    from integrations import ehal_live

    plant_fn = read_plant or ehal_live.read_live_power_kw
    soc_fn = read_soc or ehal_live.read_ess_soc
    live_power = plant_fn()
    if not live_power:
        return None
    flex_kw: dict[str, float] = {}
    if read_flex_chart is not None:
        flex_kw = dict(read_flex_chart())
    elif ehal_live.is_ha_backend():
        # Measured consumers from the push inbox (Ledger P9e); OpenEMS logs none.
        from integrations.ha_flex_power import read_ha_flex_chart_kw_live

        flex_kw = dict(read_ha_flex_chart_kw_live())
    elif not ehal_live.is_ehal_network_backend():
        flex_kw = dict(
            ehal_live.resolve_flexible_consumers_live_power(fallbacks={}).chart_kw
        )
    snapshot = build_consumption_snapshot(live_power, flex_kw)
    soc = None
    try:
        soc = soc_fn()
    except Exception as exc:  # noqa: BLE001 — best-effort SoC on sample tick
        logger.debug("power_interval_sampler: SoC read failed: %s", exc)
    soc_by_id: dict[str, float] | None = None
    if read_soc_by_id is not None or _several_house_batteries():
        # Per-battery SoC for the savings ledger's plant SoC (``savings_ledger.with_plant_soc``).
        try:
            soc_by_id = (read_soc_by_id or ehal_live.read_ess_soc_by_id)()
        except Exception as exc:  # noqa: BLE001 — best-effort SoC on sample tick
            logger.debug("power_interval_sampler: SoC per battery read failed: %s", exc)
    return _sample_from_snapshot(
        snapshot, now=now, soc_percent=soc, soc_percent_by_ess=soc_by_id
    )


def _build_closed_interval(
    interval_start: datetime,
    samples: list[dict[str, Any]],
) -> dict[str, Any]:
    means = {key: _mean_float(samples, key) for key in _PLANT_KEYS}
    flex_mean = _mean_flex(samples)
    dt_h = DEFAULT_DT_H
    closed: dict[str, Any] = {
        "interval_start": _iso(interval_start),
        "sample_count": len(samples),
        "sample_interval_sec": SAMPLE_INTERVAL_SEC,
        **means,
        "flex_kw": flex_mean,
        "pv_energy_kwh": round(means["pv_kw"] * dt_h, 4),
        "grid_energy_kwh": round(means["grid_kw"] * dt_h, 4),
        "battery_energy_kwh": round(means["battery_kw"] * dt_h, 4),
        "house_energy_kwh": round(means["house_kw"] * dt_h, 4),
        "baseload_energy_kwh": round(means["baseload_kw"] * dt_h, 4),
    }
    socs = [
        float(s["soc_percent"])
        for s in samples
        if s.get("soc_percent") is not None
    ]
    if socs:
        closed["soc_start_percent"] = round(socs[0], 2)
        closed["soc_end_percent"] = round(socs[-1], 2)
    soc_maps = [s["soc_percent_by_ess"] for s in samples if s.get("soc_percent_by_ess")]
    if soc_maps:
        closed["soc_start_percent_by_ess"] = {k: round(float(v), 2) for k, v in soc_maps[0].items()}
        closed["soc_end_percent_by_ess"] = {k: round(float(v), 2) for k, v in soc_maps[-1].items()}
    closed.update(_grid_import_from_samples(samples))
    exports = [max(-float(s.get("grid_kw") or 0.0), 0.0) for s in samples]
    # Export mean of the samples: an import-only grid counter stands for the net grid only
    # in a slot without export (overlay_counter_on_closed).
    closed["grid_export_kw"] = round(sum(exports) / len(exports), 3)
    return closed


def tick(
    *,
    now: datetime | None = None,
    force: bool = False,
    state_path: str | None = None,
    read_plant: Callable[[], dict[str, float] | None] | None = None,
    read_soc: Callable[[], float | None] | None = None,
    read_flex_chart: Callable[[], dict[str, float]] | None = None,
    read_energy: Callable[[], dict[str, dict[str, float]] | None] | None = None,
    read_soc_by_id: Callable[[], dict[str, float]] | None = None,
) -> bool:
    """Sample plant/flex/SoC when SAMPLE_INTERVAL_SEC elapsed (or force).

    The live reads run outside the state lock; the sample is added to the state as it is
    after the reads, so a slot the cycle closed meanwhile stays closed. A sample read before
    that close but stored after it lies before the open slot and goes with the next close.
    """
    path = state_path or _state_path()
    instant = _utc_instant(now)
    moment = now or datetime.now()
    moment = moment.replace(tzinfo=None) if moment.tzinfo else moment
    if not force:
        with _state_lock:
            last = _parse_ts(_load_state(path).get("last_tick_at"))
        if last is not None and (moment - last).total_seconds() < SAMPLE_INTERVAL_SEC:
            return False
    try:
        sample = _read_live_sample(
            now=moment,
            read_plant=read_plant,
            read_soc=read_soc,
            read_flex_chart=read_flex_chart,
            read_soc_by_id=read_soc_by_id,
        )
    except Exception as exc:  # noqa: BLE001 — never break the signal thread
        logger.warning("power_interval_sampler: tick failed: %s", exc)
        return False
    if sample is None:
        with _state_lock:
            state = _load_state(path)
            state["last_tick_at"] = _iso(moment)
            _save_state(path, state, now=False)
        return False
    sample["ts_utc"] = _iso(instant)
    readings = _read_energy_once(read_energy)
    with _state_lock:
        state = _load_state(path)
        open_slots = set(state.get("energy_anchors") or {})
        _append_sample(state, sample)
        _note_energy_open_anchor(state, moment=moment, readings=readings)
        _note_import_knot(state, moment=moment, readings=readings)
        state["last_tick_at"] = _iso(moment)
        state["sample_interval_sec"] = SAMPLE_INTERVAL_SEC
        _save_state(path, state, now=set(state.get("energy_anchors") or {}) != open_slots)
    _log_raw_sample(moment, sample, readings=readings)
    return True


def latest_sample(*, state_path: str | None = None) -> dict[str, Any] | None:
    """The newest sample of the open intervals (``None`` without any)."""
    with _state_lock:
        samples = _load_state(state_path or _state_path()).get("samples") or []
    return dict(samples[-1]) if samples else None


def recent_samples(
    max_age_sec: float, *, now: datetime | None = None, state_path: str | None = None
) -> list[dict[str, Any]]:
    """Samples of the last ``max_age_sec`` seconds, also those of the slot just closed.

    The close keeps ``STEADY_BASELOAD_WINDOW_SEC`` before the slot end.
    """
    instant = _utc_instant(now)
    with _state_lock:
        state = _load_state(state_path or _state_path())
    samples = [*(state.get("closed_samples") or []), *(state.get("samples") or [])]
    recent = []
    for sample in samples:
        at = _sample_instant(sample)
        if at is not None and 0 <= (instant - at).total_seconds() <= max_age_sec:
            recent.append(dict(sample))
    return recent


def note_decision_sample(
    snapshot: dict[str, Any] | None,
    *,
    soc_percent: float | None = None,
    soc_percent_by_ess: dict[str, float] | None = None,
    now: datetime | None = None,
    state_path: str | None = None,
) -> None:
    """Count the QH decision-time snapshot toward the open interval.

    ``soc_percent_by_ess``: SoC per house battery, logged with more than one (plant SoC of
    the savings ledger).
    """
    if not snapshot:
        return
    path = state_path or _state_path()
    instant = _utc_instant(now)
    moment = now or datetime.now()
    moment = moment.replace(tzinfo=None) if moment.tzinfo else moment
    by_ess = soc_percent_by_ess if soc_percent_by_ess and len(soc_percent_by_ess) > 1 else None
    sample = {
        **_sample_from_snapshot(
            snapshot, now=moment, soc_percent=soc_percent, soc_percent_by_ess=by_ess
        ),
        "ts_utc": _iso(instant),
    }
    with _state_lock:
        state = _load_state(path)
        _append_sample(state, sample)
        _save_state(path, state, now=False)


def finalize_closed_interval(
    interval_start: datetime,
    *,
    state_path: str | None = None,
    read_energy: Callable[[], dict[str, dict[str, float]] | None] | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Mean/energy for ``[interval_start, interval_start+QH)``; drop those samples.

    ``now``: time of the closing counter read (default: the clock).
    """
    closed_at_utc = _utc_instant(now)
    closed_at = now or datetime.now()
    closed_at = closed_at.replace(tzinfo=None) if closed_at.tzinfo else closed_at
    path = state_path or _state_path()
    start, start_utc = _closing_slot_start(interval_start, closed_at_utc)
    with _state_lock:
        state = _load_state(path)
        samples = list(state.get("samples") or [])
        matched = _samples_in_interval(samples, start, start_utc=start_utc)
        if not matched:
            return None
        closed = _close_interval(
            state,
            matched,
            start=start,
            start_utc=start_utc,
            read_energy=read_energy,
            closed_at=closed_at,
        )
        end = start + timedelta(minutes=QUARTER_HOUR_MINUTES)
        _prune_import_knots(state, end)
        _drop_up_to_closed_slot(state, samples, end=end, start_utc=start_utc)
        _save_state(path, state, now=True)
    logger.info(
        "power_interval_sampler: closed %s samples=%d pv=%.3f kW src=%s",
        closed["interval_start"],
        closed["sample_count"],
        closed["pv_kw"],
        (closed.get("ist_power_source") or {}).get("pv", "mean"),
    )
    return closed


def _close_interval(
    state: dict[str, Any],
    matched: list[dict[str, Any]],
    *,
    start: datetime,
    start_utc: datetime,
    read_energy: Callable[[], dict[str, dict[str, float]] | None] | None,
    closed_at: datetime,
) -> dict[str, Any]:
    """Closed slot from its samples, overlaid with the energy counters (updates ``state``)."""
    closed = _build_closed_interval(start, matched)
    closed["interval_start_utc"] = _iso(start_utc)
    # A mean with a long stretch without samples (restart, outage) does not judge a counter.
    gap = _max_sample_gap_sec(matched, start, start_utc=start_utc)
    if gap is not None:
        closed["max_sample_gap_sec"] = round(gap)
    end_readings = _read_energy_once(read_energy)
    _note_import_knot(state, moment=closed_at, readings=end_readings)
    closed = _overlay_energy_counters(
        closed,
        interval_start=start,
        state=state,
        end_readings=end_readings,
        closed_at=closed_at,
    )
    from_counter = _grid_import_from_counter(state, interval_start=start)
    # A grid counter that does not match the grid mean counts something else; its
    # import register is no better (warned in overlay_counter_on_closed).
    grid_mismatch = "grid" in (closed.get("mismatched_counters") or {})
    if from_counter is not None and not grid_mismatch:
        closed.update(from_counter)
    return closed


