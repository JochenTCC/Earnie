"""tf1.grid_fees_2027: grid fees and levies of 2027 for a site's catalog copy.

The step is complete but not registered until the renewables contribution for 2027 is published;
the tests set a contribution of their own.
"""
from __future__ import annotations

import copy
import json
import shutil
from datetime import datetime
from pathlib import Path

import pytest
from tared.context import PricingContext

from house_config.netznutzung import default_netznutzung_config
from house_config.tared_tariffs import load_grid_fees, profile_grid_fee
from runtime_store.migration import plan_migration, run_migration
from runtime_store.migration.registry import STEPS
from runtime_store.migration.steps import grid_area_levies, grid_fees_2027
from runtime_store.migration.steps.grid_fees_2027 import (
    CHOICE_KEEP,
    CHOICE_UPDATE,
    LEVY_SET_ID,
    OLD_LEVY_SET_ID,
    Q_AREA_PREFIX,
    Q_LEVIES,
    STEP,
    Contribution,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CATALOG_2026 = REPO_ROOT / "tests" / "fixtures" / "migration" / "goldens" / "v5_pre_grid_levies" / "grid_fees.json"
ZERO = Contribution(0.0, 0.0, 0.0, 0.0, "Testverordnung")


@pytest.fixture
def contribution(monkeypatch) -> None:
    monkeypatch.setattr(grid_fees_2027, "CONTRIBUTION_2027", ZERO)


@pytest.fixture
def docs() -> dict:
    return {"grid_fees.json": json.loads(CATALOG_2026.read_text(encoding="utf-8"))}


def _area(docs: dict, area_id: str) -> dict:
    return next(area for area in docs["grid_fees.json"]["areas"] if area["id"] == area_id)


def _run(docs: dict, answers: dict | None = None) -> dict:
    result = STEP.apply(docs, answers or {})
    assert result.blockers == ()
    return result.docs


def _fee(tmp_path: Path, docs: dict, area_id: str):
    path = tmp_path / "grid_fees.json"
    path.write_text(json.dumps(docs["grid_fees.json"], ensure_ascii=False), encoding="utf-8")
    profile = {"netznutzung": {**default_netznutzung_config(), "area_id": area_id, "quarter_hour_meter": True}}
    return profile_grid_fee(area_id, profile, load_grid_fees(str(path)))


def test_registered_exactly_when_the_contribution_is_known():
    assert (STEP in STEPS) == (grid_fees_2027.CONTRIBUTION_2027 is not None)


def test_without_the_contribution_nothing_is_written(monkeypatch, docs):
    monkeypatch.setattr(grid_fees_2027, "CONTRIBUTION_2027", None)
    result = STEP.apply(docs, {})
    assert result.docs == docs
    assert result.changed_files == ()
    assert "Förderbeitrag" in result.blockers[0].message_de


def test_catalog_of_2026_becomes_2027_without_questions(contribution, docs, tmp_path):
    before = copy.deepcopy(docs)
    assert STEP.detect(docs)
    assert STEP.questions_for(docs) == ()
    after = _run(docs)
    assert docs == before
    assert not STEP.detect(after)
    assert set(after["grid_fees.json"]["levy_sets"]) == {LEVY_SET_ID}
    assert {area["levy_set"] for area in after["grid_fees.json"]["areas"]} == {LEVY_SET_ID}
    fee = _fee(tmp_path, after, "AT-VBG")
    assert fee.base_cent_kwh == 4.21
    assert sum(part.value for part in fee.components) == pytest.approx(0.487 + 1.5)
    assert fee.fixed_eur_year == pytest.approx(82.8)


def test_the_contribution_of_the_ordinance_reaches_the_price(monkeypatch, docs, tmp_path):
    monkeypatch.setattr(grid_fees_2027, "CONTRIBUTION_2027", Contribution(0.5, 0.3, 0.04, 4.0, "Testverordnung"))
    fee = _fee(tmp_path, _run(docs), "AT-VBG")
    assert sum(part.value for part in fee.components) == pytest.approx(0.487 + 1.5 + 0.54)
    assert fee.fixed_eur_year == pytest.approx(86.8)


def test_every_area_changes_and_names_its_passage(contribution, docs):
    after = _run(docs)
    assert set(grid_fees_2027._AREAS) == set(grid_area_levies.AREAS)
    for area_id, new in grid_fees_2027._AREAS.items():
        area = _area(after, area_id)
        assert new.letter == grid_area_levies.AREAS[area_id].letter
        assert area["base_cent_kwh"] == {"unmetered_power": new.unmetered, "metered_power": new.metered}
        assert f"lit. {new.letter} " in area["source"] and "381/2026" in area["source"]
        assert area["check"]["source"] == area["source"]
    dated = {i for i in grid_fees_2027._AREAS if "Ab 1." in _area(after, i)["fixed_eur_year"][0]["note"]}
    assert dated == {"AT-KTN", "AT-KLGF", "AT-SBG"}


@pytest.mark.parametrize(
    ("local", "rule"),
    [
        (datetime(2027, 1, 15, 23, 30), None),
        (datetime(2027, 6, 1, 12, 0), "SNAP"),
        (datetime(2027, 9, 30, 23, 30), None),
        (datetime(2027, 10, 1, 23, 0), "WiNAP"),
        (datetime(2027, 10, 2, 4, 45), "WiNAP"),
        (datetime(2027, 10, 2, 5, 0), None),
        (datetime(2027, 10, 2, 22, 0), None),
    ],
)
def test_reduced_work_price_windows(contribution, docs, tmp_path, local, rule):
    slot = _fee(tmp_path, _run(docs), "AT-VBG").slot(local, PricingContext("Europe/Vienna", land="AT", region="8"))
    assert slot.rule_id == rule
    assert slot.work_cent == pytest.approx(4.21 * 0.8 if rule else 4.21)


def test_own_grid_prices_are_asked_for_and_can_stay(contribution, docs):
    _area(docs, "AT-WIEN")["base_cent_kwh"]["unmetered_power"] = 8.1
    (question,) = STEP.questions_for(docs)
    assert question.id == f"{Q_AREA_PREFIX}AT-WIEN"
    assert question.required and "8.1" in question.prompt_de and "6.58" in question.prompt_de
    kept = _run(docs, {question.id: CHOICE_KEEP})
    assert _area(kept, "AT-WIEN")["base_cent_kwh"]["unmetered_power"] == 8.1
    assert _area(kept, "AT-WIEN")["levy_set"] == LEVY_SET_ID
    assert not STEP.detect(kept)
    updated = _run(docs, {question.id: CHOICE_UPDATE})
    assert _area(updated, "AT-WIEN")["base_cent_kwh"]["unmetered_power"] == 6.58


@pytest.mark.parametrize("part", ["components", "fixed_eur_year"])
def test_own_grid_loss_or_flat_amount_is_asked_for_too(contribution, docs, part):
    _area(docs, "AT-WIEN")[part] = []
    assert [q.id for q in STEP.questions_for(docs)] == [f"{Q_AREA_PREFIX}AT-WIEN"]


def test_own_levies_can_stay(contribution, docs):
    """For example a household that is exempt from the renewables contribution."""
    levies = docs["grid_fees.json"]["levy_sets"][OLD_LEVY_SET_ID]
    levies["fixed_eur_year"] = []
    assert [q.id for q in STEP.questions_for(docs)] == [Q_LEVIES]
    kept = _run(docs, {Q_LEVIES: CHOICE_KEEP})["grid_fees.json"]["levy_sets"][LEVY_SET_ID]
    assert kept["fixed_eur_year"] == [] and kept["components"] == levies["components"]
    updated = _run(docs, {Q_LEVIES: CHOICE_UPDATE})["grid_fees.json"]["levy_sets"][LEVY_SET_ID]
    assert updated["components"][2]["cent_kwh"] == 1.5


def test_other_texts_are_no_own_values(contribution, docs):
    for component in docs["grid_fees.json"]["levy_sets"][OLD_LEVY_SET_ID]["components"]:
        component.pop("source")
    assert STEP.questions_for(docs) == ()


def test_unknown_answer_and_foreign_levy_set_block(contribution, docs):
    _area(docs, "AT-WIEN")["base_cent_kwh"]["unmetered_power"] = 8.1
    result = STEP.apply(docs, {f"{Q_AREA_PREFIX}AT-WIEN": "vielleicht"})
    assert "Unbekannte Antwort" in result.blockers[0].message_de and result.docs == docs
    docs["grid_fees.json"]["levy_sets"][LEVY_SET_ID] = {"components": []}
    result = STEP.apply(docs, {f"{Q_AREA_PREFIX}AT-WIEN": CHOICE_KEEP})
    assert LEVY_SET_ID in result.blockers[0].message_de and result.docs == docs


def test_area_without_levies_and_own_winap_stay_untouched(contribution, docs):
    skipped = _area(docs, "AT-WIEN")
    for key in ("levy_set", "fixed_eur_year"):
        skipped.pop(key)
    skipped["components"] = []
    expected = copy.deepcopy(skipped)
    winap = docs["grid_fees.json"]["rule_sets"]["AT_NE7"][1]
    winap["effect"]["value"] = 15.0
    after = _run(docs)
    assert _area(after, "AT-WIEN") == expected
    assert after["grid_fees.json"]["rule_sets"]["AT_NE7"][1] == winap


def test_todo_names_own_grid_areas(contribution, docs):
    after = _run(docs)
    assert len(STEP.manual_todos(docs, after)) == 1
    user = {"user_grid_fees.json": {"areas": [{"id": "user_house"}]}}
    assert "user_grid_fees.json" in STEP.manual_todos({**docs, **user}, {**after, **user})[1].text_de
    assert STEP.manual_todos(after, after) == []


@pytest.fixture
def old_pack(tmp_path) -> Path:
    """A site from before the levies whose work price in Vorarlberg is its own."""
    dest = tmp_path / "pack"
    shutil.copytree(CATALOG_2026.parents[2] / "v5_pre_grid_levies", dest)
    path = dest / "grid_fees.json"
    doc = {"grid_fees.json": json.loads(path.read_text(encoding="utf-8"))}
    _area(doc, "AT-VBG")["base_cent_kwh"]["unmetered_power"] = 5.5
    path.write_text(json.dumps(doc["grid_fees.json"], ensure_ascii=False), encoding="utf-8")
    return dest


@pytest.mark.parametrize(
    ("levies", "answers_2027", "work_price", "levy_set"),
    [
        (grid_area_levies.CHOICE_ADD, CHOICE_UPDATE, 4.21, LEVY_SET_ID),
        (grid_area_levies.CHOICE_ADD, CHOICE_KEEP, 5.5, LEVY_SET_ID),
        (grid_area_levies.CHOICE_SKIP, None, 5.5, None),
    ],
)
def test_the_plan_asks_everything_the_run_needs(contribution, old_pack, levies, answers_2027, work_price, levy_set):
    """The wizard shows the questions of the plan only (review 2026-12-26)."""
    steps = tuple(step for step in STEPS if step is not STEP) + (STEP,)
    first, second = f"{grid_area_levies.Q_PREFIX}AT-VBG", f"{Q_AREA_PREFIX}AT-VBG"
    assert [q.id for q in plan_migration(old_pack, steps=steps).questions] == [first, second]
    answers = {first: levies} if answers_2027 is None else {first: levies, second: answers_2027}
    run_migration(old_pack, answers, steps=steps)
    after = {"grid_fees.json": json.loads((old_pack / "grid_fees.json").read_text(encoding="utf-8"))}
    assert _area(after, "AT-VBG")["base_cent_kwh"]["unmetered_power"] == work_price
    assert _area(after, "AT-VBG").get("levy_set") == levy_set
    assert _area(after, "AT-WIEN")["base_cent_kwh"]["unmetered_power"] == 6.58
    assert plan_migration(old_pack, steps=steps).pending_step_ids == ()


def test_plan_names_the_step_when_every_area_is_undecided(contribution, old_pack):
    path = old_pack / "grid_fees.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["areas"] = [area for area in doc["areas"] if area["id"] == "AT-VBG"]
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    steps = tuple(step for step in STEPS if step is not STEP) + (STEP,)
    assert plan_migration(old_pack, steps=steps).pending_step_ids[-1] == STEP.id


def test_todo_names_the_areas_that_keep_own_values(contribution, docs):
    _area(docs, "AT-WIEN")["base_cent_kwh"]["unmetered_power"] = 8.1
    after = _run(docs, {f"{Q_AREA_PREFIX}AT-WIEN": CHOICE_KEEP})
    (_, kept) = STEP.manual_todos(docs, after)
    assert "AT-WIEN" in kept.text_de and "AT-VBG" not in kept.text_de


def test_archived_configs_keep_their_prices():
    assert STEP.attended_only
