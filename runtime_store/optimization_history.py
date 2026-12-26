"""Persistierte Produktiv-Optimierungen (main.py) für die App: ``runtime/optimization_history.jsonl``."""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

import config
from data.planning_window import align_to_planning_timezone
from .history_line_index import HistoryLineIndex, LineRef, file_identity, iter_lines_from_end
from .file_metadata import OPTIMIZATION_HISTORY_SCHEMA, stamp_payload, strip_metadata
from .jsonl_append import append_jsonl_line
from .log_slot_time import log_entry_instant, parse_utc_instant
from .month_file_rotation import (
    DEFAULT_BACKUP_COUNT,
    compute_next_month_rollover,
    list_rotated_siblings,
    maybe_rollover,
)
from .persist_paths import runtime_dir as persist_runtime_dir

logger = logging.getLogger(__name__)

from runtime_store.env_vars import read_runtime_path

HISTORY_FILENAME = "optimization_history.jsonl"
# Patch points: RUNTIME_DIR, HISTORY_FILE.
RUNTIME_DIR = persist_runtime_dir()
HISTORY_FILE = os.path.join(RUNTIME_DIR, HISTORY_FILENAME)

ROW_CACHE_MAX = 400
_ROW_CACHE: OrderedDict[tuple[str, tuple[int, int], int], dict[str, Any]] = OrderedDict()
_REPORTED_BROKEN: set[tuple[tuple[int, int], int]] = set()
RECENT_ROWS = 16
_LINE_HEAD_RE = re.compile(
    rb'^\{"schema_version": \d+, "written_at": "[^"]*", "written_at_utc": "([^"]+)"'
)
_ROLLOVER_AT: float | None = None

MODE_LABELS = {
    0: "Automatik",
    1: "Zwangs-Laden",
    2: "Halten",
    3: "Zwangs-Entladen",
}

_HISTORY_COLUMNS = [
    "completed_at",
    "run_trigger_label",
    "soc_percent",
    "mode_label",
    "target_power_kw",
    "target_soc_percent",
    "market_price_cent",
    "forecast_pv_kw",
    "forecast_consumption_kw",
    "battery_plan_kw",
    "flex_summary",
    "source",
]


def _ensure_parent_dir(path: str) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)


def resolved_runtime_dir() -> str:
    """Active runtime directory (module attribute ``RUNTIME_DIR``)."""
    return RUNTIME_DIR


def history_file_path() -> str:
    """Active history JSONL path (module attribute ``HISTORY_FILE``)."""
    return HISTORY_FILE


def history_archive_paths() -> list[str]:
    """Rotated history archives next to the active file (oldest first)."""
    return list_rotated_siblings(history_file_path())


class HistoryReadError(OSError):
    """``optimization_history.jsonl`` (or an archive) exists but cannot be read."""


def _clear_jsonl_history_cache() -> None:
    global _LINE_INDEX, _ROW_CACHE_GENERATION
    with _HISTORY_LOCK:
        _LINE_INDEX = HistoryLineIndex(_line_time, _LINE_INDEX.generation + 1)
        _ROW_CACHE_GENERATION = _LINE_INDEX.generation
        _ROW_CACHE.clear()
        _REPORTED_BROKEN.clear()


def _ensure_rollover_at() -> float:
    global _ROLLOVER_AT
    if _ROLLOVER_AT is None:
        _ROLLOVER_AT = compute_next_month_rollover(time.time())
    return _ROLLOVER_AT


def append_production_run(payload: dict[str, Any]) -> None:
    """Hängt einen main.py-Durchlauf an die JSONL-Historie an (monatliche Rotation)."""
    global _ROLLOVER_AT
    path = history_file_path()
    _ensure_parent_dir(path)
    next_at, _did_rotate = maybe_rollover(
        path,
        backup_count=DEFAULT_BACKUP_COUNT,
        rollover_at=_ensure_rollover_at(),
    )
    _ROLLOVER_AT = next_at
    entry = stamp_payload(dict(payload), schema_version=OPTIMIZATION_HISTORY_SCHEMA)
    line = json.dumps(entry, ensure_ascii=False)
    append_jsonl_line(path, line)


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _entry_completed_at(clean: dict[str, Any]) -> datetime | None:
    completed = _parse_timestamp(clean.get("completed_at"))
    if completed is not None:
        return completed
    return _parse_timestamp(clean.get("written_at"))


def _flex_summary(consumer_powers: dict | None) -> str:
    if not consumer_powers:
        return ""
    parts = []
    for consumer in config.get_flexible_consumers():
        cid = consumer["id"]
        kw = float((consumer_powers or {}).get(cid, 0.0) or 0.0)
        if kw > 0:
            parts.append(f"{consumer['name']} {kw:.2f} kW")
    return " · ".join(parts)


def _format_run_trigger_label(run_trigger: str | None) -> str:
    if not run_trigger or run_trigger == "quarter_hour":
        return "Viertelstunde"
    if run_trigger == "request_optimize":
        return "Request Optimize"
    if run_trigger == "reserve_release":
        return "Reserve-Freigabe"
    if run_trigger.startswith("event:"):
        return run_trigger.split(":", 1)[1]
    if run_trigger.startswith("ev_plugged_in:"):
        return f"Anstecken ({run_trigger.split(':', 1)[1]})"
    if run_trigger.startswith("ev_unplugged:"):
        return f"Abstecken ({run_trigger.split(':', 1)[1]})"
    return str(run_trigger)


def _row_from_json_entry(entry: dict[str, Any]) -> dict[str, Any] | None:
    completed = _entry_completed_at(entry)
    if completed is None:
        return None
    instant = log_entry_instant(entry)
    clean = strip_metadata(entry)
    mode = int(clean.get("mode", 0))
    raw = dict(clean)
    if instant is not None:
        local = instant.astimezone(_planning_zone())
        completed = local.replace(tzinfo=None)
        raw["completed_at"] = local.isoformat(timespec="seconds")
    else:
        raw["completed_at"] = completed.isoformat(timespec="seconds")
    return {
        "completed_at": completed,
        "_instant": instant,
        "run_trigger_label": _format_run_trigger_label(clean.get("run_trigger")),
        "soc_percent": float(clean.get("soc_percent", 0.0) or 0.0),
        "mode_label": MODE_LABELS.get(mode, str(mode)),
        "target_power_kw": float(clean.get("target_power_kw", 0.0) or 0.0),
        "target_soc_percent": float(clean.get("target_soc_percent", 0.0) or 0.0),
        "market_price_cent": float(clean.get("market_price_cent", 0.0) or 0.0),
        "forecast_pv_kw": float(clean.get("forecast_pv_kw", 0.0) or 0.0),
        "forecast_consumption_kw": float(clean.get("forecast_consumption_kw", 0.0) or 0.0),
        "battery_plan_kw": float(clean.get("battery_plan_kw", 0.0) or 0.0),
        "flex_summary": _flex_summary(clean.get("consumer_powers_kw")),
        "source": str(clean.get("source", "main.py")),
        "_raw": raw,
    }


def _history_paths_to_load() -> list[str]:
    path = history_file_path()
    paths = list(list_rotated_siblings(path))
    if os.path.isfile(path):
        paths.append(path)
    return paths


def _parse_line(line: bytes, path: str, line_no: int) -> dict[str, Any] | None:
    text = line.strip()
    if not text:
        return None
    try:
        entry = json.loads(text.lstrip(b"\0"))
    except ValueError as exc:
        if line_no:
            logger.warning(
                "optimization_history: Zeile %s in %s ungültig: %s", line_no, path, exc
            )
        return None
    return entry if isinstance(entry, dict) else None


def _line_time(line: bytes, path: str, line_no: int) -> tuple[float, bool] | None:
    head = _LINE_HEAD_RE.match(line)
    if head is not None and line.endswith((b"}\n", b"}\r\n")):
        instant = parse_utc_instant(head.group(1).decode("utf-8"))
        if instant is not None:
            return instant.timestamp(), True
    entry = _parse_line(line, path, line_no)
    completed = None if entry is None else _entry_completed_at(entry)
    if entry is None or completed is None:
        return None
    instant = log_entry_instant(entry)
    times = {"completed_at": completed, "_instant": instant}
    return _row_sort_instant(times).timestamp(), instant is not None


_HISTORY_LOCK = threading.RLock()
_LINE_INDEX = HistoryLineIndex(_line_time)
_ROW_CACHE_GENERATION = 0


def _read_error(path: str, exc: OSError) -> HistoryReadError:
    return HistoryReadError(f"Produktiv-Log {path} konnte nicht gelesen werden: {exc}")


def _refreshed_index() -> HistoryLineIndex:
    global _ROW_CACHE_GENERATION
    try:
        _LINE_INDEX.refresh(_history_paths_to_load())
    except OSError as exc:
        raise _read_error(exc.filename or history_file_path(), exc) from exc
    finally:
        if _LINE_INDEX.generation != _ROW_CACHE_GENERATION:
            _ROW_CACHE.clear()
            _ROW_CACHE_GENERATION = _LINE_INDEX.generation
    return _LINE_INDEX


def history_generation() -> int:
    """Rises when already logged entries may have changed (rotation, rewritten file)."""
    with _HISTORY_LOCK:
        return _refreshed_index().generation


class _HistoryFileMoved(Exception):
    """A history file was replaced or removed while being read."""


def _row_at(handle, ref: LineRef) -> dict[str, Any] | None:
    handle.seek(ref.offset)
    entry = _parse_line(handle.readline(), ref.path, 0)
    row = None if entry is None else _row_from_json_entry(entry)
    if row is None and (ref.file_id, ref.offset) not in _REPORTED_BROKEN:
        _REPORTED_BROKEN.add((ref.file_id, ref.offset))
        logger.warning(
            "optimization_history: Eintrag an Position %s in %s nicht lesbar.",
            ref.offset,
            ref.path,
        )
    return row


def _read_file_rows(path: str, refs: list[LineRef]) -> dict[LineRef, dict[str, Any]]:
    try:
        with open(path, "rb") as handle:
            if file_identity(os.fstat(handle.fileno())) != refs[0].file_id:
                raise _HistoryFileMoved(path)
            return {ref: row for ref in refs if (row := _row_at(handle, ref)) is not None}
    except FileNotFoundError as exc:
        raise _HistoryFileMoved(path) from exc
    except OSError as exc:
        raise _read_error(path, exc) from exc


def _read_missing_rows(refs: Iterable[LineRef]) -> dict[LineRef, dict[str, Any]]:
    by_path: dict[str, list[LineRef]] = {}
    for ref in refs:
        by_path.setdefault(ref.path, []).append(ref)
    rows: dict[LineRef, dict[str, Any]] = {}
    for path, path_refs in by_path.items():
        rows.update(_read_file_rows(path, path_refs))
    return rows


def _rows_for_refs(refs: list[LineRef]) -> list[dict[str, Any]]:
    cached = {ref: row for ref in refs if (row := _ROW_CACHE.get(_cache_key(ref))) is not None}
    fresh = _read_missing_rows(ref for ref in refs if ref not in cached)
    rows = {**cached, **fresh}
    for ref in refs[-ROW_CACHE_MAX:]:
        if ref in rows:
            _ROW_CACHE[_cache_key(ref)] = rows[ref]
            _ROW_CACHE.move_to_end(_cache_key(ref))
    while len(_ROW_CACHE) > ROW_CACHE_MAX:
        _ROW_CACHE.popitem(last=False)
    return [rows[ref] for ref in refs if ref in rows]


def _cache_key(ref: LineRef) -> tuple[str, tuple[int, int], int]:
    return (ref.path, ref.file_id, ref.offset)


def _rows_between(
    start: float = float("-inf"), end: float = float("inf"), *, clear_only: bool = False
) -> list[dict[str, Any]]:
    with _HISTORY_LOCK:
        try:
            return _rows_for_refs(_refreshed_index().select(start, end, clear_only=clear_only))
        except _HistoryFileMoved:
            logger.info("optimization_history: beim Lesen rotiert, zweiter Versuch.")
        try:
            return _rows_for_refs(_refreshed_index().select(start, end, clear_only=clear_only))
        except _HistoryFileMoved as exc:
            raise HistoryReadError(
                f"Produktiv-Log {exc} wurde während des Lesens ersetzt."
            ) from exc


def _last_rows_of_file(path: str, limit: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        for line in iter_lines_from_end(path):
            if len(rows) >= limit:
                break
            entry = _parse_line(line, path, 0)
            row = None if entry is None else _row_from_json_entry(entry)
            if row is not None:
                rows.append(row)
    except FileNotFoundError:
        logger.info("optimization_history: %s beim Lesen nicht mehr vorhanden.", path)
    except OSError as exc:
        raise _read_error(path, exc) from exc
    return rows


def recent_history_rows(limit: int = RECENT_ROWS) -> list[dict[str, Any]]:
    """The last ``limit`` logged rows, oldest first."""
    rows: list[dict[str, Any]] = []
    for path in reversed(_history_paths_to_load()):
        if len(rows) >= limit:
            break
        rows.extend(_last_rows_of_file(path, limit - len(rows)))
    return _sorted_history_rows(rows[::-1])


def _row_sort_instant(row: dict[str, Any]) -> datetime:
    instant = row.get("_instant")
    if instant is not None:
        return instant
    from runtime_store import capacity_peak_store

    return capacity_peak_store.host_aware(row["completed_at"]).astimezone(timezone.utc)


def row_instant(row: dict[str, Any]) -> datetime:
    """When the logged run was completed (time zone aware)."""
    return _row_sort_instant(row)


def _sorted_history_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=_row_sort_instant)


def load_optimization_history(days_back: int | None = 7) -> pd.DataFrame:
    """Lädt die Produktiv-Historie als DataFrame (neueste zuerst)."""
    cutoff = float("-inf")
    if days_back is not None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days_back))).timestamp()
    rows = _rows_between(cutoff)
    if not rows:
        return pd.DataFrame(columns=_HISTORY_COLUMNS)
    display_rows = [{key: row.get(key) for key in _HISTORY_COLUMNS} for row in reversed(rows)]
    return pd.DataFrame(display_rows)


def load_history_entry_at(completed_at: datetime) -> dict[str, Any] | None:
    """Rohdaten eines JSONL-Eintrags zu einem Zeitpunkt (für Detailansicht)."""
    for row in _rows_between():
        delta = abs((row["completed_at"] - completed_at).total_seconds())
        if delta < 60:
            return row.get("_raw")
    return None


def _replay_entry_from_row(row: dict[str, Any]) -> dict[str, Any] | None:
    raw = row.get("_raw")
    if isinstance(raw, dict):
        return strip_metadata(raw)
    return None


def _planning_zone() -> ZoneInfo:
    return ZoneInfo(config.get_planning_timezone())


def _window_bound(moment: datetime) -> datetime:
    return align_to_planning_timezone(moment, config.get_planning_timezone())


def load_replay_entries_between(
    window_start: datetime,
    window_end: datetime,
) -> list[dict[str, Any]]:
    """Produktiv-Einträge mit completed_at in [window_start, window_end) (JSONL only)."""
    start = _window_bound(window_start).timestamp()
    end = _window_bound(window_end).timestamp()
    rows = _rows_between(start, end, clear_only=True)
    return [entry for row in rows if (entry := _replay_entry_from_row(row)) is not None]


def iter_replay_entries_between(
    window_start: datetime, window_end: datetime
) -> Iterator[dict[str, Any]]:
    """Like :func:`load_replay_entries_between`, yielded one by one over a long window."""
    start = _window_bound(window_start).astimezone(timezone.utc)
    end = _window_bound(window_end).astimezone(timezone.utc)
    while start < end:
        chunk_end = min(start + timedelta(days=1), end)
        yield from load_replay_entries_between(start, chunk_end)
        start = chunk_end


def earliest_replay_completed_at() -> datetime | None:
    """Frühester bekanntes completed_at aus JSONL (aware, Planungszeitzone)."""
    with _HISTORY_LOCK:
        earliest = _refreshed_index().earliest()
    if earliest is None:
        return None
    return datetime.fromtimestamp(earliest, timezone.utc).astimezone(_planning_zone())


def logged_soc_percent(row: dict[str, Any]) -> float | None:
    """Geloggter ESS-SoC [%] einer Historien-Zeile; ``None`` ohne Wert."""
    soc = row["_raw"].get("soc_percent")
    return None if soc is None else float(soc)


@dataclass(frozen=True)
class ProductionLogSourceInfo:
    """Metadaten zur aktuell eingebundenen Produktiv-Log-Datei."""

    runtime_dir: str
    env_runtime_dir: str | None
    history_file: str
    history_exists: bool
    history_size_bytes: int | None
    history_modified_at: datetime | None


def describe_production_log_source() -> ProductionLogSourceInfo:
    """Beschreibt, welche Datei die UI für den Produktiv-Log liest."""
    runtime_dir = os.path.abspath(resolved_runtime_dir())
    history_file = os.path.abspath(history_file_path())
    history_exists = os.path.isfile(history_file)
    history_size: int | None = None
    history_mtime: datetime | None = None
    if history_exists:
        stat = os.stat(history_file)
        history_size = stat.st_size
        history_mtime = datetime.fromtimestamp(stat.st_mtime)
    return ProductionLogSourceInfo(
        runtime_dir=runtime_dir,
        env_runtime_dir=read_runtime_path() or None,
        history_file=history_file,
        history_exists=history_exists,
        history_size_bytes=history_size,
        history_modified_at=history_mtime,
    )
