"""*Eigener Arbeitspreis* of a house profile = user grid area ``user_<profile_id>``."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OWN_AREA = "__own__"
OWN_BASE_KEY = "own_base_cent_kwh"


def own_area_id(profile_id: str) -> str:
    from house_config.tared_tariffs import user_grid_area_id

    return user_grid_area_id(profile_id)


def own_area_label(profile_label: str) -> str:
    return f"Eigener Arbeitspreis – {profile_label}"


def form_area_value(netznutzung: dict[str, Any], profile_id: str) -> str | None:
    """Select value of the grid area for a stored profile."""
    area_id = netznutzung.get("area_id")
    if profile_id and area_id == own_area_id(profile_id):
        return OWN_AREA
    return area_id


def own_base_cent_kwh(catalog: dict[str, Any], profile_id: str) -> float | None:
    """Own price [ct/kWh] of a profile; ``None`` without an own area."""
    area = catalog["areas"].get(own_area_id(profile_id)) if profile_id else None
    if area is None:
        return None
    return float(area["base_cent_kwh"]["unmetered_power"])


def stored_own_grid_fee(netznutzung: dict[str, Any], *, profile_id: str) -> dict[str, Any]:
    """``netznutzung`` as ``persist_own_grid_fee`` stores it, without writing the user area."""
    out = {key: value for key, value in netznutzung.items() if key != OWN_BASE_KEY}
    if netznutzung.get("area_id") == OWN_AREA:
        out["area_id"] = own_area_id(profile_id)
    return out


def _stored_user_area(user_path: str, area_id: str) -> dict[str, Any]:
    path = Path(user_path)
    if not path.is_file():
        return {}
    areas = json.loads(path.read_text(encoding="utf-8")).get("areas") or []
    return next((area for area in areas if area.get("id") == area_id), {})


def persist_own_grid_fee(
    netznutzung: dict[str, Any],
    *,
    profile_id: str,
    profile_label: str,
    land: str | None,
    grid_fees_path: str | None = None,
) -> dict[str, Any]:
    """Netznutzung to store; the user area of an *Eigener Arbeitspreis* is written first."""
    out = {key: value for key, value in netznutzung.items() if key != OWN_BASE_KEY}
    if netznutzung.get("area_id") != OWN_AREA:
        return out
    base = netznutzung.get(OWN_BASE_KEY)
    if base is None:
        raise ValueError("Eigener Arbeitspreis (Netznutzung) fehlt.")
    from runtime_store.shadow.mode import is_shadow_config_readonly

    if is_shadow_config_readonly():
        raise ValueError("Shadow Mode: Konfiguration schreibgeschützt (user_grid_fees.json).")
    from house_config.tared_tariffs import flat_user_grid_area, save_user_grid_area
    from runtime_store.persist_paths import resolve_grid_fees_json_path, user_grid_fees_path_for

    area_id = own_area_id(profile_id)
    flat = flat_user_grid_area(
        area_id, float(base), label=own_area_label(profile_label), land=land
    )
    user_path = user_grid_fees_path_for(grid_fees_path or resolve_grid_fees_json_path())
    save_user_grid_area(user_path, {**_stored_user_area(user_path, area_id), **flat})
    out["area_id"] = area_id
    return out
