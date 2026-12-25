"""
live_optimization_debug.py – Persistierter Debug-Snapshot der Live-Optimierung.

main.py schreibt den Produktiv-Snapshot; app.py liest ihn für Cockpit und
Manuelle Geräte. Opt-in UI-Simulation kann optional mit source=app.py überschreiben.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import zlib
from datetime import datetime
from typing import Any

from .file_metadata import (
    LIVE_OPTIMIZATION_DEBUG_SCHEMA,
    stamp_payload,
    strip_metadata,
)

logger = logging.getLogger(__name__)

from runtime_store.persist_paths import runtime_path

# Written every cycle, so compressed (SD card). ``DEBUG_LIVE_FILENAME``: plain text of versions
# before 2.9, still read until the first cycle writes the new file.
DEBUG_LIVE_FILENAME_GZ = "live_optimization_debug.json.gz"
DEBUG_LIVE_FILENAME = "live_optimization_debug.json"
DEBUG_HISTORICAL_FILENAME = "historical_optimization_debug.json"

_MAIN_RUN_KEYS = (
    "completed_at",
    "source",
    "success",
    "soc_percent",
    "mode",
    "target_power_kw",
    "target_soc_percent",
    "battery_plan_kw",
    "consumer_powers_kw",
    "flex_live_kw",
    "consumption_snapshot",
    "forecast_pv_kw",
    "forecast_consumption_kw",
    "current_hour",
)


def _debug_file(kind: str) -> str:
    """Call-time path so EARNIE_ENV_PATH alone resolves under env_root/runtime."""
    name = DEBUG_LIVE_FILENAME_GZ if kind == "live" else DEBUG_HISTORICAL_FILENAME
    return runtime_path(name)


def _candidate_paths(kind: str) -> list[str]:
    """Files to read, newest format first."""
    if kind == "live":
        return [_debug_file(kind), runtime_path(DEBUG_LIVE_FILENAME)]
    return [_debug_file(kind)]


def read_debug_json(path: str) -> Any:
    """JSON of a snapshot file, compressed (``.gz``) or plain."""
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def _ensure_parent_dir(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def _write_json(path: str, data: dict[str, Any]) -> None:
    _ensure_parent_dir(path)
    if path.removesuffix(".tmp").endswith(".gz"):
        with gzip.open(path, "wt", encoding="utf-8", compresslevel=6) as f:
            json.dump(data, f, ensure_ascii=False)
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _save_to_path(path: str, data: dict[str, Any]) -> None:
    _ensure_parent_dir(path)
    tmp = f"{path}.tmp"
    try:
        _write_json(tmp, data)
        os.replace(tmp, path)
    except OSError as e:
        if getattr(e, "errno", None) != 16:
            raise
        logger.warning(
            "live_optimization_debug: atomares Schreiben nach %s nicht möglich (%s), direkter Versuch",
            path,
            e,
        )
        _write_json(path, data)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _main_run_summary(main_state: dict[str, Any] | None) -> dict[str, Any]:
    if not main_state:
        return {}
    clean = strip_metadata(main_state)
    return {key: clean[key] for key in _MAIN_RUN_KEYS if key in clean}


def _savings_summary(savings_info: dict[str, Any]) -> dict[str, Any]:
    return {
        "baseline_cost_euro": savings_info.get("baseline_cost_euro"),
        "matched_baseline_cost_euro": savings_info.get("matched_baseline_cost_euro"),
        "optimized_cost_euro": savings_info.get("optimized_cost_euro"),
        "savings_euro": savings_info.get("savings_euro"),
        "savings_matched_euro": savings_info.get("savings_matched_euro"),
        "plan_soc_correction_euro": savings_info.get("plan_soc_correction_euro"),
        "hourly_soc_correction_euro": savings_info.get("hourly_soc_correction_euro"),
        "baseline_start_source": savings_info.get("baseline_start_source"),
        "baseline_start_soc_percent": savings_info.get("baseline_start_soc_percent"),
        "baseline_consumption_kwh": savings_info.get("baseline_consumption_kwh"),
        "matched_baseline_consumption_kwh": savings_info.get(
            "matched_baseline_consumption_kwh"
        ),
        "optimized_consumption_kwh": savings_info.get("optimized_consumption_kwh"),
        "baseload_kwh": savings_info.get("baseload_kwh"),
    }


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {key: _json_safe(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(item) for item in obj]
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    return obj


def load_debug_snapshot(*, kind: str = "live", path: str | None = None) -> dict[str, Any] | None:
    """Letzten Debug-Snapshot laden; None wenn Datei fehlt oder ungültig."""
    targets = [path] if path else _candidate_paths(kind)
    for target in targets:
        if not os.path.isfile(target):
            continue
        try:
            data = read_debug_json(target)
            if isinstance(data, dict):
                return data
        except (json.JSONDecodeError, UnicodeDecodeError, EOFError, zlib.error, OSError) as exc:
            logger.warning("live_optimization_debug: Lesen von %s fehlgeschlagen: %s", target, exc)
    return None


def build_debug_payload(
    savings_info: dict[str, Any],
    optimized_rows: list[dict],
    baseline_rows: list[dict],
    *,
    kind: str,
    initial_soc: float,
    main_state: dict[str, Any] | None = None,
    quarter_hour_slot: str | None = None,
    sync_reason: str | None = None,
    optimized_rows_raw: list[dict] | None = None,
    target_date: str | None = None,
    historical_meta: dict[str, Any] | None = None,
    matched_baseline_rows: list[dict] | None = None,
    baseline_same_flex_rows: list[dict] | None = None,
    source: str = "app.py",
    planning_matrix: list[dict] | None = None,
    planning_window: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Gemeinsamer Snapshot für Debug und Nachrechnen."""
    main_summary = _main_run_summary(main_state)
    same_flex = baseline_same_flex_rows
    if same_flex is None:
        same_flex = savings_info.get("baseline_same_flex_rows") or []
    payload: dict[str, Any] = {
        "completed_at": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "simulation_kind": kind,
        "initial_soc_percent": round(float(initial_soc), 2),
        "savings": _savings_summary(savings_info),
        "applied_targets": savings_info.get("applied_targets") or [],
        "energy_comparison": savings_info.get("energy_comparison") or [],
        "simulation_rows": optimized_rows,
        "baseline_rows": baseline_rows,
        "matched_baseline_rows": matched_baseline_rows or [],
        "baseline_same_flex_rows": same_flex or [],
    }
    if kind == "live":
        payload["quarter_hour_slot"] = quarter_hour_slot
        payload["sync_reason"] = sync_reason
        payload["simulation_rows_raw"] = optimized_rows_raw or optimized_rows
        payload["main_run"] = main_summary
        payload["main_run_completed_at"] = main_summary.get("completed_at")
        if planning_matrix is not None:
            payload["planning_matrix"] = planning_matrix
        if planning_window is not None:
            payload["planning_window"] = planning_window
    else:
        payload["target_date"] = target_date
        payload["historical_meta"] = historical_meta or {}
    return _json_safe(payload)


# ``no_plan`` of a live snapshot: the cycle sent Automatik without an optimal solve, so
# there is no plan to show (no chart rows, no forecast; no replacement solve).
NO_PLAN_AUTOMATIK = "automatik"
NO_PLAN_LABEL = "kein Plan (Automatik)"
# The cycle computed a plan, but its forecast simulation or display snapshot failed: no chart
# rows to show, and the previous cycle's plan must not stand in for it. The label does not
# say "sent": in silent mode or after failed writes nothing reached the plant.
NO_PLAN_FORECAST_FAILED = "forecast_failed"
NO_PLAN_FORECAST_FAILED_LABEL = "Plan berechnet, Anzeige fehlgeschlagen"


def build_no_plan_payload(
    *,
    reason: str,
    initial_soc: float,
    main_state: dict[str, Any] | None = None,
    quarter_hour_slot: str | None = None,
    planning_matrix: list[dict] | None = None,
    planning_window: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Live snapshot of a cycle without a plan: empty rows and the reason (``no_plan``).

    It replaces the previous cycle's snapshot, so the chart never shows an older plan as
    the current one. The planning matrix stays for the devices page.
    """
    main_summary = _main_run_summary(main_state)
    payload: dict[str, Any] = {
        "completed_at": datetime.now().isoformat(timespec="seconds"),
        "source": "main.py",
        "simulation_kind": "live",
        "no_plan": reason,
        "initial_soc_percent": round(float(initial_soc), 2),
        "savings": {},
        "applied_targets": [],
        "energy_comparison": [],
        "simulation_rows": [],
        "baseline_rows": [],
        "matched_baseline_rows": [],
        "baseline_same_flex_rows": [],
        "quarter_hour_slot": quarter_hour_slot,
        "sync_reason": "main_synced",
        "simulation_rows_raw": [],
        "main_run": main_summary,
        "main_run_completed_at": main_summary.get("completed_at"),
    }
    if planning_matrix is not None:
        payload["planning_matrix"] = planning_matrix
    if planning_window is not None:
        payload["planning_window"] = planning_window
    return _json_safe(payload)


def snapshot_no_plan(snapshot: dict[str, Any] | None) -> str | None:
    """Reason the snapshot's cycle has no chart plan (``NO_PLAN_*``), else None."""
    if not snapshot:
        return None
    reason = snapshot.get("no_plan")
    return str(reason) if reason else None


def save_debug_snapshot(
    payload: dict[str, Any],
    *,
    kind: str = "live",
    path: str | None = None,
) -> None:
    """Schreibt den letzten Debug-Snapshot (runtime-Verzeichnis mit Fallback)."""
    data = stamp_payload(payload, schema_version=LIVE_OPTIMIZATION_DEBUG_SCHEMA)
    _save_to_path(path or _debug_file(kind), data)
    if path is None and kind == "live":
        _remove_plain_snapshot()


def _remove_plain_snapshot() -> None:
    """Drop the plain file of an older version: it holds an old plan from now on."""
    plain = runtime_path(DEBUG_LIVE_FILENAME)
    if os.path.isfile(plain):
        os.remove(plain)
