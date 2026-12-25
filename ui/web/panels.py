"""Cockpit panels that write elsewhere than the inputs file: weekly plan, wallboxes, PV snow.

Texts and rules come from the panels of the Streamlit pages. Wallboxes and snow switch are on the
Monitor there; the web UI has a Monitor only in the expert version, so they are on its Cockpit.
"""
from __future__ import annotations

from typing import Any

from house_config import ev_week_plan as plan
from runtime_store import ev_assignments
from runtime_store.optimize_request import OptimizeRequestError, request_optimize
from ui import cockpit_week_plan_panel as week
from ui import ev_assignment_panel as wallbox
from ui import pv_snow_panel as snow


def text_field(body: dict[str, Any], key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"'{key}' fehlt.")
    return value


def flag(body: dict[str, Any]) -> bool:
    if not isinstance(body.get("on"), bool):
        raise ValueError(f"'on' muss true oder false sein (ist {body.get('on')!r}).")
    return body["on"]


# --- weekly plan ---------------------------------------------------------------------------


def week_plan(ev_id: str) -> dict[str, Any]:
    try:
        blocks = week.read_blocks(ev_id)
    except (ValueError, KeyError, OSError) as exc:
        return {"error": f"Wochenplan nicht lesbar: {exc}"}
    return {
        "intro": week.INTRO,
        "days": [
            {
                "day": day,
                "label": plan.DAY_LABELS[day],
                "on": block is not None,
                "ready": week.ready_hour(block or plan.DEFAULT_DAY_PLANS[day]),
                "caption": week.day_caption(block),
                "block": block,
            }
            for day, block in blocks.items()
        ],
    }


def _restore(body: dict[str, Any]) -> dict | None:
    """The day plan the browser saw before it was switched off (checked again on saving)."""
    last = body.get("restore")
    if last is not None and not isinstance(last, dict):
        raise ValueError("'restore' muss ein Tagesplan sein.")
    return last


def change_week(ev_id: str, body: dict[str, Any]) -> str | None:
    """Save one day type; the daemon reads the house profile again with its next run.

    The configuration of this process is not reloaded here (see ``payload``), so a run is
    asked for right away. The text says so when that did not work.
    """
    day = text_field(body, "day")
    if "ready" in body:
        if type(body["ready"]) is not int:
            raise ValueError("Fertig um: ganze Stunde erwartet.")
        change: dict[str, Any] = {"ready_by_hour": body["ready"]}
    else:
        change = {"enabled": flag(body), "restore": _restore(body)}
    from runtime_store.shadow.errors import ConfigReadOnlyError

    try:
        week.save_to_profile(ev_id, day, **change)
    except KeyError as exc:
        raise ValueError(str(exc.args[0])) from exc
    except ConfigReadOnlyError as exc:
        raise ValueError(str(exc)) from exc
    try:
        request_optimize()
    except OptimizeRequestError as exc:
        return f"Wochenplan gespeichert; Earnie plant damit ab dem nächsten Takt ({exc})."
    return None


# --- wallboxes -----------------------------------------------------------------------------


def _row_id(row: dict[str, Any]) -> str:
    return str(row["wallbox_id"])


def wallboxes() -> dict[str, Any] | None:
    """``None`` when no EV is assigned dynamically."""
    evs, boxes = wallbox.dynamic_setup()
    if not evs:
        return None
    snapshot = ev_assignments.read_assignments_snapshot()
    if snapshot is None:
        return {"rows": [], "captions": [wallbox.NOT_WRITTEN]}
    return {
        "rows": [
            {
                "id": _row_id(row),
                "text": wallbox.row_text(row, evs, boxes),
                "note": row.get("note") or None,
                "session": row.get("session"),
                "choices": [[ev, wallbox.ev_label(evs, ev)] for ev in wallbox.row_candidates(row)],
            }
            for row in snapshot.get("wallboxes") or []
        ],
        "captions": [
            text for text in (wallbox.blind_text(evs), f"Stand: {snapshot.get('updated_at')}") if text
        ],
    }


def pick_ev(body: dict[str, Any]) -> str | None:
    """Assign the chosen EV; refused when the wallbox has a new session since the page was drawn."""
    wallbox_id, ev_id, session = (text_field(body, key) for key in ("wallbox", "ev", "session"))
    rows = (ev_assignments.read_assignments_snapshot() or {}).get("wallboxes") or []
    row = next((row for row in rows if _row_id(row) == wallbox_id), None)
    if row is None or str(row.get("session")) != session or ev_id not in wallbox.row_candidates(row):
        raise ValueError("An dieser Wallbox hat sich etwas geändert, bitte neu auswählen.")
    return wallbox.send_pick(wallbox_id, ev_id, session)


# --- PV snow -------------------------------------------------------------------------------


def snow_panel() -> dict[str, Any] | None:
    view = snow.snow_view()
    if view is None or not (view.planes or view.notes or view.error):
        return None
    return {
        "error": view.error,
        "reset": snow.RESET_LABEL if view.error else None,
        "hint": view.hint,
        "help": snow.PLANE_HELP if view.planes else None,
        "planes": [
            {"id": p.plane, "label": p.label, "on": p.covered, "caption": p.caption} for p in view.planes
        ],
        "notes": list(view.notes),
    }


def change_snow(body: dict[str, Any]) -> None:
    plane, view = text_field(body, "plane"), snow.snow_view()
    if view is None or plane not in {p.plane for p in view.planes}:
        raise ValueError(f"Unbekanntes PV-Feld: {plane!r}.")
    snow.set_snow(plane, flag(body))
