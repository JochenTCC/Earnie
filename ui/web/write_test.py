"""Write test of the page „EHAL-Com“: its table, and the action in a process of its own.

``run`` is a job of ``ui/web/backend_jobs.py``: a round trip waits for seconds, and the process
reads the silent mode and the configuration as they are now. Rules and texts:
``ui/ehal_write_test.py``.
"""
from __future__ import annotations

import math
from typing import Any

from integrations.ehal_write_test import DEFAULT_ROUNDTRIP_WAIT_S
from ui import ehal_write_test as shared

ACTIONS = {"manual": "Alle schreiben", "roundtrip": "Auto-Roundtrip", "restore": "Sicher wiederherstellen"}


def _inputs() -> dict[str, dict[str, Any]]:
    """Value input per field, with the forced power as if it were released."""
    limits = {
        "max_power_kw": shared.max_battery_power_kw(),
        "ev_nominal_a": shared.default_ev_nominal_a(),
        "force_ess_active": True,
    }
    out = {}
    for field in shared.allowed_probe_fields(force_ess_active=True):
        entry = shared.probe_input(field, **limits)
        if shared.not_sendable(field, shared.probe_kind(field)) and "note" not in entry:
            entry = {"note": "Nicht testbar"}
        out[field] = entry
    return out


def _row(field: str, entry: dict[str, Any], targets: dict[str, str], max_power_kw: float) -> dict[str, Any]:
    kind = shared.probe_kind(field)
    options = entry.get("options")
    return {
        **entry,
        "field": field,
        "options": None if options is None else [[value, label] for value, label in options.items()],
        "unit_note": shared._unit_note(field, max_power_kw=max_power_kw, kind=kind),
        "mapping": targets.get(field) or "—",
        "force": bool(shared._force_fields({field: None})),
    }


def section(silent: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "intro": shared.INTRO,
        "housesim": shared.HOUSESIM_HINT if shared.looks_like_housesim() else None,
        "silent": shared.SILENT_HINT if silent else None,
        "error": None,
        "limit_warning": None,
        "empty": None,
        "rows": [],
        "actions": ACTIONS,
        "force_label": shared.FORCE_LABEL.replace("``", "`"),
        "force_help": shared.FORCE_HELP.replace("``", "`"),
        "force_warning": shared.force_warning("{fields}"),
        "restore_help": shared.RESTORE_HELP,
        "restore_confirm": shared.RESTORE_CONFIRM,
        "wait": DEFAULT_ROUNDTRIP_WAIT_S,
        "wait_max": shared.MAX_WAIT_S,
    }
    try:
        inputs, targets = _inputs(), shared.mapped_write_targets()
    except (ValueError, OSError) as exc:
        return {**out, "error": f"Adapter/Mapping nicht verfügbar: {exc}"}
    if not inputs:
        return {**out, "empty": shared.NO_FIELDS}
    max_power_kw = shared.max_battery_power_kw()
    if max_power_kw <= 0.0:
        out["limit_warning"] = shared.power_limit_unknown_notice()
    out["rows"] = [_row(field, entry, targets, max_power_kw) for field, entry in inputs.items()]
    return out


# --- action, in the process of its own -----------------------------------------------------


def _checked(field: str, value: Any, entry: dict[str, Any] | None) -> Any:
    """What the input on the page allows; the write itself checks its limits again."""
    if entry is None or "note" in entry:
        raise ValueError(f"{field}: lässt sich nicht testen.")
    if "options" in entry:
        if isinstance(value, bool) or value not in entry["options"]:
            raise ValueError(f"{field}: unbekannter Wert {value!r}.")
        return value
    if type(value) not in (int, float) or not math.isfinite(value) or not entry["min"] <= value <= entry["max"]:
        raise ValueError(f"{field}: Zahl von {entry['min']:g} bis {entry['max']:g} {entry['unit']} erwartet.")
    return float(value)


def run(params: dict[str, Any]) -> dict[str, Any]:
    action, values, wait = params.get("action"), params.get("values"), params.get("wait")
    if action not in ACTIONS:
        raise ValueError(f"Unbekannte Aktion: {action!r}.")
    if type(wait) not in (int, float) or not 0 <= wait <= shared.MAX_WAIT_S:
        raise ValueError(f"Roundtrip-Wartezeit: Zahl von 0 bis {shared.MAX_WAIT_S:g} erwartet.")
    if action == "restore":
        values = {}
    elif not isinstance(values, dict) or not values:
        raise ValueError("Keine Sollwerte zum Schreiben ausgewählt.")
    inputs = _inputs()
    checked = {field: _checked(field, value, inputs.get(field)) for field, value in values.items()}
    result = shared.run_action(action, checked, force=params.get("force") is True, wait_s=float(wait))
    return {"notices": [{"kind": kind, "text": text} for kind, text in shared.result_notices(result)]}
