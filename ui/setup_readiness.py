"""Laufzeitprüfung: Greenfield-Onboarding und Freischaltung von Backtesting."""
from __future__ import annotations

import json
from pathlib import Path

from runtime_store.persist_paths import (
    resolve_backtesting_scenarios_json_path,
    resolve_components_json_path,
    resolve_config_json_path,
    resolve_house_profiles_json_path,
    resolve_tariffs_json_path,
)


def _read_json_document(path: str) -> dict:
    """A missing file is empty; a broken one is an error (it must not read as "not set up")."""
    target = Path(path)
    if not target.is_file():
        return {}
    for encoding in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            payload = json.loads(target.read_text(encoding=encoding))
        except UnicodeDecodeError:
            continue
        except json.JSONDecodeError as exc:
            raise ValueError(f"Datei '{path}' ist kein gültiges JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise ValueError(f"Datei '{path}' enthält kein JSON-Objekt.")
        return payload
    raise ValueError(f"Datei '{path}' ist weder UTF-8 noch cp1252 lesbar.")


def _consumer_has_live_wiring(consumer: dict) -> bool:
    """True when a profile consumer is wired for live control (legacy or EHAL)."""
    if consumer.get("loxone_inputs") or consumer.get("loxone_outputs"):
        return True
    charging = consumer.get("charging_schedule")
    if isinstance(charging, dict) and isinstance(charging.get("loxone"), dict):
        if charging["loxone"]:
            return True
    thermal = consumer.get("thermal_control")
    if isinstance(thermal, dict) and isinstance(thermal.get("loxone"), dict):
        if thermal["loxone"]:
            return True
    bindings = consumer.get("ehal_bindings")
    # Keys are activation keys: a field with an empty address is activated too (Binding P5).
    if isinstance(bindings, dict) and any(str(k).strip() for k in bindings):
        return True
    return False


def _house_profile_has_live_loxone_consumers(profiles_doc: dict) -> bool:
    """Post-migration 2.0 / Binding P5: live consumers in house_profiles."""
    for _profile_id, profile in _iter_profiles_from_doc(profiles_doc):
        consumers = profile.get("consumers", [])
        if not isinstance(consumers, list):
            continue
        for consumer in consumers:
            if isinstance(consumer, dict) and _consumer_has_live_wiring(consumer):
                return True
    return False

def needs_planning_onboarding_from_profiles(profiles_doc: dict | None = None) -> bool:
    """True nach Minimal-Bootstrap (keine Live-Verbraucher im Hausprofil)."""
    if profiles_doc is None:
        return True
    return not _house_profile_has_live_loxone_consumers(profiles_doc)


def needs_planning_onboarding() -> bool:
    """True nach Minimal-Bootstrap (keine Live-Verbraucher im Hausprofil)."""
    profiles_doc = _read_json_document(resolve_house_profiles_json_path())
    return needs_planning_onboarding_from_profiles(profiles_doc)

def _iter_profiles_from_doc(doc: dict):
    profiles = doc.get("profiles", [])
    if isinstance(profiles, dict):
        for profile_id, profile in profiles.items():
            if isinstance(profile, dict):
                yield str(profile_id).strip(), profile
        return
    if isinstance(profiles, list):
        for profile in profiles:
            if isinstance(profile, dict):
                yield str(profile.get("id", "")).strip(), profile


def _has_house_profile_in_doc(doc: dict) -> bool:
    for profile_id, _profile in _iter_profiles_from_doc(doc):
        if profile_id:
            return True
    return False


def has_house_profile() -> bool:
    """At least one house profile exists (the setup assistant is the start page until then)."""
    return _has_house_profile_in_doc(_read_json_document(resolve_house_profiles_json_path()))


def _default_house_profile_id_from_doc(doc: dict) -> str:
    """Erstes Hausprofil — Default für Runtime-Szenario."""
    for profile_id, _profile in _iter_profiles_from_doc(doc):
        if profile_id:
            return profile_id
    return ""


def _tariff_id_maps_from_doc(tariffs_doc: dict) -> tuple[set[str], set[str]]:
    import_map = {
        str(item.get("id", "")).strip()
        for item in tariffs_doc.get("import_tariffs", [])
        if isinstance(item, dict) and item.get("id")
    }
    export_map = {
        str(item.get("id", "")).strip()
        for item in tariffs_doc.get("export_tariffs", [])
        if isinstance(item, dict) and item.get("id")
    }
    return import_map, export_map


def missing_house_config_items_for(
    raw: dict,
    *,
    components_path: str,
    house_profiles_path: str,
) -> list[str]:
    """Fehlende Schritte im Hauskonfigurator: ein Hausprofil.

    PV und Batterie sind optional — ein Haus ohne Batterie ist eine gültige Anlage
    (``components_path`` bleibt für die gleiche Signatur der ``*_for``-Prüfungen).
    """
    profiles_doc = _read_json_document(house_profiles_path)
    if not needs_planning_onboarding_from_profiles(profiles_doc):
        return []

    missing: list[str] = []
    if not _has_house_profile_in_doc(profiles_doc):
        missing.append("Hausprofil anlegen (Einrichtung oder Hauskonfigurator → Hausprofil)")
    return missing


def _user_fixed_cent_ok(value, *, require_positive: bool) -> bool:
    try:
        if value is None:
            return False
        num = float(value)
        return num > 0.0 if require_positive else num >= 0.0
    except (TypeError, ValueError):
        return False


def _missing_live_battery_items(live_settings: dict, components_path: str) -> list[str]:
    from house_config.entity_resolution import normalize_battery_ids

    settings = dict(live_settings)
    if "battery_id" in settings and "battery_ids" not in settings:
        bid = str(settings.pop("battery_id") or "").strip()
        settings["battery_ids"] = [bid] if bid else []
    else:
        settings.pop("battery_id", None)
    battery_ids = normalize_battery_ids(settings)
    components_doc = _read_json_document(components_path)
    batteries = {
        str(item.get("id", "")).strip()
        for item in components_doc.get("batteries", [])
        if isinstance(item, dict) and item.get("id")
    }
    # No battery is a valid plant; only a reference to a missing one is an error.
    if any(bat_id not in batteries for bat_id in battery_ids):
        return ["Batterie für Ist-Szenario wählen (Echtzeit-Umgebung)"]
    return []


def _missing_live_tariff_items(live_settings: dict, tariffs_path: str) -> list[str]:
    import_id = str(live_settings.get("import_tariff_id", "") or "").strip()
    export_id = str(live_settings.get("export_tariff_id", "") or "").strip()
    tariffs_doc = _read_json_document(tariffs_path)
    import_map, export_map = _tariff_id_maps_from_doc(tariffs_doc)
    from runtime_store.persist_paths import user_tariffs_path_for

    user_import, user_export = _tariff_id_maps_from_doc(
        _read_json_document(user_tariffs_path_for(tariffs_path))
    )
    import_map |= user_import
    export_map |= user_export
    from house_config.tariffs_store import (
        USER_EXPORT_CENT_KEY,
        USER_IMPORT_CENT_KEY,
        is_user_fixed_tariff_id,
    )

    missing: list[str] = []
    if not import_id:
        missing.append("Bezugstarif wählen (Echtzeit-Umgebung)")
    elif is_user_fixed_tariff_id(import_id):
        if not _user_fixed_cent_ok(
            live_settings.get(USER_IMPORT_CENT_KEY), require_positive=True
        ):
            missing.append("Eigenen Bezugspreis (Cent/kWh) eingeben (Echtzeit-Umgebung)")
    elif import_id not in import_map:
        missing.append("Bezugstarif wählen (Echtzeit-Umgebung)")
    if not export_id:
        missing.append("Einspeisetarif wählen (Echtzeit-Umgebung)")
    elif is_user_fixed_tariff_id(export_id):
        if not _user_fixed_cent_ok(
            live_settings.get(USER_EXPORT_CENT_KEY), require_positive=False
        ):
            missing.append(
                "Eigene Einspeisevergütung (Cent/kWh) eingeben (Echtzeit-Umgebung)"
            )
    elif export_id not in export_map:
        missing.append("Einspeisetarif wählen (Echtzeit-Umgebung)")
    return missing


def _missing_live_profile_items(live_settings: dict, profiles_doc: dict) -> list[str]:
    profile_id = str(live_settings.get("house_profile_id", "") or "").strip()
    if not profile_id:
        profile_id = _default_house_profile_id_from_doc(profiles_doc)
    if not profile_id:
        return ["Hausprofil zuordnen (Echtzeit-Umgebung)"]
    for candidate_id, profile in _iter_profiles_from_doc(profiles_doc):
        if candidate_id != profile_id:
            continue
        netznutzung = profile.get("netznutzung")
        if not isinstance(netznutzung, dict) or not netznutzung.get("area_id"):
            # Data model 5: the grid area is required (catalog area or own price).
            return ["Netzbereich (Netznutzung) im Hausprofil wählen"]
        return []
    # The live scenario points to a profile that no longer exists.
    return ["Hausprofil zuordnen (Echtzeit-Umgebung)"]


def missing_runtime_scenario_items_for(
    raw: dict,
    *,
    components_path: str,
    tariffs_path: str,
    house_profiles_path: str,
    backtesting_scenarios_path: str | None = None,
) -> list[str]:
    """Fehlende Schritte für Ist-Szenario und Echtzeit-Umgebung."""
    profiles_doc = _read_json_document(house_profiles_path)
    if not needs_planning_onboarding_from_profiles(profiles_doc):
        return []

    from house_config.scenario_resolution import (
        get_live_scenario_id,
        find_scenario_settings,
    )

    missing: list[str] = []
    scenarios_path = backtesting_scenarios_path or resolve_backtesting_scenarios_json_path()
    live_id = get_live_scenario_id(raw)
    try:
        live_settings = find_scenario_settings(scenarios_path, live_id)
    except ValueError:
        missing.append(
            f"Ist-Szenario '{live_id}' anlegen (Szenarienkonfigurator → Szenarien)"
        )
        return missing

    missing.extend(_missing_live_battery_items(live_settings, components_path))
    missing.extend(_missing_live_tariff_items(live_settings, tariffs_path))
    missing.extend(_missing_live_profile_items(live_settings, profiles_doc))
    return missing


def missing_planning_setup_items_for(
    raw: dict,
    *,
    components_path: str,
    tariffs_path: str,
    house_profiles_path: str,
    backtesting_scenarios_path: str | None = None,
) -> list[str]:
    """Fehlende Schritte bis Szenario-Explorer freigeschaltet werden kann."""
    return missing_house_config_items_for(
        raw,
        components_path=components_path,
        house_profiles_path=house_profiles_path,
    ) + missing_runtime_scenario_items_for(
        raw,
        components_path=components_path,
        tariffs_path=tariffs_path,
        house_profiles_path=house_profiles_path,
        backtesting_scenarios_path=backtesting_scenarios_path,
    )


def is_planning_ready_for(
    raw: dict,
    *,
    components_path: str,
    tariffs_path: str,
    house_profiles_path: str,
    backtesting_scenarios_path: str | None = None,
) -> bool:
    """Alle Mindestanforderungen für Szenario-Explorer erfüllt (explizite Pfade)."""
    profiles_doc = _read_json_document(house_profiles_path)
    if not needs_planning_onboarding_from_profiles(profiles_doc):
        return True
    return not missing_planning_setup_items_for(
        raw,
        components_path=components_path,
        tariffs_path=tariffs_path,
        house_profiles_path=house_profiles_path,
        backtesting_scenarios_path=backtesting_scenarios_path,
    )


def missing_house_config_items() -> list[str]:
    """Fehlende Schritte im Hauskonfigurator (Hausprofil; PV und Batterie optional)."""
    return missing_house_config_items_for(
        _read_json_document(resolve_config_json_path()),
        components_path=resolve_components_json_path(),
        house_profiles_path=resolve_house_profiles_json_path(),
    )


def missing_runtime_scenario_items() -> list[str]:
    """Fehlende Schritte in Echtzeit-Umgebung / Ist-Szenario."""
    return missing_runtime_scenario_items_for(
        _read_json_document(resolve_config_json_path()),
        components_path=resolve_components_json_path(),
        tariffs_path=resolve_tariffs_json_path(),
        house_profiles_path=resolve_house_profiles_json_path(),
    )


def missing_planning_setup_items() -> list[str]:
    """Fehlende Schritte bis Backtesting freigeschaltet werden kann."""
    return missing_planning_setup_items_for(
        _read_json_document(resolve_config_json_path()),
        components_path=resolve_components_json_path(),
        tariffs_path=resolve_tariffs_json_path(),
        house_profiles_path=resolve_house_profiles_json_path(),
    )


def is_house_config_ready() -> bool:
    """Mindestens ein Hausprofil vorhanden (PV und Haus Wärme optional)."""
    if not needs_planning_onboarding():
        return True
    return not missing_house_config_items()


def is_runtime_scenario_ready() -> bool:
    """Runtime-Szenario vollständig (Tarife, Hausprofil; Batterie optional)."""
    if not needs_planning_onboarding():
        return True
    return not missing_runtime_scenario_items()


def is_live_configuration_complete() -> bool:
    """Ist-Szenario vollständig (Entitäts-Referenzen im Szenarienkonfigurator)."""
    return is_runtime_scenario_ready()


def is_planning_ready() -> bool:
    """Alle Mindestanforderungen für Backtesting erfüllt."""
    if not needs_planning_onboarding():
        return True
    return is_house_config_ready() and is_runtime_scenario_ready()


def is_setup_navigation_restricted() -> bool:
    """Nur eingeschränkte Konfigurationsseiten anzeigen."""
    return needs_planning_onboarding() and not is_planning_ready()


def is_betrieb_unlocked() -> bool:
    """Cockpit und Manuelle Geräte — erst nach vollständiger Loxone-Merker-Konfiguration."""
    if not needs_planning_onboarding():
        return True
    return _loxone_markers_complete()

# Plant PV is retired — live PV is ``inv.*.sens_inv_power_pv`` (activation keys).
# ESS kinds of the primary battery follow ``required_kinds_for_battery`` (its ``control``).
_REQUIRED_PLANT_LIVE_FIELDS = ("sens_grid_power_active",)


def _resolve_required_live_binding(
    field: str,
    *,
    house: dict,
    raw: dict,
) -> str:
    """Plant field via plant bindings."""
    from house_config.ehal_bindings import resolve_plant_binding

    return str(resolve_plant_binding(house, field, raw) or "").strip()


def _required_primary_battery_bindings_present(components: dict) -> bool:
    """True when the primary house battery resolves every Loxone-required ESS kind.

    Same rule as the signal list (``required_kinds_for_battery``): the kinds depend on
    ``batteries[].control`` and the grid-tied bus, e.g. ``set_ess_mode`` only with
    ``control: full`` (2.7.m: entity-scoped ``ess.{id}.*`` of the primary battery).
    """
    from ehal.required_signals import grid_tied_house_battery_ids, required_kinds_for_battery
    from house_config.battery_control import control_from_battery_params
    from house_config.ess_bindings import primary_battery, resolve_battery_ess_binding
    from runtime_store.ehal_setup import BACKEND_LOXONE

    batteries = [b for b in components.get("batteries") or [] if isinstance(b, dict)]
    battery = primary_battery(batteries)
    if not battery:
        return False
    bid = str(battery.get("id") or "").strip()
    grid_tied = bid in grid_tied_house_battery_ids(batteries, components.get("inverters"))
    kinds = required_kinds_for_battery(
        control_from_battery_params(battery),
        backend=BACKEND_LOXONE,
        grid_tied_house=grid_tied,
    )
    return all(str(resolve_battery_ess_binding(battery, kind) or "").strip() for kind in kinds)


def _required_inv_pv_activations_present(components: dict) -> bool:
    """True when every inverter with attached PV has ``sens_inv_power_pv`` activated."""
    from ehal.required_signals import (
        inverter_has_attached_pv,
        missing_required_keys,
        required_binding_keys,
    )
    from house_config.inverter import DEFAULT_INVERTER_CONTROL

    pv_systems = list(components.get("pv_systems") or [])
    for inv in components.get("inverters") or []:
        if not isinstance(inv, dict):
            continue
        iid = str(inv.get("id") or "").strip()
        if not iid or not inverter_has_attached_pv(iid, pv_systems):
            continue
        control = str(inv.get("control") or DEFAULT_INVERTER_CONTROL).strip().lower()
        keys = required_binding_keys(
            component_kind="inverter",
            entity_id=iid,
            control=control,
            has_attached_pv=True,
        )
        if missing_required_keys(inv.get("ehal_bindings"), keys):
            return False
    return True


def _required_plant_live_bindings_present() -> bool:
    """True when required plant telemetry + primary ESS setpoints resolve.

    ESS SoC/setpoints come from ``batteries[].ehal_bindings`` via
    ``resolve_primary_ess_binding`` (2.7.m); plant telemetry via
    ``resolve_plant_binding``. Live PV uses inverter activation keys
    (``inv.*.sens_inv_power_pv``), not retired plant ``sens_pv_production_active``.
    """
    raw = _read_json_document(resolve_config_json_path())
    house = _read_json_document(resolve_house_profiles_json_path())
    components = _read_json_document(resolve_components_json_path())
    for field in _REQUIRED_PLANT_LIVE_FIELDS:
        if not _resolve_required_live_binding(field, house=house, raw=raw):
            return False
    if not _required_primary_battery_bindings_present(components):
        return False
    return _required_inv_pv_activations_present(components)


def _loxone_markers_complete() -> bool:
    """Hub credentials plus required plant live bindings (or HA/OpenEMS hub ready)."""
    from runtime_store.ehal_setup import (
        BACKEND_HA,
        BACKEND_OPENEMS,
        active_ehal_backend,
        hub_credentials_configured,
    )

    if not hub_credentials_configured():
        return False
    backend = active_ehal_backend()
    if backend in (BACKEND_HA, BACKEND_OPENEMS):
        return True
    return _required_plant_live_bindings_present()


def is_scenario_editor_unlocked() -> bool:
    """Szenarienkonfigurator nach vollständigem Hauskonfigurator-Schritt (Profil + Batterie)."""
    if not needs_planning_onboarding():
        return True
    return is_house_config_ready()


def is_sb_configured() -> bool:
    """Smarthome-Backend page: a hub is selected and has usable connection settings."""
    from runtime_store.ehal_setup import hub_credentials_configured

    return hub_credentials_configured()


def needs_sb_setup() -> bool:
    """True while the Smarthome-Backend page must still be shown/selected."""
    return not is_sb_configured()


def standby_backup_readiness_messages(
    components_doc: dict | None = None,
    house_doc: dict | None = None,
) -> list[str]:
    """German operator warnings for physical standby_backup without Quellenwahl."""
    components = components_doc or _read_json_document(resolve_components_json_path())
    _ = house_doc  # API compat; plant-flat Quellenwahl no longer consulted
    batteries = components.get("batteries")
    if not isinstance(batteries, list):
        return []
    messages: list[str] = []
    for bat in batteries:
        message = _standby_backup_message(bat)
        if message is not None:
            messages.append(message)
    return messages


def _standby_backup_message(bat: object) -> str | None:
    """Warning for one standby_backup powerstation; None when it needs none."""
    from house_config.powerstation import (
        BACKING_PHYSICAL,
        ROLE_STANDBY_BACKUP,
        is_powerstation,
    )
    from ehal.ess_fields import binding_address, ess_field

    if not isinstance(bat, dict) or not is_powerstation(bat):
        return None
    if str(bat.get("role") or "") != ROLE_STANDBY_BACKUP:
        return None
    bid = str(bat.get("id") or "").strip() or "?"
    if str(bat.get("backing") or "") != BACKING_PHYSICAL:
        return (
            f"Powerstation „{bid}“: Standby-Backup ist nur mit Backing „Physisch“ aktiv "
            "(virtuell wird übersprungen)."
        )
    bindings = bat.get("ehal_bindings")
    addr = ""
    if isinstance(bindings, dict):
        addr = binding_address(bindings, bid, "set_ess_source_select")
    if addr:
        return None
    return (
        f"Powerstation „{bid}“ (Standby-Backup): Mapping für "
        f"`{ess_field(bid, 'set_ess_source_select')}` / Quellenwahl fehlt — "
        "Funktion nicht verfügbar."
    )