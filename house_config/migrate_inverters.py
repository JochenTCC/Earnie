"""Structural migrate: batteries[].kind → inverters[] (2.7.l).

New inverters get no ``efficiency``: the follow-up conversion migrate sets η_inv and
splits the lumped ``battery_efficiency`` in one go. Setting η_inv here would hide that
step and apply η_inv twice on the storage path.
"""
from __future__ import annotations

from house_config.inverter import needs_inverter_migration
from runtime_store.data_model import stamp_data_model


def migrate_components_inverters(doc: dict) -> tuple[dict, bool]:
    """Return (new_doc, changed). Idempotent when already migrated."""
    if _already_migrated(doc):
        return doc, False

    out = dict(doc)
    batteries = list(out.get("batteries") or [])
    pv_systems = list(out.get("pv_systems") or [])
    inverters: list[dict] = []
    if isinstance(out.get("inverters"), list):
        inverters = [dict(i) for i in out["inverters"] if isinstance(i, dict)]

    existing_ids = {
        str(i.get("id") or "").strip()
        for i in inverters
        if str(i.get("id") or "").strip()
    }
    main_id = "wr_main"
    _ensure_main_inverter(inverters, existing_ids, main_id)

    new_batteries = [
        _migrate_battery(bat, inverters, existing_ids, main_id)
        for bat in batteries
        if isinstance(bat, dict)
    ]
    new_pv = [_migrate_pv_system(pv, main_id) for pv in pv_systems if isinstance(pv, dict)]

    out["inverters"] = inverters
    out["batteries"] = new_batteries
    out["pv_systems"] = new_pv
    stamp_data_model(out)
    return out, True


def _already_migrated(doc: dict) -> bool:
    """True when ``inverters[]`` exists and no battery still carries ``kind``."""
    if needs_inverter_migration(doc) or not isinstance(doc.get("inverters"), list):
        return False
    return not any(
        isinstance(b, dict) and "kind" in b for b in (doc.get("batteries") or [])
    )


def _ensure_main_inverter(
    inverters: list[dict], existing_ids: set[str], main_id: str
) -> None:
    if main_id in existing_ids:
        return
    inverters.append(
        {
            "id": main_id,
            "label": "Haupt-Wechselrichter",
            "type": "hybrid",
            "ac_connection": "grid_tied",
            "control": "full",
            "ehal_bindings": {},
        }
    )
    existing_ids.add(main_id)


def _migrate_pv_system(pv: dict, main_id: str) -> dict:
    pv_out = dict(pv)
    if not str(pv_out.get("inverter_id") or "").strip():
        pv_out["inverter_id"] = main_id
    return pv_out


def _migrate_battery(
    bat: dict, inverters: list[dict], existing_ids: set[str], main_id: str
) -> dict:
    """Drop ``kind`` and assign ``inverter_id`` (adds an island inverter for isolated)."""
    bat_out = dict(bat)
    kind = str(bat_out.pop("kind", "") or "battery_inverter").strip().lower()
    bat_id = str(bat_out.get("id") or "").strip()
    bat_type = str(bat_out.get("type") or "house").strip().lower()
    backing = str(bat_out.get("backing") or "").strip().lower()
    if bat_type == "powerstation" and backing == "virtual":
        bat_out.pop("inverter_id", None)
        return bat_out
    if kind == "isolated":
        island_id = f"wr_{bat_id}" if bat_id else f"wr_island_{len(inverters)}"
        if island_id not in existing_ids:
            inverters.append(
                {
                    "id": island_id,
                    "label": f"Powerstation-WR {bat_out.get('label') or bat_id}",
                    "type": "hybrid",
                    "ac_connection": "island",
                    "control": "full",
                    "owned_by": bat_id,
                    "ehal_bindings": {},
                }
            )
            existing_ids.add(island_id)
        bat_out["inverter_id"] = island_id
    else:
        bat_out["inverter_id"] = str(bat_out.get("inverter_id") or main_id)
    return bat_out
