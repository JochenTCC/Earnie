"""Step dm6.heating_surface: heating-surface power [W/m²] of heat pump systems."""
from __future__ import annotations

import copy

from house_config.heating_surface import (
    add_suggested_heating_surfaces,
    heat_pump_systems_missing_surface,
    suggest_heating_surfaces,
)
from runtime_store.data_model import stamp_data_model
from runtime_store.migration.types import (
    Answers,
    Docs,
    ManualTodo,
    MigrationStep,
    StepResult,
)

STEP_ID = "dm6.heating_surface"

_BASIS_DE = {
    "reference": "Gebäudeklasse {cls} des Hauses",
    "all_houses": "höchste Gebäudeklasse ({cls}) der Häuser, das System ist kein Referenzsystem",
    "default": "Standard-Gebäudeklasse {cls}, kein Haus in der Konfiguration",
}


def detect(docs: Docs) -> bool:
    components = docs.get("components.json")
    return bool(
        heat_pump_systems_missing_surface(components if isinstance(components, dict) else None)
    )


def apply(docs: Docs, answers: Answers) -> StepResult:
    del answers
    out = {k: copy.deepcopy(v) for k, v in docs.items()}
    components = out.get("components.json")
    if not isinstance(components, dict):
        return StepResult(docs=out, changed_files=())
    components_out, added = add_suggested_heating_surfaces(
        components, out.get("house_profiles.json")
    )
    if not added:
        return StepResult(docs=out, changed_files=())
    stamp_data_model(components_out)
    out["components.json"] = components_out
    return StepResult(docs=out, changed_files=("components.json",))


def manual_todos(before: Docs, after: Docs) -> list[ManualTodo]:
    del after
    components = before.get("components.json")
    suggestions = suggest_heating_surfaces(
        components if isinstance(components, dict) else None, before.get("house_profiles.json")
    )
    if not suggestions:
        return []
    lines = "; ".join(
        f"`{s.system_id}`: {s.w_per_m2:g} W/m² ({_BASIS_DE[s.basis].format(cls=s.building_class)})"
        for s in suggestions
    )
    return [
        ManualTodo(
            step_id=STEP_ID,
            text_de=(
                "Wärmepumpe mit COP nach Temperatur: Earnie rechnet den Wärmepumpenstrom jetzt "
                "je Stunde aus Außen- und Vorlauftemperatur. Die Vorlauftemperatur folgt aus "
                "der Heizflächenleistung (W/m² / 3 + 31,7 °C). Eingetragen wurde: "
                + lines
                + ". Richtwerte: Fußbodenheizung 25, Niedertemperatur-Heizkörper 70, "
                "Heizkörper im Altbau 85 W/m². Bitte im Hauskonfigurator (Abschnitt "
                "Heizsystem, „Heizflächenleistung“) prüfen."
            ),
        )
    ]


STEP = MigrationStep(
    id=STEP_ID,
    data_model=6,
    title_de="Heizflächenleistung je Wärmepumpe (COP nach Temperatur)",
    files=("components.json", "house_profiles.json"),
    detect=detect,
    apply=apply,
    manual_todos=manual_todos,
    replay_same_model=True,
)
