"""Inverter form: own control labels, type help, and the PV form's hint on hidden battery
inverters (tester support 2026-11-12, Backlog-Bugfixes "Inverter form: control labels").

All run against the isolated config copy of ``tests/apptest/conftest.py``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from streamlit.testing.v1 import AppTest

from house_config.components_store import clear_components_doc_cache

_HOUSE_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 30.0
_CONTROL_KEY = "wr_main__planning_inv_control"
_BATTERY_LABELS = (
    "Voll steuerbar (Zwangsladen/-entladen)",
    "Nur Grenzen (Automatik / Entladesperre)",
    "Nur lesen (Eigenverbrauch, keine Setpoints)",
)


def _components_path() -> Path:
    return Path(os.environ["EARNIE_COMPONENTS_PATH"])


def _raw_components() -> dict:
    return json.loads(_components_path().read_text(encoding="utf-8"))


def _write_components(doc: dict) -> None:
    from tests.conftest import _reinit_config_offline

    _components_path().write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    clear_components_doc_cache()
    _reinit_config_offline()


def _set_main_inverter_control(control: str) -> None:
    doc = _raw_components()
    inverter = next(i for i in doc["inverters"] if i["id"] == "wr_main")
    inverter["control"] = control
    _write_components(doc)


def _inverter_tab() -> AppTest:
    at = AppTest.from_file(str(_HOUSE_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception
    at.segmented_control[0].set_value("Wechselrichter").run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    return at


def _main_control() -> str:
    return next(i for i in _raw_components()["inverters"] if i["id"] == "wr_main")["control"]


def test_control_options_offer_curtailment_and_read_only() -> None:
    from ui.planning_inverter_form import inverter_control_options

    assert inverter_control_options(None) == [
        "Abregelbar (Earnie setzt das AC-Limit)",
        "Nur lesen (keine Abregelung durch Earnie)",
    ]


def test_control_options_keep_a_stored_limits_only() -> None:
    from ui.planning_inverter_form import _INV_CONTROL_LABELS_DE, inverter_control_options

    limits = _INV_CONTROL_LABELS_DE["limits_only"]
    assert inverter_control_options(limits)[-1] == limits


def test_inverter_tab_shows_inverter_labels_not_battery_labels() -> None:
    _set_main_inverter_control("full")
    at = _inverter_tab()
    select = at.selectbox(key=_CONTROL_KEY)
    assert select.value == "Abregelbar (Earnie setzt das AC-Limit)"
    assert not set(select.options) & set(_BATTERY_LABELS)
    assert "set_inv_ac_power_limit" in select.help
    type_select = at.selectbox(key="wr_main__planning_inv_type")
    assert "Batterie-WR (AC-gekoppelt, ohne PV)" in type_select.options
    assert "PV-String = nur PV-Module" in type_select.help


def test_picking_read_only_saves_read_only() -> None:
    _set_main_inverter_control("full")
    at = _inverter_tab()
    at.selectbox(key=_CONTROL_KEY).set_value("Nur lesen (keine Abregelung durch Earnie)")
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    assert _main_control() == "read_only"


def test_stored_limits_only_is_shown_and_kept_on_an_unrelated_edit() -> None:
    _set_main_inverter_control("limits_only")
    at = _inverter_tab()
    select = at.selectbox(key=_CONTROL_KEY)
    assert select.value == "Nur Grenzen (wirkt beim Wechselrichter wie „Nur lesen“)"
    at.number_input(key="wr_main__planning_inv_max_ac").set_value(7.5)
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    assert _main_control() == "limits_only"


def test_hidden_battery_inverter_caption_names_them() -> None:
    from ui.planning_pv_form import hidden_battery_inverter_caption

    assert hidden_battery_inverter_caption([]) is None
    caption = hidden_battery_inverter_caption(["Speicher-WR"])
    assert "„Speicher-WR“" in caption
    assert "PV-String" in caption


def _pv_inverter_select_app() -> None:
    from ui.planning_pv_form import _render_pv_inverter_select

    _render_pv_inverter_select("s", current_id="wr_main")


def test_pv_form_shows_the_caption_when_a_battery_inverter_is_hidden() -> None:
    doc = _raw_components()
    doc["inverters"].append(
        {**doc["inverters"][0], "id": "wr_speicher", "label": "Speicher-WR", "type": "battery",
         "ehal_bindings": {}}
    )
    _write_components(doc)
    at = AppTest.from_function(_pv_inverter_select_app).run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    assert any("„Speicher-WR“" in c.value for c in at.caption)


def test_pv_form_has_no_caption_without_battery_inverters() -> None:
    doc = _raw_components()
    assert all(i.get("type") != "battery" for i in doc["inverters"])
    at = AppTest.from_function(_pv_inverter_select_app).run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    assert not any("Nicht zur Auswahl" in c.value for c in at.caption)
