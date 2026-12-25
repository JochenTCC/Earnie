"""Unified debug-dump ZIP (dump_type=debug), schema v3 only."""
from __future__ import annotations

import gzip
import json
import logging
import os
import re
import tempfile
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Sequence

import config
from runtime_store import optimization_history
from runtime_store.debug_dump_inputs import collect_dump_context, write_inputs_to_zip
from runtime_store.live_optimization_debug import _json_safe
from runtime_store.persist_paths import runtime_dir, runtime_path
from runtime_store.recorder_config_pack import (
    PACK_ARCNAME,
    SEGMENT_GZ_SUFFIX,
    build_config_pack,
    compress_segment_xz,
    expand_recorder_dump,
    segment_xz_arcname,
)

logger = logging.getLogger(__name__)

DUMP_SCHEMA_VERSION = 3
DUMP_TYPE_DEBUG = "debug"
DUMP_TYPES = (DUMP_TYPE_DEBUG,)

_OPTIONAL_RUNTIME = (
    "optimizer_run_state.json",
    "live_optimization_debug.json",
    "flexible_consumers_state.json",
    "pv_counter_state.json",
    "powerstation_reserves.json",
    "capacity_peaks.json",
    "capacity_peaks_observe.json",
    "capacity_peaks_observe_measured.json",
    "import_cap_report.json",
    "cycle_stats.jsonl",
    "solver_index.json",
    "daemon_heartbeat.json",
    "earnie.log",
    "main_stdio.log",
)
ATTACHMENTS_DIR = "anhaenge"
_RECORDER_CONFIGS_PREFIX = "recorder/configs/"
HISTORY_MODE_WINDOW = "window"
HISTORY_MODE_FULL = "full"
# ``written_at`` is written near the start of every history line (optimization_history.append).
_WRITTEN_AT_RE = re.compile(rb'"written_at":\s*"(\d{4}-\d{2}-\d{2})')
_WRITTEN_AT_SCAN_BYTES = 1024

# Arcnames relative to ZIP root (validate/replay profiles).
PROFILE_REQUIRED: dict[str, tuple[str, ...]] = {
    DUMP_TYPE_DEBUG: ("runtime/optimization_history.jsonl",),
}
PROFILE_OPTIONAL: dict[str, tuple[str, ...]] = {
    DUMP_TYPE_DEBUG: tuple(f"runtime/{name}" for name in _OPTIONAL_RUNTIME),
}


def _history_path_candidates() -> list[str]:
    """
    Candidate paths for optimization_history.jsonl.

    Docker mounts host runtime at ``/app/runtime``, while ``runtime_dir()`` may
    prefer a baked-in empty ``earnie_env/runtime``. Writers use HISTORY_FILE
    (default ``runtime/…``). When RUNTIME_PATH is unset, fall back to writer
    paths that actually exist.
    """
    from runtime_store.env_vars import read_runtime_path

    primary = runtime_path(optimization_history.HISTORY_FILENAME)
    ordered: list[str] = [primary]
    if read_runtime_path():
        return ordered
    for path in (
        optimization_history.history_file_path(),
        os.path.join("runtime", optimization_history.HISTORY_FILENAME),
    ):
        if path and path not in ordered:
            ordered.append(path)
    return ordered


def resolve_history_src() -> str:
    """Return the first existing history path, or the primary candidate if none."""
    candidates = _history_path_candidates()
    for path in candidates:
        if os.path.isfile(path):
            return path
    return candidates[0]


def _dump_runtime_base(history_src: str) -> str:
    parent = os.path.dirname(history_src)
    return parent if parent else runtime_dir()


def resolve_output_dir() -> str:
    """Absolute path for debug-dump ZIPs (config key chart_debug_capture_dir)."""
    configured = config.get_ui_chart_debug_capture_dir()
    if os.path.isabs(configured):
        return configured
    # Prefer directory that holds the live history (volume mount in Docker).
    history_src = resolve_history_src()
    if os.path.isfile(history_src):
        return os.path.join(_dump_runtime_base(history_src), configured)
    return os.path.join(runtime_dir(), configured)


def _zip_timestamp(moment: datetime) -> str:
    return moment.strftime("%Y%m%d_%H%M%S")


def _read_app_version() -> str:
    try:
        from version import __version__

        return __version__
    except ImportError:
        return "unknown"


def _copy_runtime_file_if_present(
    archive: zipfile.ZipFile,
    filename: str,
    *,
    runtime_base: str,
) -> str | None:
    path = os.path.join(runtime_base, filename)
    arcname = f"runtime/{filename}"
    if os.path.isfile(f"{path}.gz"):
        # The package keeps the plain file: it is compressed itself and its readers stay as they are.
        with gzip.open(f"{path}.gz", "rb") as handle:
            archive.writestr(arcname, handle.read())
        return arcname
    if not os.path.isfile(path):
        return None
    archive.write(path, arcname=arcname)
    return arcname


def _readme_text() -> str:
    required = ", ".join(PROFILE_REQUIRED[DUMP_TYPE_DEBUG])
    optional = ", ".join(PROFILE_OPTIONAL[DUMP_TYPE_DEBUG])
    return (
        f"Earnie Debug-Dump (dump_type={DUMP_TYPE_DEBUG}, "
        f"schema_version={DUMP_SCHEMA_VERSION})\n"
        "manifest.json – Metadaten, optional chart + meta (Titel/Symptom), "
        "optional recorder window\n"
        "inputs/* – aktive Konfigurationen fuer spaetere Reproduktion\n"
        "recorder/* – optional cycle-recorder ring buffer "
        "(Lastprofile, nur an Maintainer weitergeben); Config-Snapshots gepackt in "
        "recorder/configs.pack.json, Zyklen als cycles_*.jsonl.xz; entpacken: "
        "python -m runtime_store.recorder_config_pack <dump>/recorder\n"
        "runtime/optimization_history.jsonl – Standard: nur das Recorder-Fenster "
        "(manifest.history)\n"
        f"{ATTACHMENTS_DIR}/* – optional vom Benutzer beigelegte Dateien\n"
        f"Required runtime: {required}\n"
        f"Optional runtime: {optional}\n"
        "Replay: python -m scripts.replay_debug_dump <zip-or-dir>\n"
    )


def _base_manifest(
    *,
    captured_at: datetime,
    dump_context: dict[str, object],
) -> dict[str, Any]:
    return {
        "schema_version": DUMP_SCHEMA_VERSION,
        "dump_type": DUMP_TYPE_DEBUG,
        "captured_at": captured_at.isoformat(timespec="seconds"),
        "app_version": _read_app_version(),
        "env_overrides": dump_context["env_overrides"],
        "resolved_paths": dump_context["resolved_paths"],
        "files": {
            "required_present": [],
            "optional_present": [],
        },
        "included_input_files": [],
    }


def write_debug_dump_zip(
    *,
    chart_payload: dict[str, Any] | None = None,
    title: str = "",
    symptom: str = "",
    case_id: str = "",
    captured_at: datetime | None = None,
    attachments: Sequence[tuple[str, bytes]] = (),
    full_history: bool = False,
) -> str:
    """
    Write a unified debug-dump ZIP (schema v3). Returns absolute path.

    ``runtime/optimization_history.jsonl`` (plus monthly archive siblings
    ``optimization_history.jsonl.*``) holds only the lines of the recorder
    window by default (``history_window_start``); ``full_history=True`` copies
    the files unchanged. ``manifest.history`` records mode and counts. Optional
    ``chart_payload`` is stored under ``manifest.chart`` when provided;
    ``attachments`` (file name, bytes) land under ``anhaenge/``.
    """
    moment = captured_at or datetime.now()
    if moment.tzinfo is not None:
        moment = moment.replace(tzinfo=None)

    history_src = resolve_history_src()
    if not os.path.isfile(history_src):
        raise FileNotFoundError(
            f"{optimization_history.HISTORY_FILENAME} fehlt – Debug-Dump abgebrochen"
        )

    runtime_base = _dump_runtime_base(history_src)
    output_dir = resolve_output_dir()
    os.makedirs(output_dir, exist_ok=True)
    zip_name = f"debug_dump_{_zip_timestamp(moment)}.zip"
    zip_path = os.path.join(output_dir, zip_name)

    dump_context = collect_dump_context()
    manifest = _base_manifest(captured_at=moment, dump_context=dump_context)
    manifest["meta"] = {
        "title": title or "",
        "symptom": symptom or "",
        "case_id": case_id or "",
    }
    if chart_payload is not None:
        manifest["chart"] = chart_payload

    required_present: list[str] = []
    optional_present: list[str] = []

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        input_files = write_inputs_to_zip(archive)
        manifest["included_input_files"] = input_files

        history_since = None if full_history else history_window_start(moment.date())
        history_meta = _write_history(
            archive, history_src, since=history_since, optional_present=optional_present
        )
        manifest["history"] = history_meta
        required_present.append("runtime/optimization_history.jsonl")
        for filename in _OPTIONAL_RUNTIME:
            written = _copy_runtime_file_if_present(
                archive, filename, runtime_base=runtime_base
            )
            if written:
                optional_present.append(written)

        recorder_arcnames = _write_recorder_to_zip(
            archive, manifest, runtime_base=runtime_base
        )
        manifest["attachments"] = _write_attachments(archive, attachments)

        manifest["files"] = {
            "required_present": required_present,
            "optional_present": optional_present + recorder_arcnames,
        }
        archive.writestr(
            "manifest.json",
            json.dumps(_json_safe(manifest), indent=2, ensure_ascii=False),
        )
        archive.writestr("README.txt", _readme_text())

    return zip_path


def history_window_start(today: date) -> date:
    """First day of the history kept in a dump: same window as the recorder segments."""
    from runtime_store.cycle_recorder import retention_days

    return today - timedelta(days=max(int(retention_days()), 1) - 1)


def _copy_history_lines(
    source: str,
    archive: zipfile.ZipFile,
    arcname: str,
    *,
    since: date,
    keep_last_line: bool = False,
) -> dict[str, int]:
    """Copy lines with ``written_at`` on/after ``since``; lines without it are kept and counted.

    ``keep_last_line``: when no line falls into the window, the newest line is
    written anyway (counted as ``last_line_outside_window``), so a dump of an
    install that has not optimized for days still shows its last run.
    """
    since_key = since.isoformat().encode("ascii")
    counts = {"kept": 0, "dropped": 0, "without_written_at": 0, "last_line_outside_window": 0}
    last_dropped: bytes | None = None
    with open(source, "rb") as src, archive.open(arcname, "w", force_zip64=True) as dst:
        for line in src:
            match = _WRITTEN_AT_RE.search(line, 0, _WRITTEN_AT_SCAN_BYTES)
            if match is None:
                if line.strip():
                    counts["without_written_at"] += 1
                    counts["kept"] += 1
                    dst.write(line)
                continue
            if match.group(1) >= since_key:
                counts["kept"] += 1
                dst.write(line)
            else:
                counts["dropped"] += 1
                last_dropped = line
        if keep_last_line and counts["kept"] == 0 and last_dropped is not None:
            dst.write(last_dropped)
            counts["dropped"] -= 1
            counts["kept"] += 1
            counts["last_line_outside_window"] = 1
    return counts


def _write_history(
    archive: zipfile.ZipFile,
    history_src: str,
    *,
    since: date | None,
    optional_present: list[str],
) -> dict[str, Any]:
    """Write the live history and its rotated siblings; returns ``manifest.history``."""
    sources = [(history_src, "runtime/optimization_history.jsonl")] + [
        (path, f"runtime/{os.path.basename(path)}")
        for path in optimization_history.list_rotated_siblings(history_src)
    ]
    if since is None:
        for path, arcname in sources:
            archive.write(path, arcname=arcname)
            if path != history_src:
                optional_present.append(arcname)
        return {"mode": HISTORY_MODE_FULL, "files": [arc for _, arc in sources]}

    totals = {"kept": 0, "dropped": 0, "without_written_at": 0, "last_line_outside_window": 0}
    files: list[str] = []
    for path, arcname in sources:
        if path != history_src and not _has_line_since(path, since):
            # Rotated month file the window does not reach into.
            totals["dropped"] += _count_lines(path)
            continue
        counts = _copy_history_lines(
            path, archive, arcname, since=since, keep_last_line=path == history_src
        )
        for key, value in counts.items():
            totals[key] += value
        files.append(arcname)
        if path != history_src:
            optional_present.append(arcname)
    return {
        "mode": HISTORY_MODE_WINDOW,
        "since": since.isoformat(),
        "files": files,
        "lines_kept": totals["kept"],
        "lines_dropped": totals["dropped"],
        "lines_without_written_at": totals["without_written_at"],
        "last_line_outside_window": bool(totals["last_line_outside_window"]),
    }


def _has_line_since(path: str, since: date) -> bool:
    """True when a line is on/after ``since`` or carries no ``written_at`` (it would be kept)."""
    since_key = since.isoformat().encode("ascii")
    with open(path, "rb") as handle:
        for line in handle:
            if not line.strip():
                continue
            match = _WRITTEN_AT_RE.search(line, 0, _WRITTEN_AT_SCAN_BYTES)
            if match is None or match.group(1) >= since_key:
                return True
    return False


def _count_lines(path: str) -> int:
    with open(path, "rb") as handle:
        return sum(1 for line in handle if line.strip())


def _attachment_arcname(name: str, used: set[str]) -> str:
    base = os.path.basename(name.replace("\\", "/")) or "anhang.bin"
    stem, ext = os.path.splitext(base)
    candidate = base
    index = 2
    while candidate in used:
        candidate = f"{stem}_{index}{ext}"
        index += 1
    used.add(candidate)
    return f"{ATTACHMENTS_DIR}/{candidate}"


def _write_attachments(
    archive: zipfile.ZipFile,
    attachments: Sequence[tuple[str, bytes]],
) -> list[str]:
    used: set[str] = set()
    written: list[str] = []
    for name, data in attachments:
        arcname = _attachment_arcname(name, used)
        archive.writestr(arcname, data)
        written.append(arcname)
    return written


def _write_recorder_to_zip(
    archive: zipfile.ZipFile,
    manifest: dict[str, Any],
    *,
    runtime_base: str,
) -> list[str]:
    """Optional recorder ring buffer; a missing or unreadable recorder never fails the dump.

    Config snapshots go into one ``recorder/configs.pack.json`` and the cycle
    segments into ``recorder/cycles_<date>.jsonl.xz``
    (``runtime_store.recorder_config_pack``); a packing error fails the dump.
    """
    try:
        from runtime_store.cycle_recorder import collect_recorder_dump_payload

        payload = collect_recorder_dump_payload(
            recorder_root=os.path.join(runtime_base, "recorder"),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("debug_dump: recorder attachment failed: %s", exc)
        return []
    written: list[str] = []
    snapshot_paths: list[str] = []
    segments = {"count": 0, "gz_bytes": 0, "xz_bytes": 0, "jsonl_bytes": 0}
    for source_path, arcname in payload.get("files") or []:
        if not os.path.isfile(source_path):
            continue
        if arcname.startswith(_RECORDER_CONFIGS_PREFIX):
            snapshot_paths.append(source_path)
            continue
        if arcname.endswith(SEGMENT_GZ_SUFFIX):
            # A segment that cannot be re-compressed fails the dump, like the pack.
            xz_bytes, text_len = compress_segment_xz(source_path)
            xz_arcname = segment_xz_arcname(arcname)
            # xz output does not shrink further; store it without deflate.
            archive.writestr(xz_arcname, xz_bytes, compress_type=zipfile.ZIP_STORED)
            written.append(xz_arcname)
            segments["count"] += 1
            segments["gz_bytes"] += os.path.getsize(source_path)
            segments["xz_bytes"] += len(xz_bytes)
            segments["jsonl_bytes"] += text_len
            continue
        archive.write(source_path, arcname=arcname)
        written.append(arcname)
    recorder_meta = payload.get("manifest")
    if recorder_meta is not None and segments["count"]:
        recorder_meta["segments_xz"] = segments
    if snapshot_paths:
        # Packing errors fail the dump: a dump without its snapshots cannot be replayed.
        pack_bytes, pack_summary = build_config_pack(snapshot_paths)
        archive.writestr(PACK_ARCNAME, pack_bytes)
        written.append(PACK_ARCNAME)
        if recorder_meta is not None:
            recorder_meta["configs_pack"] = pack_summary
    if recorder_meta:
        manifest["recorder"] = recorder_meta
    return written


def read_zip_bytes(zip_path: str) -> bytes:
    with open(zip_path, "rb") as handle:
        return handle.read()


def normalize_manifest(raw: dict[str, Any]) -> dict[str, Any]:
    """
    Accept schema v3 + dump_type ``debug`` only.

    Older chart/prod manifests (schema v1/v2) raise ValueError.
    """
    if not isinstance(raw, dict):
        raise ValueError("manifest.json is not a JSON object")
    version = int(raw.get("schema_version") or 0)
    dump_type = raw.get("dump_type")
    if dump_type == DUMP_TYPE_DEBUG and version >= DUMP_SCHEMA_VERSION:
        return raw
    raise ValueError(
        f"Unsupported dump manifest (schema_version={version!r}, "
        f"dump_type={dump_type!r}); only schema_version>={DUMP_SCHEMA_VERSION} "
        f"with dump_type={DUMP_TYPE_DEBUG!r} is accepted"
    )


def load_manifest_from_dir(root: str | Path) -> dict[str, Any]:
    path = Path(root) / "manifest.json"
    with open(path, encoding="utf-8") as handle:
        raw = json.load(handle)
    return normalize_manifest(raw)


def extract_dump_to_dir(source: str | Path, target: str | Path | None = None) -> Path:
    """Extract a dump ZIP to ``target`` (or a temp dir). Returns the root path.

    ``recorder/configs.pack.json`` is expanded into ``recorder/configs/<hash>.json``
    and ``recorder/cycles_*.jsonl.xz`` into ``recorder/cycles_*.jsonl.gz``.
    A directory is returned unchanged (expand it with
    ``python -m runtime_store.recorder_config_pack <dir>/recorder``).
    """
    source_path = Path(source)
    if source_path.is_dir():
        return source_path.resolve()
    if not source_path.is_file():
        raise FileNotFoundError(f"Dump not found: {source_path}")
    out = Path(target) if target else Path(tempfile.mkdtemp(prefix="debug_dump_"))
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source_path, "r") as archive:
        archive.extractall(out)
    expand_recorder_dump(out / "recorder")
    return out.resolve()


def validate_dump_layout(
    root: str | Path,
    dump_type: str | None = None,
) -> dict[str, Any]:
    """
    Validate required files for a dump directory.

    Returns the normalized manifest. Raises ValueError on missing required files.
    """
    root_path = Path(root)
    manifest = load_manifest_from_dir(root_path)
    resolved_type = dump_type or manifest.get("dump_type")
    if resolved_type not in DUMP_TYPES:
        raise ValueError(f"Unknown dump_type: {resolved_type!r}")
    missing: list[str] = []
    for arcname in PROFILE_REQUIRED[resolved_type]:
        if not (root_path / arcname).is_file():
            missing.append(arcname)
    if missing:
        raise ValueError(
            f"Dump incomplete for type={resolved_type}: missing {', '.join(missing)}"
        )
    return manifest
