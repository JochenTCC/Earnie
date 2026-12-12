"""Step dm6.house_absent_switch_removal — drop the house profile switch ``absent_mode``.

Detect-based in-model step (Cockpit P3, decided 2026-12-12, Q3 / Q7): absence is switched in
the Cockpit with a return date, or in the smarthome (``sens_absent_mode``). The old switch has
no return date, so it is not carried over: after the step the install is "present"; a household
that was away switches absence on again in the Cockpit. A leftover key fails loud in the loader
(``house_config.profiles_normalize``).
"""
from __future__ import annotations

import copy

from house_config.profiles_normalize import REMOVED_ABSENT_SWITCH_KEY
from runtime_store.data_model import stamp_data_model
from runtime_store.migration.types import (
    Answers,
    Docs,
    ManualTodo,
    MigrationStep,
    StepResult,
)

STEP_ID = "dm6.house_absent_switch_removal"
HOUSE_FILE = "house_profiles.json"


def _profiles(doc: object) -> list[dict]:
    if not isinstance(doc, dict):
        return []
    return [p for p in doc.get("profiles") or [] if isinstance(p, dict)]


def detect(docs: Docs) -> bool:
    return any(REMOVED_ABSENT_SWITCH_KEY in p for p in _profiles(docs.get(HOUSE_FILE)))


def apply(docs: Docs, answers: Answers) -> StepResult:
    del answers
    out = {k: copy.deepcopy(v) for k, v in docs.items()}
    if not detect(out):
        return StepResult(docs=out, changed_files=())
    house = out[HOUSE_FILE]
    for profile in _profiles(house):
        profile.pop(REMOVED_ABSENT_SWITCH_KEY, None)
    stamp_data_model(house)
    return StepResult(docs=out, changed_files=(HOUSE_FILE,))


def manual_todos(before: Docs, after: Docs) -> list[ManualTodo]:
    del after
    switched_on = [
        str(p.get("label") or p.get("id") or "?")
        for p in _profiles(before.get(HOUSE_FILE))
        if p.get(REMOVED_ABSENT_SWITCH_KEY) is True
    ]
    if not switched_on:
        return []
    return [
        ManualTodo(
            step_id=STEP_ID,
            text_de=(
                "Abwesenheit: Der Schalter „Abwesend / Urlaub“ im Hauskonfigurator war an ("
                + ", ".join(switched_on)
                + "). Abwesenheit schaltet man jetzt im Cockpit mit Rückkehrdatum; Earnie "
                "gilt nach der Migration als anwesend. Bei Bedarf im Cockpit wieder einschalten."
            ),
        )
    ]


STEP = MigrationStep(
    id=STEP_ID,
    data_model=6,
    title_de="Abwesenheits-Schalter im Hausprofil entfernen (Abwesenheit jetzt im Cockpit)",
    files=(HOUSE_FILE,),
    detect=detect,
    apply=apply,
    manual_todos=manual_todos,
    # A dm6 recorder snapshot may still carry the switch and the loader refuses it.
    replay_same_model=True,
)
