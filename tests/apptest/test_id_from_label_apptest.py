""""ID aus Bezeichnung übernehmen" renames the id of an entity whose label is already saved.

Bug (2026-11-29): the label check excluded the new id instead of the stored one, so the
entity's own saved label counted as taken and the action always failed with
"Bezeichnung bereits vergeben". One AppTest per form (PV, inverter, battery).
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from house_config.components_store import clear_components_doc_cache
from house_config.entity_id_lock import slug_id

_HOUSE_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 30.0
_NEW_LABEL = "Garage Süd"


def _components() -> dict:
    path = Path(os.environ["EARNIE_COMPONENTS_PATH"])
    return json.loads(path.read_text(encoding="utf-8"))


def _ok(at: AppTest) -> AppTest:
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    return at


@pytest.mark.parametrize(
    ("tab", "list_key", "old_id", "label_key", "button_key"),
    [
        ("PV-Felder", "pv_systems", "test_pv", "planning_pv_label", "planning_pv_id_from_label"),
        (
            "Wechselrichter",
            "inverters",
            "wr_main",
            "planning_inv_label",
            "planning_inv_id_from_label",
        ),
        (
            "Batterien",
            "batteries",
            "test_battery",
            "planning_battery_label",
            "planning_battery_id_from_label",
        ),
    ],
)
def test_id_from_label_renames_after_the_label_was_saved(
    tab: str, list_key: str, old_id: str, label_key: str, button_key: str
) -> None:
    clear_components_doc_cache()
    at = _ok(AppTest.from_file(str(_HOUSE_SCRIPT)).run(timeout=_TIMEOUT_S))
    _ok(at.segmented_control[0].set_value(tab).run(timeout=_TIMEOUT_S))
    at.text_input(key=f"{old_id}__{label_key}").set_value(_NEW_LABEL)
    _ok(at.run(timeout=_TIMEOUT_S))
    # The label edit is saved; the id stays (locked) until the action.
    saved = {e["id"]: e for e in _components()[list_key]}
    assert saved[old_id]["label"] == _NEW_LABEL

    at.button(key=button_key).click()
    _ok(at.run(timeout=_TIMEOUT_S))

    new_id = slug_id(_NEW_LABEL)
    ids = [e["id"] for e in _components()[list_key]]
    assert new_id in ids
    assert old_id not in ids
