"""High-rate plant/flex power sampling for QH slot-mean Produktiv-Log Ist."""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from data.live_consumption import build_consumption_snapshot
from optimizer.schedule import QUARTER_HOUR_MINUTES, quarter_hour_slot_start
from optimizer.slot_duration import DEFAULT_DT_H
from runtime_store.file_metadata import stamp_payload, strip_metadata
from runtime_store.persist_paths import power_interval_sampler_state_file

logger = logging.getLogger(__name__)

SAMPLE_INTERVAL_SEC = 30
MIN_SAMPLE_COUNT_FOR_MEAN = 3
# Shorter import windows (a restart late in the slot) say too little about the quarter hour.
MIN_IMPORT_WINDOW_SEC = 5 * 60
GRID_IMPORT_SOURCE_COUNTER = "counter"
GRID_IMPORT_SOURCE_MEAN = "mean"
# Key in the grid readings: when the import counter's latest value arrived (inbox ``last_ts``).
IMPORT_PUSHED_AT_KEY = "total_pushed_at"
# Since when the import counter holds its value (inbox ``changed_ts``) and how often it changes
# (``change_ema_s``). Carriers repeat unchanged values, so the push time alone does not say that
# the counter stood still until the read (an HA integration that reports every few minutes).
IMPORT_CHANGED_AT_KEY = "total_changed_at"
IMPORT_CHANGE_INTERVAL_KEY = "total_change_interval_s"
# Widest gap between two counter knots that a slot boundary is interpolated across. The signal
# thread samples every 30 s, also while a cycle runs; a counter that reports only every few
# minutes (HA integrations) still leaves gaps that long. Longer gaps are restarts or outages.
MAX_BOUNDARY_GAP_SEC = 5 * 60
# Import counter knots older than this are dropped on every tick with a counter read.
IMPORT_KNOT_MAX_AGE = timedelta(hours=1)
SAMPLE_LOG_DIRNAME = "power_samples"
FIELD_GRID_POWER = "sens_grid_power_active"
_SAMPLER_SCHEMA = 1

_PLANT_KEYS = ("pv_kw", "grid_kw", "battery_kw", "house_kw", "baseload_kw", "flex_sum_kw")

# The signal thread ticks while the cycle thread closes slots and adds its decision sample
# (docs/dev/signal-thread.md). Every load-change-save of the state file holds this lock, so no
# caller saves over another's change; live reads stay outside it, so a slow read never holds
# up the cycle.
_state_lock = threading.RLock()


def _state_path() -> str:
    return power_interval_sampler_state_file()


def _save_state(path: str, data: dict[str, Any]) -> None:
    payload = stamp_payload(strip_metadata(data), schema_version=_SAMPLER_SCHEMA)
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    # Temp file + replace: a stop during the write must not leave a cut-off state file.
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
    os.replace(tmp, path)


def _load_state(path: str) -> dict[str, Any]:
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
    if ehal_live.is_ehal_network_backend():
        # OpenEMS (and other network backends): no energy side channel yet.
        return None
    if str(config.get("EHAL_BACKEND") or "loxone").strip().lower() not in (
        "",
        "loxone",
        "none",
    ):
        return None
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


def _note_energy_open_anchor(
    state: dict[str, Any],
    *,
    moment: datetime,
    readings: dict[str, Any] | None,
) -> None:
    slot = quarter_hour_slot_start(moment)
    slot = slot.replace(tzinfo=None) if slot.tzinfo else slot
    key = _iso(slot)
    anchors = dict(state.get("energy_anchors") or {})
    if key in anchors:
        return
    if not readings:
        return
    anchors[key] = {"open": readings, "open_ts": _iso(moment)}
    state["energy_anchors"] = anchors


def _overlay_energy_counters(
    closed: dict[str, Any],
    *,
    interval_start: datetime,
    state: dict[str, Any],
    end_readings: dict[str, Any] | None,
    closed_at: datetime,
) -> dict[str, Any]:
    from integrations.loxone_meter_energy import (
        flex_energy_meter_config,
        load_live_profile_consumers,
        overlay_counter_on_closed,
    )

    key = _iso(interval_start)
    anchors = dict(state.get("energy_anchors") or {})
    open_payload = anchors.pop(key, None)
    state["energy_anchors"] = anchors
    open_readings = None
    if isinstance(open_payload, dict):
        raw_open = open_payload.get("open")
        if isinstance(raw_open, dict):
            open_readings = raw_open
    flex_sources = {
        str(key): "mean" for key in (closed.get("flex_kw") or {})
    }
    if not open_readings:
        out = dict(closed)
        out["ist_power_source"] = {
            "pv": "mean",
            "grid": "mean",
            "battery": "mean",
            "house": "mean",
            "baseload": "mean",
            "flex": flex_sources,
        }
        return out
    flex_cfg = flex_energy_meter_config(load_live_profile_consumers())
    out = overlay_counter_on_closed(
        closed,
        open_readings=open_readings,
        end_readings=end_readings,
        dt_h=DEFAULT_DT_H,
        flex_meter_config=flex_cfg,
    )
    _record_coarse_counters(state, out, closed_at=closed_at)
    return out


def _record_coarse_counters(
    state: dict[str, Any],
    closed: dict[str, Any],
    *,
    closed_at: datetime,
) -> None:
    """Keep too-coarse and mismatched counters for the EHAL-Com warnings.

    ``coarse_counters`` holds ``{channel: last seen}``; ``mismatched_counters`` also the
    counter and mean power of that slot. A channel whose counter is used again (source
    ``counter``) is dropped from ``coarse_counters`` at once, from ``mismatched_counters``
    only when the slot's mean judged the counter: a slot with too few samples (restart)
    keeps the counter unjudged, which says nothing about whether it matches.
    """
    from integrations.loxone_meter_energy import mean_judges_counter

    judged = mean_judges_counter(closed)
    seen = dict(state.get("coarse_counters") or {})
    mismatched = dict(state.get("mismatched_counters") or {})
    sources = closed.get("ist_power_source") or {}
    counted = [ch for ch in ("pv", "grid") if sources.get(ch) == "counter"]
    counted += [
        f"flex:{cid}" for cid, source in (sources.get("flex") or {}).items() if source == "counter"
    ]
    for channel in counted:
        seen.pop(channel, None)
        if judged:
            mismatched.pop(channel, None)
    for channel in closed.get("coarse_counters") or []:
        seen[str(channel)] = _iso(closed_at)
    for channel, values in (closed.get("mismatched_counters") or {}).items():
        mismatched[str(channel)] = {"seen": _iso(closed_at), **dict(values)}
    state["coarse_counters"] = seen
    state["mismatched_counters"] = mismatched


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


def _parse_ts(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo else value
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed


def _iso(moment: datetime) -> str:
    return moment.replace(microsecond=0).isoformat(timespec="seconds")


def _utc_instant(now: datetime | None) -> datetime:
    """The instant of a sample or close: the clock's UTC time without ``now``.

    ``datetime.now()`` cannot tell the two passes of the repeated autumn hour apart, so the
    instant comes from the UTC clock; a given naive ``now`` is a host clock time.
    """
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        from runtime_store.capacity_peak_store import host_aware

        now = host_aware(now)
    return now.astimezone(timezone.utc)


def _interval_start_instant(start: datetime, closed_at_utc: datetime) -> datetime:
    """Instant of a naive host-clock interval start closed at ``closed_at_utc``.

    In the repeated autumn hour the wall clock has two instants; the interval is the latest
    one that does not lie after the close.
    """
    from runtime_store.capacity_peak_store import host_aware

    candidates = sorted(
        {host_aware(start.replace(fold=fold)).astimezone(timezone.utc) for fold in (0, 1)}
    )
    before = [moment for moment in candidates if moment <= closed_at_utc]
    return before[-1] if before else candidates[0]


def _sample_instant(sample: dict[str, Any]) -> datetime | None:
    raw = sample.get("ts_utc")
    if not raw:
        return None
    return datetime.fromisoformat(str(raw)).astimezone(timezone.utc)


def _sample_from_snapshot(
    snapshot: dict[str, Any],
    *,
    now: datetime,
    soc_percent: float | None,
    soc_percent_by_ess: dict[str, float] | None = None,
) -> dict[str, Any]:
    flex = snapshot.get("flex_kw") or {}
    sample: dict[str, Any] = {
        "ts": _iso(now),
        "pv_kw": float(snapshot.get("pv_kw") or 0.0),
        "grid_kw": float(snapshot.get("grid_kw") or 0.0),
        "battery_kw": float(snapshot.get("battery_kw") or 0.0),
        "house_kw": float(snapshot.get("house_kw") or 0.0),
        "baseload_kw": float(snapshot.get("baseload_kw") or 0.0),
        "flex_sum_kw": float(snapshot.get("flex_sum_kw") or 0.0),
        "flex_kw": {str(k): float(v) for k, v in flex.items()},
    }
    if soc_percent is not None:
        sample["soc_percent"] = float(soc_percent)
    if soc_percent_by_ess:
        sample["soc_percent_by_ess"] = {str(k): float(v) for k, v in soc_percent_by_ess.items()}
    return sample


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


def _append_sample(state: dict[str, Any], sample: dict[str, Any]) -> None:
    """Add ``sample`` in time order.

    A tick stores its sample after its live reads, so the cycle's decision sample can come
    in between with a later time; start and end values of a slot (SoC, import window) and
    ``latest_sample`` need the samples in time order.
    """
    samples = list(state.get("samples") or [])
    at = _sample_instant(sample)
    index = len(samples)
    if at is not None:
        while index > 0:
            before = _sample_instant(samples[index - 1])
            if before is None or before <= at:
                break
            index -= 1
    samples.insert(index, sample)
    state["samples"] = samples


def _samples_in_interval(
    samples: list[dict[str, Any]],
    interval_start: datetime,
    *,
    start_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Samples of ``[interval_start, +QH)``: by instant where sample and interval have one,
    else by wall clock (older samples; both passes of the repeated hour match there)."""
    start = interval_start.replace(tzinfo=None) if interval_start.tzinfo else interval_start
    end = start + timedelta(minutes=QUARTER_HOUR_MINUTES)
    end_utc = None if start_utc is None else start_utc + timedelta(minutes=QUARTER_HOUR_MINUTES)
    matched: list[dict[str, Any]] = []
    for sample in samples:
        instant = _sample_instant(sample)
        if instant is not None and start_utc is not None:
            if start_utc <= instant < end_utc:
                matched.append(sample)
            continue
        ts = _parse_ts(sample.get("ts"))
        if ts is None:
            continue
        if start <= ts < end:
            matched.append(sample)
    return matched


def _mean_float(samples: list[dict[str, Any]], key: str) -> float:
    values = [float(s.get(key) or 0.0) for s in samples]
    return round(sum(values) / len(values), 3)


def _mean_flex(samples: list[dict[str, Any]]) -> dict[str, float]:
    keys: set[str] = set()
    for sample in samples:
        keys.update((sample.get("flex_kw") or {}).keys())
    means: dict[str, float] = {}
    for key in sorted(keys):
        values = [float((s.get("flex_kw") or {}).get(key) or 0.0) for s in samples]
        means[str(key)] = round(sum(values) / len(values), 3)
    return means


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


def _grid_import_from_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Import only, as the capacity charge bills it: export inside the slot does not offset it."""
    imports = [max(float(s.get("grid_kw") or 0.0), 0.0) for s in samples]
    return {
        "grid_import_kw": round(sum(imports) / len(imports), 3),
        "grid_import_source": GRID_IMPORT_SOURCE_MEAN,
        "grid_import_start": samples[0].get("ts"),
        "grid_import_end": samples[-1].get("ts"),
    }


def _parse_push_ts(value: Any) -> datetime | None:
    """The inbox ``last_ts`` (aware UTC) on the sampler's clock (naive system-local)."""
    if value is None:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed


def _import_knots(state: dict[str, Any]) -> list[tuple[datetime, float]]:
    knots = [(_parse_ts(t), float(v)) for t, v in (state.get("import_knots") or [])]
    return sorted((t, v) for t, v in knots if t is not None)


def _note_import_knot(
    state: dict[str, Any],
    *,
    moment: datetime,
    readings: dict[str, Any] | None,
) -> None:
    """Remember where the import counter stood, for the interpolation on the slot boundaries.

    A read at ``moment`` says the counter had its value since it changed and still had it one
    change interval before ``moment``: a source that reports every few minutes may already hold
    a newer value it has not sent. Until two changes were seen the read places only the change.
    Without a change time (older inbox or feed) the value counts from its push time up to
    ``moment``. A newer value that holds since before earlier reads (Shadow reads Prod's feed
    late) replaces what those reads said.
    """
    from integrations.loxone_meter_energy import CHANNEL_GRID

    grid = (readings or {}).get(CHANNEL_GRID) or {}
    if grid.get("total") is None:
        return
    total = float(grid["total"])
    oldest = moment - IMPORT_KNOT_MAX_AGE
    knots = [(t, v) for t, v in _import_knots(state) if t >= oldest]
    changed = _parse_push_ts(grid.get(IMPORT_CHANGED_AT_KEY))
    read_at: datetime | None = moment
    if changed is not None:
        since: datetime | None = changed
        interval = grid.get(IMPORT_CHANGE_INTERVAL_KEY)
        read_at = (
            None if interval is None else max(changed, moment - timedelta(seconds=float(interval)))
        )
    else:
        since = _parse_push_ts(grid.get(IMPORT_PUSHED_AT_KEY))
    if since is not None and since <= moment:
        knots = [(t, v) for t, v in knots if not (t >= since and v < total)]
        knots.append((since, total))
    if read_at is not None:
        knots.append((read_at, total))
    knots.sort(key=lambda knot: knot[0])
    state["import_knots"] = [[_iso(t), v] for t, v in knots]


def _counter_at(
    knots: list[tuple[datetime, float]], moment: datetime
) -> tuple[float, float, float] | None:
    """Counter at ``moment``, linear between the knots around it.

    Returns ``(value, gap seconds of the bracket, raw value of the nearer knot)``; ``None``
    when no knot lies on one side of ``moment``.
    """
    before = [(t, v) for t, v in knots if t <= moment]
    after = [(t, v) for t, v in knots if t >= moment]
    if not before or not after:
        return None
    (t0, v0), (t1, v1) = before[-1], after[0]
    gap = (t1 - t0).total_seconds()
    if gap <= 0:
        return v0, 0.0, v0
    share = (moment - t0).total_seconds() / gap
    return v0 + (v1 - v0) * share, gap, v0 if share <= 0.5 else v1


def _grid_import_from_counter(
    state: dict[str, Any],
    *,
    interval_start: datetime,
) -> dict[str, Any] | None:
    """Import counter interpolated on the quarter-hour boundaries by the times of its values.

    Field test 2026-11-23: dividing by the time between the first read in the slot and the
    close read missed the start of the slot whenever the cycle paused the sampler. Where no
    counter value lies before the start (restart in the slot) or after the end, the window
    starts or ends at the nearest value and must still span ``MIN_IMPORT_WINDOW_SEC``.
    ``None`` without such a window, on a counter reset or an implausible delta.
    """
    from integrations.loxone_meter_energy import (
        counter_delta_implausible,
        counter_readings_too_coarse,
    )

    slot_end = interval_start + timedelta(minutes=QUARTER_HOUR_MINUTES)
    knots = _import_knots(state)
    inside_slot = [(t, v) for t, v in knots if interval_start <= t <= slot_end]
    if not inside_slot:
        return None
    # A boundary is interpolated only between knots at most MAX_BOUNDARY_GAP_SEC apart;
    # across a longer gap (restart, outage) the window starts / ends at the nearest knot
    # inside the slot instead (review 2026-11-30: 3.8 kW instead of 1.0 kW after an outage).
    start_at, at_start = interval_start, _counter_at(knots, interval_start)
    # The gap reported is the bracket around the boundary, also when it was too wide to use.
    start_gap = at_start[1] if at_start is not None else 0.0
    if at_start is None or at_start[1] > MAX_BOUNDARY_GAP_SEC:
        start_at, value = inside_slot[0]
        at_start = (value, 0.0, value)
    end_at, at_end = slot_end, _counter_at(knots, slot_end)
    end_gap = at_end[1] if at_end is not None else 0.0
    if at_end is None or at_end[1] > MAX_BOUNDARY_GAP_SEC:
        end_at, value = inside_slot[-1]
        at_end = (value, 0.0, value)
    seconds = (end_at - start_at).total_seconds()
    if seconds < MIN_IMPORT_WINDOW_SEC:
        logger.warning(
            "power_interval_sampler: counter window %.0f s from %s — import stays on mean.",
            max(seconds, 0.0),
            _iso(start_at),
        )
        return None
    inside = [v for t, v in knots if start_at <= t <= end_at]
    values = [at_start[0], *inside, at_end[0]]
    if any(later < earlier - 1e-6 for earlier, later in zip(values, values[1:])):
        logger.warning(
            "power_interval_sampler: import counter went back in %s — import stays on mean.",
            _iso(interval_start),
        )
        return None
    if counter_readings_too_coarse(at_start[2], at_end[2]):
        # Warned once in overlay_counter_on_closed (``coarse_counters``).
        return None
    delta = max(at_end[0] - at_start[0], 0.0)
    if counter_delta_implausible(delta, dt_h=seconds / 3600.0):
        # Warned in overlay_counter_on_closed (``implausible_counters``).
        return None
    return {
        "grid_import_kw": round(delta / (seconds / 3600.0), 3),
        "grid_import_source": GRID_IMPORT_SOURCE_COUNTER,
        "grid_import_start": _iso(start_at),
        "grid_import_end": _iso(end_at),
        "grid_import_gap_sec": round(max(start_gap, end_gap)),
    }


def _prune_import_knots(state: dict[str, Any], slot_end: datetime) -> None:
    """Keep the last knot at or before ``slot_end``: it brackets the next slot's start."""
    knots = _import_knots(state)
    before = [t for t, _ in knots if t <= slot_end]
    keep_from = before[-1] if before else None
    state["import_knots"] = [
        [_iso(t), v] for t, v in knots if keep_from is None or t >= keep_from
    ]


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
            _save_state(path, state)
        return False
    sample["ts_utc"] = _iso(instant)
    readings = _read_energy_once(read_energy)
    with _state_lock:
        state = _load_state(path)
        _append_sample(state, sample)
        _note_energy_open_anchor(state, moment=moment, readings=readings)
        _note_import_knot(state, moment=moment, readings=readings)
        state["last_tick_at"] = _iso(moment)
        state["sample_interval_sec"] = SAMPLE_INTERVAL_SEC
        _save_state(path, state)
    _log_raw_sample(moment, sample, readings=readings)
    return True


def latest_sample(*, state_path: str | None = None) -> dict[str, Any] | None:
    """The newest sample of the open intervals (``None`` without any)."""
    with _state_lock:
        samples = _load_state(state_path or _state_path()).get("samples") or []
    return dict(samples[-1]) if samples else None


def sample_log_days() -> int:
    """``EARNIE_POWER_SAMPLE_LOG_DAYS``: days of raw samples to keep; 0 or unset = off."""
    from runtime_store.env_vars import read_env

    raw = read_env("POWER_SAMPLE_LOG_DAYS")
    if not raw:
        return 0
    days = int(raw)
    if days < 0:
        raise ValueError(f"EARNIE_POWER_SAMPLE_LOG_DAYS muss >= 0 sein, ist {raw!r}")
    return days


def sample_log_dir() -> str:
    from runtime_store.persist_paths import runtime_path

    return runtime_path(SAMPLE_LOG_DIRNAME)


def _log_raw_sample(
    moment: datetime,
    sample: dict[str, Any],
    *,
    readings: dict[str, Any] | None,
    log_dir: str | None = None,
) -> None:
    """Opt-in raw log for the field test against the meter (max-power tariff P5c).

    One JSON line per sample with the grid power, the grid counters read at the same moment,
    when each of these values arrived as a push (``*_pushed_at``) and the clock offset estimate.
    In Shadow mode the values come through Prod's feed, up to one feed flush late; the push
    times are Prod's, so the analysis can take that delay out. One file per day; files older
    than the configured days go. A failure is logged and never stops the sampler.
    """
    try:
        days = sample_log_days()
        if days == 0:
            return
        from ehal.qualified_ids import qualified_plant_id
        from integrations.loxone_meter_energy import (
            CHANNEL_GRID,
            FIELD_GRID_EXPORT,
            FIELD_GRID_IMPORT,
        )
        from runtime_store import clock_skew
        from runtime_store.ehal_push_inbox import push_last_ts

        grid = (readings or {}).get(CHANNEL_GRID) or {}
        skew = clock_skew.current_estimate()
        line = {
            "ts": _iso(moment),
            "grid_kw": sample["grid_kw"],
            "grid_power_pushed_at": push_last_ts(qualified_plant_id(FIELD_GRID_POWER)),
            "grid_import_total_kwh": grid.get("total"),
            "grid_import_pushed_at": push_last_ts(qualified_plant_id(FIELD_GRID_IMPORT)),
            "grid_export_total_kwh": grid.get("total_neg"),
            "grid_export_pushed_at": push_last_ts(qualified_plant_id(FIELD_GRID_EXPORT)),
            "clock_skew_sec": None if skew is None else skew.offset_sec,
        }
        folder = log_dir or sample_log_dir()
        os.makedirs(folder, exist_ok=True)
        target = os.path.join(folder, f"{moment:%Y-%m-%d}.jsonl")
        is_new_day = not os.path.exists(target)
        with open(target, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(line) + "\n")
        if is_new_day:
            _prune_sample_log(folder, keep_from=(moment - timedelta(days=days - 1)).date())
    except Exception as exc:  # noqa: BLE001 — a diagnostics log never stops sampling
        logger.warning("power_interval_sampler: raw sample log failed: %s", exc)


def _prune_sample_log(folder: str, *, keep_from) -> None:
    for name in os.listdir(folder):
        stem, ext = os.path.splitext(name)
        if ext != ".jsonl":
            continue
        try:
            day = datetime.strptime(stem, "%Y-%m-%d").date()
        except ValueError:
            continue
        if day < keep_from:
            os.remove(os.path.join(folder, name))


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
        _save_state(path, state)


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
    start = quarter_hour_slot_start(interval_start)
    if start.tzinfo is not None:
        start_utc = start.astimezone(timezone.utc)
        start = start.replace(tzinfo=None)
    else:
        start_utc = _interval_start_instant(start, closed_at_utc)
    with _state_lock:
        state = _load_state(path)
        samples = list(state.get("samples") or [])
        matched = _samples_in_interval(samples, start, start_utc=start_utc)
        if not matched:
            return None
        closed = _build_closed_interval(start, matched)
        closed["interval_start_utc"] = _iso(start_utc)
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
        end = start + timedelta(minutes=QUARTER_HOUR_MINUTES)
        _prune_import_knots(state, end)
        # Also drop what lies before the closed slot: samples and anchors of slots no cycle
        # closed (restart, skipped cycle) are never asked for again.
        end_utc = start_utc + timedelta(minutes=QUARTER_HOUR_MINUTES)
        kept: list[dict[str, Any]] = []
        for sample in samples:
            instant = _sample_instant(sample)
            if instant is not None:
                if instant >= end_utc:
                    kept.append(sample)
                continue
            ts = _parse_ts(sample.get("ts"))
            if ts is None or ts >= end:
                kept.append(sample)
        state["samples"] = kept
        state["energy_anchors"] = {
            key: anchor
            for key, anchor in (state.get("energy_anchors") or {}).items()
            if (_parse_ts(key) or end) >= end
        }
        _save_state(path, state)
    logger.info(
        "power_interval_sampler: closed %s samples=%d pv=%.3f kW src=%s",
        closed["interval_start"],
        closed["sample_count"],
        closed["pv_kw"],
        (closed.get("ist_power_source") or {}).get("pv", "mean"),
    )
    return closed
