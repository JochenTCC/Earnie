"""tf1.grid_fee_versions_2027: price versions with dates; the tests set their own renewables contribution."""
from __future__ import annotations

import copy
import json
import shutil
from datetime import date, datetime
from pathlib import Path

import pytest
from tared.context import PricingContext

from house_config.import_cap import ImportCap, check_import_cap
from house_config.netznutzung import default_netznutzung_config
from house_config.tared_tariffs import (
    capacity_charge_for_month,
    capacity_charge_net_eur,
    load_grid_fees,
    profile_grid_fee,
)
from runtime_store.migration import plan_migration, run_migration
from runtime_store.migration.registry import STEPS
from runtime_store.migration.steps import grid_area_levies, grid_fee_versions_2027, grid_fees_2027
from runtime_store.migration.steps.grid_fee_versions_2027 import (
    CHOICE_KEEP,
    CHOICE_REGULATION,
    Q_AREA_PREFIX,
    STEP,
)
from runtime_store.migration.steps.grid_fees_2027 import Contribution

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "migration"
CATALOG_2026 = FIXTURES / "goldens" / "v5_pre_grid_levies" / "grid_fees.json"
ZERO = Contribution(0.0, 0.0, 0.0, 0.0, "Testverordnung")
LEVIES_2026 = grid_area_levies.LEVY_SET_ID
LEVIES_2027 = grid_fees_2027.LEVY_SET_ID
VIENNA = PricingContext("Europe/Vienna", land="AT", region="2")


@pytest.fixture(autouse=True)
def contribution(monkeypatch) -> None:
    monkeypatch.setattr(grid_fees_2027, "CONTRIBUTION_2027", ZERO)


@pytest.fixture
def docs() -> dict:
    """The catalog of 2027 without dates."""
    return grid_fees_2027.STEP.apply({"grid_fees.json": json.loads(CATALOG_2026.read_text(encoding="utf-8"))}, {}).docs


def _versions(docs: dict, area_id: str) -> list[dict]:
    return [area for area in docs["grid_fees.json"]["areas"] if area["id"] == area_id]


def _run(docs: dict, answers: dict | None = None) -> dict:
    result = STEP.apply(docs, answers or {})
    assert result.blockers == ()
    return result.docs


def _fee(tmp_path: Path, docs: dict, area_id: str):
    path = tmp_path / "grid_fees.json"
    path.write_text(json.dumps(docs["grid_fees.json"], ensure_ascii=False), encoding="utf-8")
    profile = {"netznutzung": {**default_netznutzung_config(), "area_id": area_id, "quarter_hour_meter": True}}
    return profile_grid_fee(area_id, profile, load_grid_fees(str(path)))


def _steps() -> tuple:
    new = (grid_fees_2027.STEP, STEP)
    return tuple(step for step in STEPS if step not in new) + new


def test_registered_exactly_when_the_contribution_is_known(monkeypatch):
    monkeypatch.undo()
    known = grid_fees_2027.CONTRIBUTION_2027 is not None
    assert (STEP in STEPS) == known
    if known:
        assert STEPS.index(STEP) == STEPS.index(grid_fees_2027.STEP) + 1


def test_the_contribution_is_modelled_for_the_capacity_price(monkeypatch):
    monkeypatch.undo()
    contribution = grid_fees_2027.CONTRIBUTION_2027
    assert contribution is None or contribution.flat == 0, (
        "The flat contribution applies to the flat grid fee; settle what a house with a capacity price pays."
    )


def test_without_the_contribution_nothing_is_written(monkeypatch, docs):
    monkeypatch.setattr(grid_fees_2027, "CONTRIBUTION_2027", None)
    result = STEP.apply(docs, {})
    assert result.docs == docs and result.changed_files == ()
    assert "Förderbeitrag" in result.blockers[0].message_de


def test_every_area_gets_the_values_of_2026_back(docs):
    before = copy.deepcopy(docs)
    assert STEP.detect(docs)
    assert STEP.questions_for(docs) == ()
    after = _run(docs)
    assert docs == before
    assert not STEP.detect(after)
    original = {area["id"]: area for area in json.loads(CATALOG_2026.read_text(encoding="utf-8"))["areas"]}
    assert list(dict.fromkeys(area["id"] for area in after["grid_fees.json"]["areas"])) == list(original)
    for area_id, area in original.items():
        first, second, *later = _versions(after, area_id)
        assert first == {**area, "valid_to": "2026-12-31"}
        assert second["valid_from"] == "2027-01-01" and second["levy_set"] == LEVIES_2027
        assert "noch nicht enthalten" not in second["fixed_eur_year"][0]["note"]
        assert len(later) == (area_id in {"AT-KTN", "AT-KLGF", "AT-SBG"})
    assert set(after["grid_fees.json"]["levy_sets"]) == {LEVIES_2026, LEVIES_2027}
    assert after["grid_fees.json"]["levy_sets"][LEVIES_2026] == grid_area_levies.LEVY_SET


def test_the_step_before_leaves_dated_versions_alone(docs):
    assert not grid_fees_2027.STEP.detect(_run(docs))


@pytest.mark.parametrize(
    ("area_id", "last_day", "first_day", "before", "after", "month", "eur_4_kw", "eur_12_kw"),
    [
        ("AT-KTN", date(2027, 6, 30), date(2027, 7, 1), 10.52, 7.79, date(2027, 7, 1), 14.04, 45.64),
        ("AT-KLGF", date(2027, 6, 30), date(2027, 7, 1), 6.26, 5.68, date(2027, 7, 1), 10.0, 32.5),
        ("AT-SBG", date(2027, 9, 30), date(2027, 10, 1), 6.4, 5.18, date(2027, 10, 1), 8.4, 27.3),
    ],
)
def test_capacity_price_and_new_work_price_start_together(
    docs, tmp_path, area_id, last_day, first_day, before, after, month, eur_4_kw, eur_12_kw
):
    fee = _fee(tmp_path, _run(docs), area_id)
    old, new = fee.at(last_day), fee.at(first_day)
    assert (old.base_cent_kwh, new.base_cent_kwh) == (before, after)
    assert old.fixed_eur_year == pytest.approx(82.8)
    assert new.fixed_eur_year == pytest.approx(0.0)
    assert capacity_charge_for_month(old, last_day) is None
    charge = capacity_charge_for_month(new, month)
    assert capacity_charge_net_eur(charge, 4.0) == pytest.approx(eur_4_kw)
    assert capacity_charge_net_eur(charge, 12.0) == pytest.approx(eur_12_kw)
    assert capacity_charge_net_eur(charge, 0.5) == capacity_charge_net_eur(charge, 2.0)


def test_import_cap_names_the_start_of_the_capacity_price(docs, tmp_path):
    fee = _fee(tmp_path, _run(docs), "AT-SBG")
    assert "bis 10/2027" in check_import_cap(ImportCap(5.0, 0.3), fee, date(2027, 2, 1)).notes[0]
    assert check_import_cap(ImportCap(5.0, 0.3), fee, date(2027, 10, 1)).notes == ()


@pytest.mark.parametrize(
    ("local", "cent"),
    [
        (datetime(2026, 12, 31, 23, 45), 9.67),
        (datetime(2027, 1, 1, 0, 0), 10.52),
        (datetime(2027, 6, 30, 23, 45), 10.52),
        (datetime(2027, 7, 1, 0, 0), 7.79),
        (datetime(2027, 7, 1, 12, 0), 7.79 * 0.8),
        (datetime(2027, 10, 1, 23, 0), 7.79 * 0.8),
    ],
)
def test_work_price_in_carinthia_changes_at_local_midnight(docs, tmp_path, local, cent):
    assert _fee(tmp_path, _run(docs), "AT-KTN").slot(local, VIENNA).work_cent == pytest.approx(cent)


@pytest.mark.parametrize("area_id", ["AT-KTN", "AT-WIEN"])
def test_own_prices_are_asked_for_and_can_stay(docs, tmp_path, area_id):
    (entry,) = _versions(docs, area_id)
    entry["base_cent_kwh"]["unmetered_power"] = 8.1
    (question,) = STEP.questions_for(docs)
    assert question.id == f"{Q_AREA_PREFIX}{area_id}"
    assert question.required and "8.1" in question.prompt_de
    assert ("leistungsabhängige" in question.prompt_de) == (area_id == "AT-KTN")
    kept = _run(docs, {question.id: CHOICE_KEEP})
    assert not STEP.detect(kept)
    fee = _fee(tmp_path, kept, area_id)
    assert {fee.at(day).base_cent_kwh for day in (date(2026, 5, 1), date(2027, 1, 1), date(2028, 1, 1))} == {8.1}
    assert [area["levy_set"] for area in _versions(kept, area_id)] == [LEVIES_2026, LEVIES_2027]
    updated = _run(docs, {question.id: CHOICE_REGULATION})
    assert updated == _run(grid_fees_2027.STEP.apply(
        {"grid_fees.json": json.loads(CATALOG_2026.read_text(encoding="utf-8"))}, {}
    ).docs)


def test_own_levies_stay_in_every_version(docs):
    docs["grid_fees.json"]["levy_sets"][LEVIES_2027]["components"][2]["cent_kwh"] = 0.0
    after = _run(docs)
    assert after["grid_fees.json"]["levy_sets"] == docs["grid_fees.json"]["levy_sets"]
    assert {area["levy_set"] for area in after["grid_fees.json"]["areas"]} == {LEVIES_2027}


def test_unknown_answer_and_foreign_levy_set_block(docs):
    changed = copy.deepcopy(docs)
    _versions(changed, "AT-WIEN")[0]["base_cent_kwh"]["unmetered_power"] = 8.1
    result = STEP.apply(changed, {f"{Q_AREA_PREFIX}AT-WIEN": "vielleicht"})
    assert "Unbekannte Antwort" in result.blockers[0].message_de and result.docs == changed
    docs["grid_fees.json"]["levy_sets"][LEVIES_2026] = {"components": []}
    result = STEP.apply(docs, {})
    assert LEVIES_2026 in result.blockers[0].message_de and result.docs == docs


def _own_charge(**dates) -> dict:
    bands = [{"up_to_kw": None, "cent_per_kw_month": 111}]
    return {"id": "own", "status": "verordnet", "basis": "monthly_peak_15min", "min_kw": 2.0, "bands": bands, **dates}


@pytest.mark.parametrize("area_id", ["AT-KTN", "AT-WIEN"])
def test_an_own_capacity_charge_is_asked_for_and_can_stay(docs, tmp_path, area_id):
    (entry,) = _versions(docs, area_id)
    plain = _run(docs)
    entry["capacity_charges"] = [_own_charge(valid_from="2027-12-01")]
    (question,) = STEP.questions_for(docs)
    assert "Dein eigener Eintrag" in question.prompt_de
    kept = _fee(tmp_path, _run(docs, {question.id: CHOICE_KEEP}), area_id)
    assert capacity_charge_for_month(kept, date(2026, 12, 1)) is None
    assert capacity_charge_for_month(kept, date(2027, 11, 1)) is None
    assert capacity_charge_net_eur(capacity_charge_for_month(kept, date(2027, 12, 1)), 2.0) == pytest.approx(2.22)
    assert _run(docs, {question.id: CHOICE_REGULATION}) == plain


def test_kept_capacity_charges_stay_in_the_versions_they_cover(docs, tmp_path):
    (entry,) = _versions(docs, "AT-WIEN")
    entry["capacity_charges"] = [
        _own_charge(valid_to="2026-06-30"),
        {**_own_charge(valid_from="2026-07-01"), "id": "later"},
    ]
    after = _run(docs, {f"{Q_AREA_PREFIX}AT-WIEN": CHOICE_KEEP})
    ids = [[charge["id"] for charge in area["capacity_charges"]] for area in _versions(after, "AT-WIEN")]
    assert ids == [["own", "later"], ["later"]]
    assert capacity_charge_for_month(_fee(tmp_path, after, "AT-WIEN"), date(2027, 1, 1)) is not None


def test_the_step_before_keeps_the_levies_dated_versions_use(docs, tmp_path):
    after = _run(docs)
    undated = next(a for a in json.loads(CATALOG_2026.read_text(encoding="utf-8"))["areas"] if a["id"] == "AT-WIEN")
    areas = after["grid_fees.json"]["areas"]
    after["grid_fees.json"]["areas"] = [area for area in areas if area["id"] != "AT-WIEN"] + [undated]
    result = grid_fees_2027.STEP.apply(after, {})
    assert result.blockers == ()
    assert _fee(tmp_path, result.docs, "AT-KTN").at(date(2026, 5, 1)).base_cent_kwh == 9.67
    assert len(grid_fees_2027.STEP.manual_todos(after, result.docs)) == 1


@pytest.mark.parametrize("missing", ["set", "all"])
def test_a_missing_levy_set_is_named(docs, missing):
    doc = docs["grid_fees.json"]
    doc.pop("levy_sets") if missing == "all" else doc["levy_sets"].pop(LEVIES_2027)
    result = STEP.apply(docs, {})
    assert f"{LEVIES_2027} fehlt" in result.blockers[0].message_de and result.docs == docs


def test_todos_say_which_values_apply_before_2027(docs):
    assert "sondern mit denen von 2026" in STEP.manual_todos(docs, _run(docs))[0].text_de
    docs["grid_fees.json"]["levy_sets"][LEVIES_2027]["components"][2]["cent_kwh"] = 0.82
    text = STEP.manual_todos(docs, _run(docs))[0].text_de
    assert "auch vor 2027" in text and "denen von 2026" not in text


def test_todo_names_areas_with_an_own_levy_set(docs):
    docs["grid_fees.json"]["levy_sets"]["MY"] = copy.deepcopy(docs["grid_fees.json"]["levy_sets"][LEVIES_2027])
    _versions(docs, "AT-KTN")[0]["levy_set"] = "MY"
    main, unchanged = (todo.text_de for todo in STEP.manual_todos(docs, _run(docs)))
    assert "Kärnten" not in main and "Klagenfurt ab 01.07.2027" in main
    assert "AT-KTN" in unchanged and "AT-WIEN" not in unchanged


def test_dated_and_foreign_areas_stay_untouched(docs):
    areas = docs["grid_fees.json"]["areas"]
    (dated,) = _versions(docs, "AT-WIEN")
    dated["valid_from"] = "2027-01-01"
    areas.append({"id": "XX-TEST", "label": "Test", "levy_set": LEVIES_2027})
    after = _run(docs)
    assert _versions(after, "AT-WIEN") == [dated]
    assert _versions(after, "XX-TEST") == [areas[-1]]


def test_todos_name_the_areas_with_own_values(docs):
    assert len(STEP.manual_todos(docs, _run(docs))) == 1
    for area_id in ("AT-SBG", "AT-WIEN"):
        _versions(docs, area_id)[0]["base_cent_kwh"]["unmetered_power"] = 8.1
    after = _run(docs, {f"{Q_AREA_PREFIX}{i}": CHOICE_KEEP for i in ("AT-SBG", "AT-WIEN")})
    main, kept, capacity = (todo.text_de for todo in STEP.manual_todos(docs, after))
    assert "in den Netzbereichen ohne eigene Werte nicht mehr mit den Werten für 2027" in main
    assert "Salzburg" not in main and "Kärnten ab 01.07.2027" in main
    assert "AT-SBG" in kept and "AT-WIEN" in kept and "AT-VBG" not in kept
    assert "AT-SBG ab 01.10.2027" in capacity and "AT-WIEN" not in capacity
    assert STEP.manual_todos(after, after) == []


@pytest.mark.parametrize(
    ("levies", "first", "second", "prices"),
    [
        (grid_area_levies.CHOICE_ADD, grid_fees_2027.CHOICE_UPDATE, CHOICE_KEEP, [9.67, 10.52, 7.79]),
        (grid_area_levies.CHOICE_ADD, grid_fees_2027.CHOICE_KEEP, CHOICE_REGULATION, [9.67, 10.52, 7.79]),
        (grid_area_levies.CHOICE_ADD, grid_fees_2027.CHOICE_KEEP, CHOICE_KEEP, [5.5, 5.5]),
        (grid_area_levies.CHOICE_SKIP, grid_fees_2027.CHOICE_UPDATE, CHOICE_REGULATION, [5.5]),
    ],
)
def test_an_old_pack_runs_all_steps_at_once(tmp_path, levies, first, second, prices):
    pack = tmp_path / "pack"
    shutil.copytree(FIXTURES / "v5_pre_grid_levies", pack)
    path = pack / "grid_fees.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    _versions({"grid_fees.json": doc}, "AT-KTN")[0]["base_cent_kwh"]["unmetered_power"] = 5.5
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    prefixes = (grid_area_levies.Q_PREFIX, grid_fees_2027.Q_AREA_PREFIX, Q_AREA_PREFIX)
    questions = [question.id for question in plan_migration(pack, steps=_steps()).questions]
    assert questions == [f"{prefix}AT-KTN" for prefix in prefixes]
    run_migration(pack, dict(zip(questions, (levies, first, second))), steps=_steps())
    after = {"grid_fees.json": json.loads(path.read_text(encoding="utf-8"))}
    assert [area["base_cent_kwh"]["unmetered_power"] for area in _versions(after, "AT-KTN")] == prices
    assert len(_versions(after, "AT-WIEN")) == 2
    assert plan_migration(pack, steps=_steps()).pending_step_ids == ()


def test_archived_configs_keep_their_prices():
    assert STEP.attended_only
    assert grid_fee_versions_2027.STEP is STEP
