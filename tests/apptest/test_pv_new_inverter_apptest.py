"""PV field in an empty house: the inverter it needs is created and listed right away.

Bug: with no inverter, the PV form only pointed to the Wechselrichter tab, whose
"— neu —" draft ("Haupt-Wechselrichter") is not saved until it is edited, so the
inverter the user believed created was missing from the list. Like the EV form's
"Neue Wallbox" button, the PV form now creates the inverter itself.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from house_config.components_store import (
    clear_components_doc_cache,
    load_components_document,
)
from tests.conftest import _reinit_config_offline

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 30.0
_NEW_INVERTER_BUTTON = "__new____planning_pv_new_inverter"


def _rewrite_json(env_var: str, change) -> None:
    path = os.environ[env_var]
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    change(doc)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(doc, handle, ensure_ascii=False)


def _empty_components(doc: dict) -> None:
    for key in ("inverters", "pv_systems", "batteries"):
        doc[key] = []


def _no_component_refs(doc: dict) -> None:
    for scenario in doc["scenarios"]:
        scenario["settings"]["battery_ids"] = []
        scenario["settings"]["pv_system_ids"] = []


@pytest.fixture
def _house_without_inverter(_isolated_backtesting_config):
    _rewrite_json("EARNIE_COMPONENTS_PATH", _empty_components)
    _rewrite_json("EARNIE_BACKTESTING_SCENARIOS_PATH", _no_component_refs)
    clear_components_doc_cache()
    _reinit_config_offline()


def _components() -> dict:
    clear_components_doc_cache()
    return load_components_document(os.environ["EARNIE_COMPONENTS_PATH"])


def _open_tab(at: AppTest, tab: str) -> AppTest:
    at.segmented_control[0].set_value(tab).run(timeout=_TIMEOUT_S)
    assert not at.exception
    return at


@pytest.mark.usefixtures("_house_without_inverter")
def test_pv_form_creates_inverter_that_is_listed_immediately() -> None:
    at = _open_tab(AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S), "PV-Felder")
    at.number_input(key="__new____planning_pv_kwp").set_value(8.0).run(timeout=_TIMEOUT_S)
    assert _components()["inverters"] == []

    at.button(key=_NEW_INVERTER_BUTTON).click().run(timeout=_TIMEOUT_S)
    assert not at.exception

    inverters = _components()["inverters"]
    assert [(i["label"], i["type"]) for i in inverters] == [("Haupt-Wechselrichter", "hybrid")]
    inv_id = inverters[0]["id"]
    # The PV draft keeps what the user typed and is saved with the new inverter.
    pv_systems = _components()["pv_systems"]
    assert [(p["kwp"], p["inverter_id"]) for p in pv_systems] == [(8.0, inv_id)]

    at = _open_tab(at, "Wechselrichter")
    inv_select = at.selectbox(key="planning_inv_select")
    assert "Haupt-Wechselrichter" in inv_select.options
    assert inv_select.value == "Haupt-Wechselrichter"
    assert at.text_input(key=f"{inv_id}__planning_inv_label").value == "Haupt-Wechselrichter"


@pytest.mark.usefixtures("_isolated_backtesting_config")
def test_new_inverter_replaces_the_one_chosen_for_an_existing_pv_field() -> None:
    # Fixture house: PV field "test_pv" on inverter "wr_main" (Haupt-Wechselrichter).
    at = _open_tab(AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S), "PV-Felder")
    select_key = "test_pv__planning_pv_inverter_select"
    assert at.selectbox(key=select_key).value == "Haupt-Wechselrichter"

    at.button(key="test_pv__planning_pv_new_inverter").click().run(timeout=_TIMEOUT_S)
    assert not at.exception

    new = [i for i in _components()["inverters"] if i["id"] != "wr_main"]
    assert len(new) == 1
    pv = next(p for p in _components()["pv_systems"] if p["id"] == "test_pv")
    assert pv["inverter_id"] == new[0]["id"]
    assert at.selectbox(key=select_key).value == new[0]["label"]
