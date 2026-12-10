"""JSON file of the hub push inbox (``runtime/ehal_push_inbox.json``): paths, load, write.

Split out of ``runtime_store.ehal_push_inbox``, which re-exports every name here and owns
the in-process cache and the flush timer.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from runtime_store.persist_paths import runtime_path

logger = logging.getLogger("runtime_store.ehal_push_inbox")

INBOX_FILENAME = "ehal_push_inbox.json"
INBOX_FILENAME_LEGACY = "loxone_push_inbox.json"


def _inbox_path() -> str:
    return runtime_path(INBOX_FILENAME)


def _legacy_inbox_path() -> str:
    return runtime_path(INBOX_FILENAME_LEGACY)


def _load_inbox_from_path(path: str) -> dict[str, dict[str, Any]]:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError, TypeError):
        return {}
    rows = data.get("signals") if isinstance(data, dict) else None
    return (
        {str(k): v for k, v in rows.items() if isinstance(v, dict)}
        if isinstance(rows, dict)
        else {}
    )


def load_inbox() -> dict[str, dict[str, Any]]:
    """Return ``{ehal_id: row}``; empty dict if missing/invalid.

    Prefers ``ehal_push_inbox.json``; falls back to legacy ``loxone_push_inbox.json``.
    """
    rows = _load_inbox_from_path(_inbox_path())
    if rows:
        return rows
    return _load_inbox_from_path(_legacy_inbox_path())


def _write_inbox(rows: dict[str, dict[str, Any]], path: str | None = None) -> None:
    path = path or _inbox_path()
    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.tmp"
    raw = json.dumps({"signals": rows}, indent=2, ensure_ascii=False)
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(raw)
        os.replace(tmp, path)
    except OSError as exc:
        logger.warning("ehal push inbox write failed: %s", exc)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
