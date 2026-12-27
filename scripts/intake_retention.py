"""List private support data and regression cases past their ``delete_after`` date.

    python -m scripts.intake_retention --due
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

ENV_DATA_DIR = "EARNIE_PRIVATE_DATA_DIR"
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[2] / "Earnie-regression-private"


def _configure_console_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


@dataclass(frozen=True)
class RetentionItem:
    path: Path
    delete_after: date | None


def _to_date(value: object, source: Path) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ValueError(f"{source}: delete_after is not a date: {value!r}") from exc


def _intake_item(folder: Path) -> RetentionItem:
    meta = folder / "upload.json"
    if not meta.is_file():
        return RetentionItem(folder, None)
    document = json.loads(meta.read_text(encoding="utf-8"))
    return RetentionItem(folder, _to_date(document.get("delete_after"), meta))


def _case_item(meta: Path) -> RetentionItem:
    document = yaml.safe_load(meta.read_text(encoding="utf-8"))
    return RetentionItem(meta.parent, _to_date(document.get("delete_after"), meta))


def collect_items(data_dir: Path) -> list[RetentionItem]:
    """All intake folders and cases below ``data_dir``."""
    if not data_dir.is_dir():
        raise ValueError(f"private data folder not found: {data_dir} (set {ENV_DATA_DIR})")
    folders = sorted(path for path in data_dir.glob("intake/*/*") if path.is_dir() and not path.name.startswith("."))
    cases = sorted(data_dir.glob("cases/*/case.yaml"))
    return [_intake_item(folder) for folder in folders] + [_case_item(meta) for meta in cases]


def main(argv: list[str] | None = None, *, today: date | None = None) -> int:
    """Exit code 1 when something is past its date, 2 on an error."""
    _configure_console_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--due", action="store_true", help="only items past their date")
    parser.add_argument("--data-dir", type=Path, default=Path(os.environ.get(ENV_DATA_DIR) or DEFAULT_DATA_DIR))
    args = parser.parse_args(argv)
    today = today or date.today()
    try:
        items = collect_items(args.data_dir)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    due = [item for item in items if item.delete_after and item.delete_after <= today]
    dated = [item for item in items if item.delete_after]
    for item in due if args.due else dated:
        mark = "DUE " if item in due else "    "
        print(f"{mark}{item.delete_after}  {item.path.relative_to(args.data_dir).as_posix()}")
    print(f"{len(due)} due, {len(dated) - len(due)} later, {len(items) - len(dated)} without delete_after")
    return 1 if due else 0


if __name__ == "__main__":
    sys.exit(main())
