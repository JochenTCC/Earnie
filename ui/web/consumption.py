"""Consumption data for the planning: state, and generating them from the house profile.

The planning needs them from the first run on, and again after the house profile has changed. In
Streamlit this is in the Scenario Explorer and the Monitor; neither is on the box.
"""
from __future__ import annotations

import os
import threading
from typing import Any

from data import cons_data_store
from runtime_store.optimize_request import OptimizeRequestError, request_optimize
from runtime_store.shadow.mode import is_shadow_mode
from ui import cons_data_refresh, setup_readiness
from ui.web.jobs import run_script

_TIMEOUT_SEC = 900  # the climate download alone may take two minutes, then a slow CPU
_running = threading.Lock()
_populated: tuple[tuple[int, int], bool] | None = None

HELP = (
    "Aus Ihrem Hausprofil berechnet Earnie den Verbrauch je Stunde; daraus plant es, solange Messwerte "
    "fehlen. Gemessene Stunden bleiben erhalten. Earnie lädt dafür Klimadaten von Open-Meteo, das Erzeugen "
    "kann einige Minuten dauern."
)
MISSING = "Verbrauchsdaten fehlen: Ohne sie kann Earnie nicht planen."
_WHERE = "Auf der Seite **Optimierer-Dienst** lassen sie sich erzeugen."


def _has_rows() -> bool:
    """The file has a row per hour for years: read again only after it has changed."""
    global _populated
    try:
        found = os.stat(cons_data_store.get_output_path())
    except FileNotFoundError:
        return False
    stamp = (found.st_mtime_ns, found.st_size)
    if _populated is None or _populated[0] != stamp:
        _populated = (stamp, cons_data_store.is_cons_data_populated())
    return _populated[1]


def _problem() -> tuple[str, str] | None:
    if not _has_rows():
        return "warning", MISSING
    reason = cons_data_store.cons_data_consumer_match_reason()
    if reason is not None:
        return "warning", cons_data_refresh.stale_baseline_text(reason)
    text = cons_data_refresh.baseload_floor_text()
    return None if text is None else ("warning", text)


def section() -> dict[str, Any] | None:
    """Card on the page „Optimierer-Dienst“; ``None`` before there is a house profile."""
    if not setup_readiness.is_planning_ready():
        return None
    problem = _problem()
    return {
        "problem": problem[1] if problem else None,
        "state": None if problem else "Die Verbrauchsdaten passen zum Hausprofil.",
        "help": HELP,
        "label": "Verbrauchsdaten erzeugen",
        "disabled": is_shadow_mode(),
        "running": _running.locked(),
    }


def notice() -> tuple[str, str] | None:
    """Above every page."""
    if not setup_readiness.is_planning_ready():
        return None
    problem = _problem()
    return None if problem is None else (problem[0], f"{problem[1]} {_WHERE}")


def generate(_raw: bytes) -> dict[str, Any]:
    """The server calls this outside its builder thread; the work runs in its own process."""
    if is_shadow_mode():
        raise ValueError("Im Shadow-Modus erzeugt Earnie keine Verbrauchsdaten.")
    if not setup_readiness.is_planning_ready():
        raise ValueError("Zuerst die Einrichtung abschließen: Ohne Hausprofil gibt es keinen Verbrauch zu berechnen.")
    if not _running.acquire(blocking=False):
        raise ValueError("Die Verbrauchsdaten werden gerade erzeugt. Bitte warten.")
    try:
        run_script("scripts.generate_consumption_baseline", b"", timeout_sec=_TIMEOUT_SEC, name="Das Erzeugen")
    finally:
        _running.release()
    text = "Verbrauchsdaten erzeugt."
    try:
        request_optimize()
    except OptimizeRequestError as exc:
        return {"message": f"{text} Earnie plant damit ab dem nächsten Takt ({exc})."}
    return {"message": f"{text} Earnie plant jetzt damit."}
