"""Shared fixtures of the setup assistant tests: an empty config folder and complete answers."""
from __future__ import annotations

import copy
import shutil
from pathlib import Path

import pytest

from setup_assistant.answers import empty_answers

SHARE_CONFIG = Path(__file__).resolve().parents[1] / "share" / "config"

# Grid area of the shipped catalog for Vorarlberg (AT region 8).
GRID_AREA = "AT-VBG"
IMPORT_TARIFF = "awattar_at"
EXPORT_TARIFF = "dynamic_epex"


def empty_config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A config folder as after the greenfield bootstrap, bound through the EARNIE_* paths."""
    config_dir = tmp_path / "config"
    config_dir.mkdir(parents=True)
    for target, template in (
        ("config.json", "config.minimal.json"),
        ("house_profiles.json", "house_profiles.minimal.json"),
        ("components.json", "components.minimal.json"),
        ("backtesting_scenarios.json", "backtesting_scenarios.minimal.json"),
        ("tariffs.json", "tariffs.json"),
        ("grid_fees.json", "grid_fees.json"),
    ):
        shutil.copyfile(SHARE_CONFIG / template, config_dir / target)
    monkeypatch.chdir(tmp_path)
    for env, name in (
        ("EARNIE_CONFIG_PATH", "config.json"),
        ("EARNIE_HOUSE_PROFILES_PATH", "house_profiles.json"),
        ("EARNIE_COMPONENTS_PATH", "components.json"),
        ("EARNIE_BACKTESTING_SCENARIOS_PATH", "backtesting_scenarios.json"),
        ("EARNIE_TARIFFS_PATH", "tariffs.json"),
        ("EARNIE_GRID_FEES_PATH", "grid_fees.json"),
    ):
        monkeypatch.setenv(env, str(config_dir / name))
    from house_config.components_store import clear_components_doc_cache
    from house_config.profiles_store import clear_house_profiles_doc_cache

    clear_components_doc_cache()
    clear_house_profiles_doc_cache()
    return config_dir


def complete_answers(
    *,
    pv: bool = True,
    battery: bool = True,
    appliances: bool = False,
    ev: bool = False,
    heating: bool = False,
) -> dict:
    answers = empty_answers()
    answers["haus"].update(
        land="AT",
        place_query="Dornbirn",
        place_label="Dornbirn, Politischer Bezirk Dornbirn, Vorarlberg",
        latitude=47.41427,
        longitude=9.74195,
        region="8",
        timezone_name="Europe/Vienna",
        grid_area_id=GRID_AREA,
    )
    answers["haushalt"].update(persons=3, annual_kwh=None, at_home="partly" if appliances else None)
    if appliances:
        answers["geraete"].update(
            washing_machine="yes",
            washing_machine_class="C",
            dryer="no",
            dishwasher="yes",
            dishwasher_class="unknown",
            dishwasher_age="up_to_10_years",
        )
    if ev:
        answers["eauto"].update(
            has_ev="yes",
            size="compact",
            km_workday=40.0,
            km_weekend=20.0,
            leaves_hour=7,
            back_hour=17,
            connection="wallbox_11",
        )
    else:
        answers["eauto"].update(has_ev="no")
    if heating:
        answers["heizung"].update(
            heat_source="heat_pump_luft", living_area_m2=140.0, building_age="existing"
        )
    else:
        answers["heizung"].update(heat_source="none")
    answers["pv_batterie"].update(
        has_pv="yes" if pv else "no",
        kwp=8.2 if pv else None,
        direction="SW" if pv else None,
        pitch="normal" if pv else None,
        tilt_deg=None,
        has_battery="yes" if battery else "no",
        capacity_kwh=10.0 if battery else None,
    )
    answers["strom"].update(
        import_tariff_id=IMPORT_TARIFF,
        import_cent_kwh=None,
        export_tariff_id=EXPORT_TARIFF if pv else None,
        export_cent_kwh=None,
    )
    return copy.deepcopy(answers)


TARIFF_LABELS = {
    ("import", IMPORT_TARIFF): "aWATTar — HOURLY",
    ("export", EXPORT_TARIFF): "aWATTar — SUNNY SPOT",
    # dynamic tariffs of the type defaults (comparison „mit dynamischem Tarif“)
    ("import", "de_tibber_tibber_dynamic"): "Tibber — Tibber Dynamic",
    (
        "import",
        "ch_ekz_elektrizitaetswerke_des_kantons_zuerich_dynamischer_tarif",
    ): "EKZ — Dynamischer Tarif",
}
GRID_AREA_LABELS = {GRID_AREA: "Vorarlberg"}
DYNAMIC_IMPORT_IDS = frozenset({IMPORT_TARIFF})
