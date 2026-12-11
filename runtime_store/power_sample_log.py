"""Opt-in raw sample log of the power interval sampler (field test against the meter, P5c).

Split from ``runtime_store.power_interval_sampler`` (pure move).
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta
from typing import Any

from runtime_store.power_sampler_samples import _iso

# Same logger name as before the split: log records keep their source.
logger = logging.getLogger("runtime_store.power_interval_sampler")

SAMPLE_LOG_DIRNAME = "power_samples"
FIELD_GRID_POWER = "sens_grid_power_active"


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
