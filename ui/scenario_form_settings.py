"""Scenario settings dict build/normalize for the scenario form.

Split from ``ui.scenario_form_helpers``, which re-exports the public names here.
"""
from __future__ import annotations


def _cleaned_ids(raw_ids: list[str] | None) -> list[str]:
    return [str(item or "").strip() for item in (raw_ids or []) if str(item or "").strip()]


def _scenario_battery_ids(
    battery_ids: list[str] | None, battery_id: str | None
) -> list[str]:
    cleaned_bat = _cleaned_ids(battery_ids)
    if not cleaned_bat and battery_id:
        # Legacy kwarg from older call sites during transition
        legacy = str(battery_id or "").strip()
        if legacy:
            cleaned_bat = [legacy]
    return cleaned_bat


def _add_tariff_setting(
    settings: dict,
    *,
    tariff_key: str,
    tariff_id: str,
    cent_key: str,
    user_cent_kwh: float | None,
) -> None:
    """Tariff id, plus the user's fixed price when the tariff is the user-fixed one."""
    from house_config.tariffs_store import is_user_fixed_tariff_id

    if not tariff_id:
        return
    settings[tariff_key] = tariff_id
    if is_user_fixed_tariff_id(tariff_id) and user_cent_kwh is not None:
        settings[cent_key] = float(user_cent_kwh)


def _add_import_cap_settings(
    settings: dict,
    import_cap_kw: float | None,
    import_cap_margin_kw: float | None,
    import_cap_mode: str | None,
) -> None:
    from house_config.import_cap import IMPORT_CAP_KEY, IMPORT_CAP_MARGIN_KEY, IMPORT_CAP_MODE_KEY

    # Margin and mode fields keep their proposal while the cap is empty; only a set cap stores them.
    if import_cap_kw is None:
        return
    settings[IMPORT_CAP_KEY] = float(import_cap_kw)
    if import_cap_margin_kw is not None:
        settings[IMPORT_CAP_MARGIN_KEY] = float(import_cap_margin_kw)
    if import_cap_mode is not None:
        settings[IMPORT_CAP_MODE_KEY] = str(import_cap_mode)


def build_scenario_settings(
    *,
    battery_ids: list[str] | None = None,
    battery_id: str | None = None,
    pv_system_ids: list[str] | None = None,
    import_tariff_id: str,
    export_tariff_id: str,
    house_profile_id: str,
    use_imported_pv: bool = False,
    user_import_cent_kwh: float | None = None,
    user_export_cent_kwh: float | None = None,
    heating_system_ids: dict[str, str] | None = None,
    import_cap_kw: float | None = None,
    import_cap_margin_kw: float | None = None,
    import_cap_mode: str | None = None,
) -> dict:
    from house_config.tariffs_store import USER_EXPORT_CENT_KEY, USER_IMPORT_CENT_KEY

    settings: dict = {}
    cleaned_bat = _scenario_battery_ids(battery_ids, battery_id)
    if cleaned_bat:
        settings["battery_ids"] = cleaned_bat
    cleaned_pv = _cleaned_ids(pv_system_ids)
    if cleaned_pv:
        settings["pv_system_ids"] = cleaned_pv
    _add_tariff_setting(
        settings,
        tariff_key="import_tariff_id",
        tariff_id=import_tariff_id,
        cent_key=USER_IMPORT_CENT_KEY,
        user_cent_kwh=user_import_cent_kwh,
    )
    _add_tariff_setting(
        settings,
        tariff_key="export_tariff_id",
        tariff_id=export_tariff_id,
        cent_key=USER_EXPORT_CENT_KEY,
        user_cent_kwh=user_export_cent_kwh,
    )
    if house_profile_id:
        settings["house_profile_id"] = house_profile_id
    if use_imported_pv:
        settings["use_imported_pv"] = True
    if heating_system_ids:
        settings["heating_system_ids"] = dict(sorted(heating_system_ids.items()))
    _add_import_cap_settings(settings, import_cap_kw, import_cap_margin_kw, import_cap_mode)
    return settings


def _editor_settings_keys() -> frozenset[str]:
    """Settings keys the scenario form shows and writes (incl. legacy ``battery_id``)."""
    from house_config.import_cap import IMPORT_CAP_KEY, IMPORT_CAP_MARGIN_KEY, IMPORT_CAP_MODE_KEY
    from house_config.tariffs_store import USER_EXPORT_CENT_KEY, USER_IMPORT_CENT_KEY

    return frozenset(
        {
            "battery_ids",
            "battery_id",
            "pv_system_ids",
            "import_tariff_id",
            "export_tariff_id",
            "house_profile_id",
            "use_imported_pv",
            "heating_system_ids",
            USER_IMPORT_CENT_KEY,
            USER_EXPORT_CENT_KEY,
            IMPORT_CAP_KEY,
            IMPORT_CAP_MARGIN_KEY,
            IMPORT_CAP_MODE_KEY,
        }
    )


def hidden_scenario_settings(stored_settings: dict) -> dict:
    """Settings the form does not show (e.g. flat overrides ``pv_kwp``); a save keeps them."""
    managed = _editor_settings_keys()
    return {key: value for key, value in (stored_settings or {}).items() if key not in managed}


def _optional_user_cent(raw_settings: dict, key: str) -> float | None:
    if key not in raw_settings or raw_settings[key] is None:
        return None
    return float(raw_settings[key])


def normalize_scenario_form_snapshot(scenario: dict) -> dict:
    from house_config.entity_resolution import (
        normalize_battery_ids,
        normalize_pv_system_ids,
    )
    from house_config.import_cap import IMPORT_CAP_KEY, IMPORT_CAP_MARGIN_KEY, IMPORT_CAP_MODE_KEY
    from house_config.tariffs_store import USER_EXPORT_CENT_KEY, USER_IMPORT_CENT_KEY

    raw_settings = scenario.get("settings", {}) or {}
    # Tolerate legacy battery_id in on-disk snapshots until migrate runs
    legacy_settings = dict(raw_settings)
    if "battery_id" in legacy_settings and "battery_ids" not in legacy_settings:
        bid = str(legacy_settings.pop("battery_id") or "").strip()
        legacy_settings["battery_ids"] = [bid] if bid else []
    settings = build_scenario_settings(
        battery_ids=normalize_battery_ids(legacy_settings),
        pv_system_ids=normalize_pv_system_ids(legacy_settings),
        import_tariff_id=str(raw_settings.get("import_tariff_id", "") or "").strip(),
        export_tariff_id=str(raw_settings.get("export_tariff_id", "") or "").strip(),
        house_profile_id=str(raw_settings.get("house_profile_id", "") or "").strip(),
        use_imported_pv=bool(raw_settings.get("use_imported_pv")),
        user_import_cent_kwh=_optional_user_cent(raw_settings, USER_IMPORT_CENT_KEY),
        user_export_cent_kwh=_optional_user_cent(raw_settings, USER_EXPORT_CENT_KEY),
        heating_system_ids=raw_settings.get("heating_system_ids") or None,
        import_cap_kw=_optional_user_cent(raw_settings, IMPORT_CAP_KEY),
        import_cap_margin_kw=_optional_user_cent(raw_settings, IMPORT_CAP_MARGIN_KEY),
        import_cap_mode=raw_settings.get(IMPORT_CAP_MODE_KEY),
    )
    # No ``enabled``: the overview row writes it, the form never does (and never sees it
    # as an unsaved edit).
    return {
        "label": str(scenario.get("label", "") or "").strip(),
        "settings": settings,
    }
