#!/usr/bin/env python3
"""Archiviert einen Produktiv-Dump als versionierte Regression-Fixture.

Customer / production dumps with personal data must **not** land in the public
``tests/fixtures/prod_dumps/`` tree. Prefer::

    python -m scripts.run_regression --intake DUMP.zip --id REG-<issue>-<slug> \\
        --private --seed-anchor "..."   # or --cycle-index N

into the private repo ``Earnie-regression-private`` (Regression P2).
"""
from __future__ import annotations

import argparse
import gzip
import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from runtime_store.debug_dump_inputs import collect_dump_context, copy_inputs_to_directory

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "runtime-prod"
FIXTURES_ROOT = ROOT / "tests" / "fixtures" / "prod_dumps"

ARCHIVE_FILES = (
    "optimization_history.jsonl",
    "flexible_consumers_state.json",
    "optimizer_run_state.json",
    "live_optimization_debug.json",
    "pv_counter_state.json",
)


def _dir_with_history(path: Path) -> Path | None:
    if (path / "optimization_history.jsonl").is_file():
        return path
    return None


def _read_capture_manifest(extract_root: Path) -> dict | None:
    path = extract_root / "manifest.json"
    if not path.is_file():
        return None
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, dict) else None


def _copy_inputs_from_extract(extract_root: Path, target: Path) -> list[str]:
    """Copy inputs/ from a unified dump extract into the fixture folder."""
    inputs_dir = extract_root / "inputs"
    if not inputs_dir.is_dir():
        return []
    copied: list[str] = []
    for path in sorted(inputs_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(extract_root).as_posix()
        dest = target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        copied.append(rel)
    return copied


def _resolve_source_dir(source: Path) -> tuple[Path, Path | None, dict | None]:
    """
    Resolve history directory.

    Returns (history_dir, extract_root_or_None, capture_manifest_or_None).
    """
    if source.is_dir():
        for candidate in (
            source,
            source / "runtime",
            source / "data",
            source / "_full",
        ):
            found = _dir_with_history(candidate)
            if found is not None:
                manifest = _read_capture_manifest(source)
                return found, source if manifest else None, manifest
        raise FileNotFoundError(
            f"Kein optimization_history.jsonl unter {source} "
            "(erwartet Ordner, runtime/, data/, _full/ oder .zip)"
        )
    if source.is_file() and source.suffix.lower() == ".zip":
        target = source.parent / "_archive_extract"
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        with zipfile.ZipFile(source, "r") as archive:
            archive.extractall(target)
        manifest = _read_capture_manifest(target)
        for candidate in (
            target,
            target / "runtime",
            target / "data",
        ):
            found = _dir_with_history(candidate)
            if found is not None:
                return found, target, manifest
        raise FileNotFoundError(
            f"Kein optimization_history.jsonl in {source} "
            "(ZIP mit runtime/ oder flachem Ordner erwartet)"
        )
    raise FileNotFoundError(f"Quelle nicht gefunden: {source}")


def _write_manifest(
    target: Path,
    *,
    case_id: str,
    title: str,
    symptom: str,
    app_version: str,
    recorded_at: str,
    files: list[str],
    regression: dict,
    env_overrides: dict[str, str],
    resolved_paths: dict[str, str],
) -> None:
    manifest = {
        "id": case_id,
        "title": title,
        "symptom": symptom,
        "recorded_at": recorded_at,
        "app_version": app_version,
        "archived_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "files": files,
        "env_overrides": env_overrides,
        "resolved_paths": resolved_paths,
        "regression": regression,
    }
    with open(target / "manifest.json", "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def archive_prod_dump(
    *,
    case_id: str,
    title: str,
    symptom: str,
    source: Path,
    app_version: str,
    recorded_at: str,
    regression: dict | None,
    force: bool,
) -> Path:
    if not case_id or any(ch in case_id for ch in r"\/:*?<>|"):
        raise ValueError(f"Ungültige Fall-ID: {case_id!r}")

    target = FIXTURES_ROOT / case_id
    if target.exists() and not force:
        raise FileExistsError(
            f"{target} existiert bereits – --force zum Überschreiben"
        )
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)

    source_dir, extract_root, capture_manifest = _resolve_source_dir(source)
    copied: list[str] = []
    for name in ARCHIVE_FILES:
        src = source_dir / name
        packed = source_dir / f"{name}.gz"
        if packed.is_file():
            (target / name).write_bytes(gzip.decompress(packed.read_bytes()))
            copied.append(name)
            continue
        if not src.is_file():
            continue
        shutil.copy2(src, target / name)
        copied.append(name)

    input_roots: list[Path] = []
    if extract_root is not None:
        input_roots.append(extract_root)
    input_roots.extend((source_dir, source_dir.parent))
    dumped_inputs: list[str] = []
    for root in input_roots:
        dumped_inputs = _copy_inputs_from_extract(root, target)
        if dumped_inputs:
            copied.extend(dumped_inputs)
            break
    if not dumped_inputs:
        copied.extend(copy_inputs_to_directory(target))

    if "optimization_history.jsonl" not in copied:
        raise FileNotFoundError(
            f"optimization_history.jsonl fehlt in {source_dir} – Archiv abgebrochen"
        )

    dump_context = collect_dump_context()
    env_overrides = dump_context["env_overrides"]
    resolved_paths = dump_context["resolved_paths"]
    resolved_app_version = app_version
    resolved_title = title
    resolved_symptom = symptom
    if isinstance(capture_manifest, dict):
        if not resolved_app_version:
            resolved_app_version = str(capture_manifest.get("app_version") or "")
        meta = capture_manifest.get("meta")
        if not isinstance(meta, dict):
            meta = capture_manifest.get("prod")
        if isinstance(meta, dict):
            if not resolved_title and meta.get("title"):
                resolved_title = str(meta["title"])
            if not resolved_symptom and meta.get("symptom"):
                resolved_symptom = str(meta["symptom"])
        if capture_manifest.get("env_overrides"):
            env_overrides = capture_manifest["env_overrides"]
        if capture_manifest.get("resolved_paths"):
            resolved_paths = capture_manifest["resolved_paths"]

    _write_manifest(
        target,
        case_id=case_id,
        title=resolved_title,
        symptom=resolved_symptom,
        app_version=resolved_app_version,
        recorded_at=recorded_at,
        files=copied,
        env_overrides=env_overrides,
        resolved_paths=resolved_paths,
        regression=regression or {},
    )
    return target


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Produktiv-Dump nach tests/fixtures/prod_dumps/ archivieren "
            "(Ordner, NAS-ZIP oder debug_dump_*.zip). "
            "Kundendaten: nicht hier — "
            "python -m scripts.run_regression --intake … --private"
        ),
    )
    parser.add_argument("--id", required=True, help="Eindeutige Fall-Kennung (Ordnername)")
    parser.add_argument("--title", required=True, help="Kurzbeschreibung")
    parser.add_argument("--symptom", required=True, help="Beobachtetes Fehlerbild")
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE / "runtime.zip",
        help="Ordner oder ZIP (Standard: runtime-prod/runtime.zip)",
    )
    parser.add_argument("--app-version", default="", help="App-Version aus dem Dump")
    parser.add_argument(
        "--recorded-at",
        default=datetime.now().date().isoformat(),
        help="Datum des Vorfalls (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--regression-json",
        default="",
        help="JSON-Objekt mit Regression-Metriken (optional)",
    )
    parser.add_argument("--force", action="store_true", help="Bestehendes Archiv überschreiben")
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    regression = {}
    if args.regression_json.strip():
        regression = json.loads(args.regression_json)
    target = archive_prod_dump(
        case_id=args.id,
        title=args.title,
        symptom=args.symptom,
        source=args.source,
        app_version=args.app_version,
        recorded_at=args.recorded_at,
        regression=regression,
        force=args.force,
    )
    print(f"Archiv angelegt: {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
