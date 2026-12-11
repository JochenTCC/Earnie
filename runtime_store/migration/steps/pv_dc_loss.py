"""Step dm6.pv_dc_loss — explicit DC losses per PV system (SUSI P3b).

Detect-based in-model step: the PV model of 2.9 reduces the STC power by the module
temperature and by ``pv_systems[].dc_loss_fraction`` (soiling, mismatch, DC cabling, ageing).
Every PV system without the field gets the default 0.10 written explicitly, so the value the
plant computes with is visible in the pack and can be changed in the Hauskonfigurator.
"""
from __future__ import annotations

import copy

from house_config.pv_losses import (
    DEFAULT_PV_DC_LOSS_FRACTION,
    add_default_pv_dc_loss,
    pv_systems_missing_dc_loss,
)
from runtime_store.data_model import stamp_data_model
from runtime_store.migration.types import (
    Answers,
    Docs,
    ManualTodo,
    MigrationStep,
    StepResult,
)

STEP_ID = "dm6.pv_dc_loss"


def detect(docs: Docs) -> bool:
    components = docs.get("components.json")
    return bool(pv_systems_missing_dc_loss(components if isinstance(components, dict) else None))


def apply(docs: Docs, answers: Answers) -> StepResult:
    del answers
    out = {k: copy.deepcopy(v) for k, v in docs.items()}
    components = out.get("components.json")
    if not isinstance(components, dict):
        return StepResult(docs=out, changed_files=())
    components_out, added = add_default_pv_dc_loss(components)
    if not added:
        return StepResult(docs=out, changed_files=())
    stamp_data_model(components_out)
    out["components.json"] = components_out
    return StepResult(docs=out, changed_files=("components.json",))


def manual_todos(before: Docs, after: Docs) -> list[ManualTodo]:
    del after
    components = before.get("components.json")
    added = pv_systems_missing_dc_loss(components if isinstance(components, dict) else None)
    if not added:
        return []
    percent = f"{DEFAULT_PV_DC_LOSS_FRACTION * 100:.0f}"
    return [
        ManualTodo(
            step_id=STEP_ID,
            text_de=(
                "PV-Modell mit Modultemperatur und DC-Verlusten: Earnie rechnet die "
                "Open-Meteo-Einstrahlung jetzt mit der Modultemperatur und einem "
                f"DC-Verlust je PV-Anlage um. Eingetragen wurden {percent} % für "
                + ", ".join(f"`{pv_id}`" for pv_id in added)
                + ". Der modellierte PV-Ertrag (Szenarien-Explorer, Jahresmodell, "
                "Open-Meteo-Prognose) sinkt dadurch um rund 15–20 %. Wer den echten "
                "Ertrag seiner Anlage kennt, passt den Wert im Hauskonfigurator unter "
                "„PV-Anlagen“ an."
            ),
        )
    ]


STEP = MigrationStep(
    id=STEP_ID,
    data_model=6,
    title_de="DC-Verluste je PV-Anlage (PV-Temperaturmodell)",
    files=("components.json",),
    detect=detect,
    apply=apply,
    manual_todos=manual_todos,
    # A dm6 recorder snapshot lacks the field and the loader refuses it; the replay then
    # computes with the default like a migrated pack.
    replay_same_model=True,
)
