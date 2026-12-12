"""dm6.house_absent_switch_removal drops the house profile switch absent_mode (Cockpit P3)."""
from __future__ import annotations

import pytest

from house_config.profiles_normalize import REMOVED_ABSENT_SWITCH_KEY
from runtime_store.data_model import CURRENT_DATA_MODEL, DATA_MODEL_KEY
from runtime_store.migration.registry import STEP_BY_ID
from runtime_store.migration.steps.house_absent_switch_removal import STEP


def _docs(*profiles: dict) -> dict:
    return {"house_profiles.json": {DATA_MODEL_KEY: CURRENT_DATA_MODEL, "profiles": list(profiles)}}


def test_registered():
    assert STEP_BY_ID["dm6.house_absent_switch_removal"] is STEP


def test_removes_switch_keeps_other_keys_and_input_untouched():
    docs = _docs({"id": "a", "absent_mode": False, "annual_kwh": 4000}, {"id": "b", "annual_kwh": 1})
    assert STEP.detect(docs)
    result = STEP.apply(docs, {})
    assert result.changed_files == ("house_profiles.json",)
    assert result.docs["house_profiles.json"]["profiles"] == [
        {"id": "a", "annual_kwh": 4000},
        {"id": "b", "annual_kwh": 1},
    ]
    assert "absent_mode" in docs["house_profiles.json"]["profiles"][0]
    assert not STEP.detect(result.docs)


def test_no_switch_is_no_op():
    docs = _docs({"id": "a"})
    assert not STEP.detect(docs)
    assert STEP.apply(docs, {}).changed_files == ()


def test_switch_on_gives_a_manual_todo_switch_off_none():
    on = _docs({"id": "a", "label": "Haus", "absent_mode": True})
    off = _docs({"id": "a", "label": "Haus", "absent_mode": False})
    todos = STEP.manual_todos(on, STEP.apply(on, {}).docs)
    assert len(todos) == 1 and "Haus" in todos[0].text_de and "Cockpit" in todos[0].text_de
    assert STEP.manual_todos(off, STEP.apply(off, {}).docs) == []


def test_loader_rejects_leftover_switch():
    import json
    from pathlib import Path

    from house_config.profiles_store import normalize_house_profiles_document

    example = Path(__file__).resolve().parents[1] / "share" / "config" / "house_profiles.example.json"
    doc = json.loads(example.read_text(encoding="utf-8"))
    doc["profiles"][0][REMOVED_ABSENT_SWITCH_KEY] = False
    with pytest.raises(ValueError, match="Konfig-Migration"):
        normalize_house_profiles_document(doc)
