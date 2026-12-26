"""Weekly charging plan of an EV in the house profile."""
from __future__ import annotations

import copy

DAY_KEYS = ("weekday", "weekend")
DAY_LABELS = {"weekday": "Werktage (Mo–Fr)", "weekend": "Wochenende (Sa–So)"}

DEFAULT_DAY_PLANS: dict[str, dict] = {
    "weekday": {"car_available_from_hour": 18, "ready_by_hour": 7, "daily_rest_soc": 40.0},
    "weekend": {"car_available_from_hour": 20, "ready_by_hour": 9, "daily_rest_soc": 30.0},
}


def validate_ready_hour(ready_by_hour: int) -> int:
    """The hour (whole, 0–23); anything else raises."""
    hour = int(ready_by_hour)
    if hour != ready_by_hour or not 0 <= hour <= 23:
        raise ValueError(f"Fertig um: ganze Stunde 0–23 erwartet (erhalten: {ready_by_hour}).")
    return hour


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
    enabled: bool = True,
    restore: dict | None = None,
) -> dict:
    """Copy of ``raw`` with one day type of one EV changed; removing the last plan raises."""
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
        block = dict(sched.get(day_key) or restore or DEFAULT_DAY_PLANS[day_key])
        if ready_by_hour is not None:
            block["ready_by_hour"] = validate_ready_hour(ready_by_hour)
        sched[day_key] = block
    ev["charging_schedule"] = sched
    return doc


def save_day_plan(path: str, profile_id: str, ev_id: str, day_key: str, **change) -> None:
    """Read the house file, change one day type (:func:`with_day_plan`), save it."""
    from house_config.profiles_store import _read_json, save_house_profiles_document

    raw = _read_json(path)
    save_house_profiles_document(path, with_day_plan(raw, profile_id, ev_id, day_key, **change))
