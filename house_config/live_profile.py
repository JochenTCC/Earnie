"""House profiles and the references of the Ist-Szenario, read side, without any UI.

The daemon reads these in every cycle, so nothing here may import ``ui`` or Streamlit
(guard: ``tests/test_daemon_ui_free.py``). ``ui.house_config_io`` and
``ui.house_config_entities_io`` re-export the functions for the pages.

Patch points: code outside ``ui/`` looks the names up in this module, so a test of such a
caller patches ``house_config.live_profile.<name>``; a patch on the re-export only reaches
callers that import it from there.
"""
from __future__ import annotations

import config
from runtime_store import persist_paths
from settings.json_io import read_json_dict


def load_house_profiles() -> dict:
    """Normalized ``house_profiles.json`` of the active config."""
    from house_config.profiles_store import load_house_profiles_document

    return load_house_profiles_document(persist_paths.resolve_house_profiles_json_path())


def live_scenario_settings_or_none() -> dict | None:
    """Settings of the Ist-Szenario; ``None`` when it does not exist (yet).

    A missing live scenario is a real state (onboarding: no scenario file or no
    ``live`` entry yet; the setup checklist names it). Callers that need a scenario
    reference must treat ``None`` as "missing", not as an empty scenario.
    """
    from house_config.scenario_resolution import (
        find_scenario_settings,
        get_live_scenario_id,
    )

    raw_config = read_json_dict(persist_paths.resolve_config_json_path())
    live_id = get_live_scenario_id(raw_config)
    scenarios_path = config.CONFIG.backtesting_scenarios_path
    try:
        return find_scenario_settings(scenarios_path, live_id)
    except ValueError:
        return None


def get_live_scenario_refs() -> dict:
    """Entitäts-Referenzen des Ist-Szenarios aus backtesting_scenarios.json."""
    from house_config.entity_resolution import (
        normalize_battery_ids,
        normalize_pv_system_ids,
    )

    found = live_scenario_settings_or_none()
    settings = dict(found or {})
    if "battery_id" in settings and "battery_ids" not in settings:
        bid = str(settings.pop("battery_id") or "").strip()
        settings["battery_ids"] = [bid] if bid else []
    else:
        settings.pop("battery_id", None)
    battery_ids = normalize_battery_ids(settings)
    return {
        "battery_ids": battery_ids,
        # Compatibility for call sites still reading the primary battery.
        "battery_id": battery_ids[0] if battery_ids else "",
        "pv_system_ids": normalize_pv_system_ids(settings),
        "import_tariff_id": str(settings.get("import_tariff_id", "") or "").strip(),
        "export_tariff_id": str(settings.get("export_tariff_id", "") or "").strip(),
        "house_profile_id": str(settings.get("house_profile_id", "") or "").strip(),
        # True: there is no Ist-Szenario; the empty references above mean "missing".
        "live_scenario_missing": found is None,
    }


def resolve_live_profile_id(house_doc: dict) -> str:
    """House profile id of the Ist-Szenario.

    An empty ``house_profile_id`` means the first profile, the same default the
    daemon uses (``house_config.scenario_resolution._prepare_live_scenario_settings``).
    A ``house_profile_id`` that names no profile in ``house_doc`` returns ``""``:
    the optimizer rejects such a scenario, so callers must report it instead of
    working on another profile. A missing Ist-Szenario returns ``""`` as well
    (there is no reference to default from).
    """
    refs = get_live_scenario_refs()
    if refs.get("live_scenario_missing"):
        return ""
    profile_id = str(refs.get("house_profile_id") or "").strip()
    profiles = house_doc.get("profiles") or {}
    if isinstance(profiles, dict):
        ids = [str(key) for key in profiles if str(key or "").strip()]
    elif isinstance(profiles, list):
        ids = [
            str(p["id"])
            for p in profiles
            if isinstance(p, dict) and str(p.get("id") or "").strip()
        ]
    else:
        ids = []
    if profile_id:
        return profile_id if profile_id in ids else ""
    return ids[0] if ids else ""
