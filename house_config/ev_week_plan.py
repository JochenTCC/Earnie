"""Weekly charging plan of an EV in the house profile (Cockpit P4).

The plan is the house profile's ``charging_schedule.weekday`` / ``weekend`` blocks
(``ready_by_hour``, ``daily_rest_soc``, ``car_available_from_hour``). The Cockpit edits them
here: read the raw file, change one day type of one EV, save through
``save_house_profiles_document`` — the same normalization and validation as the house
configurator, and Shadow Mode refuses the write there.

A day type without a block has no daily charging target. At least one day type keeps a
plan, as in the house configurator.
"""
from __future__ import annotations

import copy

DAY_KEYS = ("weekday", "weekend")
DAY_LABELS = {"weekday": "Werktage (Mo–Fr)", "weekend": "Wochenende (Sa–So)"}

# Day plan of a new EV, and of a day type switched on (house configurator and Cockpit).
DEFAULT_DAY_PLANS: dict[str, dict] = {
    "weekday": {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0},
    "weekend": {"car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 30.0},
}


def validate_ready_hour(ready_by_hour: int) -> int:
    """Range of the house configurator widget: whole hour 0–23."""
    hour = int(ready_by_hour)
    if hour != ready_by_hour or not 0 <= hour <= 23:
        raise ValueError(f"Fertig um: ganze Stunde 0–23 erwartet (erhalten: {ready_by_hour}).")
    return hour


def validate_rest_soc(daily_rest_soc: float) -> float:
    """Range of the house configurator widget: rest SoC 0–100 %."""
    soc = float(daily_rest_soc)
    if not 0.0 <= soc <= 100.0:
        raise ValueError(f"Tagesziel: 0–100 % erwartet (erhalten: {daily_rest_soc}).")
    return soc


def validate_day_values(ready_by_hour: int, daily_rest_soc: float) -> tuple[int, float]:
    """Ranges of the house configurator widgets: hour 0–23, rest SoC 0–100 %."""
    return validate_ready_hour(ready_by_hour), validate_rest_soc(daily_rest_soc)


def _profile(raw: dict, profile_id: str) -> dict:
    profiles = raw.get("profiles")
    if not isinstance(profiles, list):
        raise ValueError("house_profiles.json: profiles muss ein Array sein.")
    for item in profiles:
        if isinstance(item, dict) and str(item.get("id", "")).strip() == profile_id:
            return item
    raise KeyError(f"Unbekanntes Hausprofil '{profile_id}'.")


def _ev(profile: dict, ev_id: str) -> dict:
    for item in profile.get("consumers") or []:
        if isinstance(item, dict) and str(item.get("id", "")) == ev_id:
            if item.get("type") != "ev":
                raise ValueError(f"Verbraucher '{ev_id}' ist kein E-Auto.")
            return item
    raise KeyError(f"Unbekanntes E-Auto '{ev_id}' im Hausprofil '{profile.get('id')}'.")


def day_plan(raw: dict, profile_id: str, ev_id: str, day_key: str) -> dict | None:
    """Stored block of one day type, ``None`` when it has no plan."""
    _check_day(day_key)
    sched = _ev(_profile(raw, profile_id), ev_id).get("charging_schedule") or {}
    block = sched.get(day_key)
    return dict(block) if isinstance(block, dict) and block else None


def _check_day(day_key: str) -> None:
    if day_key not in DAY_KEYS:
        raise ValueError(f"Unbekannter Tagtyp '{day_key}' (erwartet: {', '.join(DAY_KEYS)}).")


def with_day_plan(
    raw: dict,
    profile_id: str,
    ev_id: str,
    day_key: str,
    *,
    ready_by_hour: int | None = None,
    daily_rest_soc: float | None = None,
    enabled: bool = True,
) -> dict:
    """Copy of ``raw`` with one day type of one EV changed.

    ``enabled=False`` removes the block (no charging on that day type); refused when the
    other day type has no plan either. Switching a day type on starts from
    ``DEFAULT_DAY_PLANS``; given values replace the stored ones, ``car_available_from_hour``
    stays as stored. A block without daily target keeps none unless ``daily_rest_soc`` is
    given (no daily charging on that day type).
    """
    _check_day(day_key)
    doc = copy.deepcopy(raw)
    ev = _ev(_profile(doc, profile_id), ev_id)
    sched = dict(ev.get("charging_schedule") or {})
    if not enabled:
        other = next(k for k in DAY_KEYS if k != day_key)
        if not sched.get(other):
            raise ValueError(
                "Ladeplan fehlt: Werktage und/oder Wochenende brauchen einen Ladeplan."
            )
        sched.pop(day_key, None)
    else:
        block = dict(sched.get(day_key) or DEFAULT_DAY_PLANS[day_key])
        if ready_by_hour is not None:
            block["ready_by_hour"] = validate_ready_hour(ready_by_hour)
        if daily_rest_soc is not None:
            block["daily_rest_soc"] = validate_rest_soc(daily_rest_soc)
        sched[day_key] = block
    ev["charging_schedule"] = sched
    return doc


def save_day_plan(path: str, profile_id: str, ev_id: str, day_key: str, **change) -> None:
    """Read the house file, change one day type (:func:`with_day_plan`), save it."""
    from house_config.profiles_store import _read_json, save_house_profiles_document

    raw = _read_json(path)
    save_house_profiles_document(path, with_day_plan(raw, profile_id, ev_id, day_key, **change))
