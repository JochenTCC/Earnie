"""Step dm4.required_signal_activation: activate the required EHAL keys."""
from __future__ import annotations

import copy

from house_config.required_signal_activation import (
    activate_required_in_components,
    activate_required_in_house,
    pack_missing_required,
)
from runtime_store.data_model import stamp_data_model
from runtime_store.ehal_setup import active_ehal_backend
from runtime_store.migration.types import (
    Answers,
    Docs,
    MigrationStep,
    StepResult,
)

STEP_ID = "dm4.required_signal_activation"
CONFIG_FILE = "config.json"


def pack_backend(docs: Docs) -> str:
    """EHAL hub of the pack; empty means Loxone, an unknown value raises."""
    config = docs.get(CONFIG_FILE)
    return active_ehal_backend(config if isinstance(config, dict) else {})


def detect(docs: Docs) -> bool:
    house = docs.get("house_profiles.json")
    components = docs.get("components.json")
    return pack_missing_required(
        house if isinstance(house, dict) else None,
        components if isinstance(components, dict) else None,
        backend=pack_backend(docs),
    )


def apply(docs: Docs, answers: Answers) -> StepResult:
    _ = answers
    out = {k: copy.deepcopy(v) for k, v in docs.items()}
    changed: list[str] = []
    house = out.get("house_profiles.json")
    if isinstance(house, dict):
        updated = activate_required_in_house(house)
        stamp_data_model(updated)
        out["house_profiles.json"] = updated
        changed.append("house_profiles.json")
    components = out.get("components.json")
    if isinstance(components, dict):
        updated_c = activate_required_in_components(
            components, backend=pack_backend(docs)
        )
        stamp_data_model(updated_c)
        out["components.json"] = updated_c
        changed.append("components.json")
    return StepResult(docs=out, changed_files=tuple(changed))


STEP = MigrationStep(
    id=STEP_ID,
    data_model=4,
    title_de="Pflicht-Signale in ehal_bindings aktivieren",
    files=("house_profiles.json", "components.json"),
    detect=detect,
    apply=apply,
    questions=(),
)
