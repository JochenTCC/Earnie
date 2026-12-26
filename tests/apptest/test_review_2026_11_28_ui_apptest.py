"""ui/ review 2026-11-28 (internal doc code-review-2026-11-28/ui): widget-state and save-path fixes.

Each test names its finding number. All run against the isolated config copy of
``tests/apptest/conftest.py``.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from house_config.components_store import clear_components_doc_cache, load_components_document
from house_config.profiles_store import clear_house_profiles_doc_cache

_HOUSE_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 30.0
_BAT = "test_battery"


def _components_path() -> Path:
    return Path(os.environ["EARNIE_COMPONENTS_PATH"])


def _doc() -> dict:
    clear_components_doc_cache()
    return load_components_document(str(_components_path()))


def _raw_components() -> dict:
    return json.loads(_components_path().read_text(encoding="utf-8"))


def _write_components(doc: dict) -> None:
    from tests.conftest import _reinit_config_offline

    _components_path().write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    clear_components_doc_cache()
    _reinit_config_offline()


def _house_path() -> Path:
    return Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])


def _write_house(doc: dict) -> None:
    _house_path().write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    clear_house_profiles_doc_cache()


def _tab(tab: str) -> AppTest:
    at = AppTest.from_file(str(_HOUSE_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception
    at.segmented_control[0].set_value(tab).run(timeout=_TIMEOUT_S)
    assert not at.exception
    return at


def _ok(at: AppTest) -> AppTest:
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    return at


def _counting(monkeypatch, module, name: str) -> list:
    calls: list = []
    original = getattr(module, name)

    def _wrapped(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(module, name, _wrapped)
    return calls


# --- 1: removing the CSV data unticks the meter checkbox in the browser ------------------


def _remove_csv_app() -> None:
    import streamlit as st

    from ui.house_config_heating_change import _remove_csv_data
    from ui.house_config_profile_csv import _render_consumer_csv_use_flag
    from ui.house_config_profile_session import _SESSION_CONSUMERS_KEY

    if _SESSION_CONSUMERS_KEY not in st.session_state:
        st.session_state[_SESSION_CONSUMERS_KEY] = [{"id": "wp", "use_profile_csv": True}]
    consumer = st.session_state[_SESSION_CONSUMERS_KEY][0]
    use_key = "s__hc_use_profile_csv_0"
    _render_consumer_csv_use_flag(consumer, active="meter.csv", use_key=use_key)
    st.button(
        "Messdaten entfernen",
        key="remove",
        on_click=_remove_csv_data,
        args=("accept", "token", "s", 0, use_key),
    )


def test_1_remove_csv_data_sends_unchecked_meter_box_to_the_browser() -> None:
    at = AppTest.from_function(_remove_csv_app).run(timeout=_TIMEOUT_S)
    assert at.checkbox(key="s__hc_use_profile_csv_0").value is True
    at.button(key="remove").click().run(timeout=_TIMEOUT_S)
    assert not at.exception
    box = at.checkbox(key="s__hc_use_profile_csv_0")
    assert box.value is False
    # A popped key re-creates the widget from Python only; the browser kept the tick.
    assert box.proto.set_value
    assert not at.warning, [w.value for w in at.warning]


# --- 2: a missing live scenario is not taken as "first house profile" --------------------


def test_2_missing_live_scenario_resolves_no_house_profile() -> None:
    import config
    from ui.house_config_entities_io import get_live_scenario_refs, resolve_live_profile_id

    path = Path(config.CONFIG.backtesting_scenarios_path)
    original = path.read_bytes()
    doc = json.loads(original)
    doc["scenarios"] = [s for s in doc["scenarios"] if s["id"] != "live"]
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    try:
        refs = get_live_scenario_refs()
        assert refs["live_scenario_missing"] is True
        assert resolve_live_profile_id({"profiles": {"a": {}, "b": {}}}) == ""
    finally:
        path.write_bytes(original)


def test_2_present_live_scenario_is_not_flagged_missing() -> None:
    from ui.house_config_entities_io import get_live_scenario_refs

    refs = get_live_scenario_refs()
    assert refs["live_scenario_missing"] is False
    assert refs["house_profile_id"] == "test_home"


# --- 3: zero wallboxes / inverters: opening the tab writes nothing -----------------------


def test_3_opening_wallboxes_without_any_writes_no_default_wallbox() -> None:
    at = _ok(_tab("Wallboxen"))
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert not _raw_components().get("wallboxes")


def test_3_new_wallbox_draft_saves_after_a_real_edit() -> None:
    at = _ok(_tab("Wallboxen"))
    at.text_input(key="__new____planning_wb_label").set_value("Garage").run(timeout=_TIMEOUT_S)
    _ok(at.run(timeout=_TIMEOUT_S))
    labels = [w["label"] for w in _raw_components().get("wallboxes") or []]
    assert labels == ["Garage"]


def _inverter_tab_app() -> None:
    from ui.planning_inverter_form import render_inverter_planning_tab

    render_inverter_planning_tab()


def test_3_opening_inverters_without_any_writes_no_default_inverter() -> None:
    original = _components_path().read_bytes()
    doc = json.loads(original)
    doc.update(inverters=[], batteries=[], pv_systems=[])
    # No reinit: the live scenario still names the removed battery; the tab reads the file.
    _components_path().write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    clear_components_doc_cache()
    try:
        at = AppTest.from_function(_inverter_tab_app).run(timeout=_TIMEOUT_S)
        at.run(timeout=_TIMEOUT_S)
        assert not at.exception
        assert _raw_components()["inverters"] == []
    finally:
        _components_path().write_bytes(original)
        clear_components_doc_cache()


# --- 4: heating variant edit + copy in one run --------------------------------------------

_GAS = {
    "id": "gas_variante",
    "label": "Gas-Variante",
    "heat_source": {"type": "gas"},
    "heating_power_kw": 9.0,
}


def _with_gas_variant() -> None:
    from tests.conftest import _reinit_config_offline

    doc = _raw_components()
    doc["heating_systems"].append(dict(_GAS))
    _write_components(doc)
    clear_house_profiles_doc_cache()
    _reinit_config_offline()


def _heating_session() -> AppTest:
    _with_gas_variant()
    at = _tab("Heizsysteme")
    at.selectbox(key="hsv_select").set_value("Gas-Variante").run(timeout=_TIMEOUT_S)
    assert not at.exception
    return at


def _heating(system_id: str) -> dict:
    return next(e for e in _raw_components()["heating_systems"] if e["id"] == system_id)


def test_4_edit_and_copy_in_one_run_keeps_the_edit_and_copies_it() -> None:
    at = _heating_session()
    power_key = next(w.key for w in at.number_input if str(w.key).endswith("__heat_power"))
    at.number_input(key=power_key).set_value(12.5)
    at.button(key="hsv_copy").click().run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert _heating("gas_variante")["heating_power_kw"] == 12.5
    copy = next(e for e in _raw_components()["heating_systems"] if e["label"].endswith("(Kopie)"))
    assert copy["heating_power_kw"] == 12.5


# --- 5: own grid-fee price missing in the catalog -----------------------------------------


def test_5_missing_own_grid_fee_price_is_an_error_not_zero(monkeypatch) -> None:
    from house_config import own_grid_fee

    monkeypatch.setattr(own_grid_fee, "own_base_cent_kwh", lambda catalog, profile_id: None)
    before = _house_path().read_bytes()
    at = AppTest.from_file(str(_HOUSE_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception
    price = at.number_input(key="test_home__house_profile_nne_ap")
    assert price.value is None
    assert any("Arbeitspreis" in e.value for e in at.error), [e.value for e in at.error]
    at.number_input(key="test_home__house_annual_kwh").set_value(5000.0).run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert _house_path().read_bytes() == before


# --- 6: EV fixed wallbox without a valid stored id ----------------------------------------

_EV_INDEX = 1
_EV_PREFIX = "test_home__hc_g0_"


def _house_with_dynamic_ev() -> None:
    from tests.fixtures.ev_wallbox import ev_fields, merge_wallboxes, wallbox_entry

    house = json.loads(_house_path().read_text(encoding="utf-8"))
    house["profiles"][0]["annual_kwh"] = 200000.0
    ev = {
        "id": "ev1",
        "label": "Auto",
        "type": "ev",
        "battery_capacity_kwh": 50.0,
        **ev_fields("ev1", phases=3, max_current_a=16.0),
        "charging_schedule": {
            "weekday": {"car_available_from_hour": 15, "ready_by_hour": 7, "daily_rest_soc": 20.0},
        },
    }
    ev["wallbox_assignment"] = {"mode": "dynamic", "wallbox_ids": ["wb_a", "wb_b"]}
    house["profiles"][0]["consumers"].append(ev)
    _write_house(house)
    boxes = [
        {**wallbox_entry("wb_a"), "unknown_vehicle": "off"},
        {**wallbox_entry("wb_b"), "unknown_vehicle": "off"},
    ]
    _write_components(merge_wallboxes(_raw_components(), boxes))


def _stored_ev() -> dict:
    house = json.loads(_house_path().read_text(encoding="utf-8"))
    return next(c for c in house["profiles"][0]["consumers"] if c["id"] == "ev1")


def test_6_switch_dynamic_to_fixed_does_not_pick_the_first_wallbox() -> None:
    _house_with_dynamic_ev()
    at = AppTest.from_file(str(_HOUSE_SCRIPT)).run(timeout=_TIMEOUT_S)
    assert not at.exception
    mode_key = f"{_EV_PREFIX}ev_assign_mode_{_EV_INDEX}"
    at.selectbox(key=mode_key).set_value("fixed").run(timeout=_TIMEOUT_S)
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert at.selectbox(key=f"{_EV_PREFIX}ev_wallbox_{_EV_INDEX}").value is None
    assert any("Wallbox wählen" in w.value for w in at.warning), [w.value for w in at.warning]
    assert _stored_ev()["wallbox_assignment"]["mode"] == "dynamic"

    at.selectbox(key=f"{_EV_PREFIX}ev_wallbox_{_EV_INDEX}").set_value("wb_b")
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert _stored_ev()["wallbox_assignment"] == {"mode": "fixed", "wallbox_id": "wb_b"}


# --- 7: battery / inverter: open writes nothing, stored values outside old bounds survive -


def test_7_opening_the_battery_tab_writes_nothing(monkeypatch) -> None:
    from ui import planning_battery_form

    calls = _counting(monkeypatch, planning_battery_form, "upsert_battery")
    at = _ok(_tab("Batterien"))
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert calls == []
    assert "Gespeichert" not in [c.value for c in at.caption]


def test_7_small_battery_threshold_survives_an_unrelated_edit() -> None:
    doc = _raw_components()
    doc["batteries"][0]["threshold_power"] = 0.005
    doc["batteries"][0]["battery_efficiency"] = 0.45
    _write_components(doc)
    at = _ok(_tab("Batterien"))
    at.number_input(key=f"{_BAT}__planning_battery_standby").set_value(0.03)
    _ok(at.run(timeout=_TIMEOUT_S))
    battery = next(b for b in _raw_components()["batteries"] if b["id"] == _BAT)
    assert battery["standby_power_kw"] == pytest.approx(0.03)
    assert battery["threshold_power"] == pytest.approx(0.005)
    assert battery["battery_efficiency"] == pytest.approx(0.45)


def test_7_opening_the_inverter_tab_writes_nothing(monkeypatch) -> None:
    from ui import planning_inverter_form

    calls = _counting(monkeypatch, planning_inverter_form, "upsert_inverter")
    at = _ok(_tab("Wechselrichter"))
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert calls == []


def test_7_low_inverter_efficiency_survives_an_unrelated_edit() -> None:
    doc = _raw_components()
    doc["inverters"][0]["efficiency"] = 0.45
    _write_components(doc)
    at = _ok(_tab("Wechselrichter"))
    at.number_input(key="wr_main__planning_inv_max_ac").set_value(7.5)
    _ok(at.run(timeout=_TIMEOUT_S))
    inverter = _raw_components()["inverters"][0]
    assert inverter["max_ac_power_kw"] == pytest.approx(7.5)
    assert inverter["efficiency"] == pytest.approx(0.45)


# --- 8 / 9: inverter id change activates the PV key; saves keep the list order ------------


def test_8_inverter_id_change_activates_the_pv_power_key() -> None:
    from ui.house_config_entities_io import upsert_inverter

    doc = _raw_components()
    doc["inverters"][0]["ehal_bindings"] = {"inv.wr_main.set_inv_ac_power_limit": ""}
    _write_components(doc)
    spec = {**_raw_components()["inverters"][0], "label": "Neuer WR"}
    new_id = upsert_inverter(spec, stable_id="wr_main", force_id_from_label=True)
    assert new_id == "neuer_wr"
    inverter = next(i for i in _raw_components()["inverters"] if i["id"] == new_id)
    assert f"inv.{new_id}.sens_inv_power_pv" in inverter["ehal_bindings"]


def test_9_saving_a_pv_system_keeps_its_place_in_the_list() -> None:
    from ui.house_config_entities_io import upsert_pv_system

    doc = _raw_components()
    second = {**doc["pv_systems"][0], "id": "pv_two", "label": "PV zwei", "ehal_bindings": {}}
    doc["pv_systems"].append(second)
    _write_components(doc)
    first = {**_raw_components()["pv_systems"][0], "kwp": 7.0}
    upsert_pv_system(first, stable_id="test_pv")
    assert [p["id"] for p in _raw_components()["pv_systems"]] == ["test_pv", "pv_two"]


# --- 10: Shadow read-only on delete / copy paths -------------------------------------------


@pytest.fixture
def _read_only(shadow_mode):
    from runtime_store.shadow.mode import is_shadow_config_readonly

    assert is_shadow_config_readonly()
    return shadow_mode


def _assert_read_only_caption(at: AppTest) -> None:
    from ui.auto_persist import SHADOW_READONLY_CAPTION

    assert not at.exception, [e.value for e in at.exception]
    assert SHADOW_READONLY_CAPTION in [c.value for c in at.caption]


def test_10_pv_delete_in_shadow_read_only_shows_the_caption(_read_only) -> None:
    before = _components_path().read_bytes()
    at = _tab("PV-Felder")
    at.button(key="planning_pv_delete").click().run(timeout=_TIMEOUT_S)
    _assert_read_only_caption(at)
    assert _components_path().read_bytes() == before


def test_10_inverter_delete_in_shadow_read_only_shows_the_caption(_read_only) -> None:
    doc = _raw_components()
    doc["inverters"].append({**doc["inverters"][0], "id": "wr_frei", "label": "Frei"})
    _write_components(doc)
    before = _components_path().read_bytes()
    at = _tab("Wechselrichter")
    at.selectbox(key="planning_inv_select").set_value("Frei").run(timeout=_TIMEOUT_S)
    at.button(key="planning_inv_delete").click().run(timeout=_TIMEOUT_S)
    _assert_read_only_caption(at)
    assert _components_path().read_bytes() == before


def test_10_wallbox_delete_in_shadow_read_only_shows_the_caption(_read_only) -> None:
    from tests.fixtures.ev_wallbox import merge_wallboxes, wallbox_entry

    _write_components(merge_wallboxes(_raw_components(), [wallbox_entry("wb_a")]))
    at = _tab("Wallboxen")
    at.button(key="planning_wb_delete").click().run(timeout=_TIMEOUT_S)
    _assert_read_only_caption(at)
    assert [w["id"] for w in _raw_components()["wallboxes"]] == ["wb_a"]


def test_10_heating_copy_and_delete_in_shadow_read_only(_read_only) -> None:
    at = _heating_session()
    at.button(key="hsv_copy").click().run(timeout=_TIMEOUT_S)
    _assert_read_only_caption(at)
    delete_key = next(b.key for b in at.button if str(b.key).endswith("__delete"))
    at.button(key=delete_key).click().run(timeout=_TIMEOUT_S)
    _assert_read_only_caption(at)
    assert len(_raw_components()["heating_systems"]) == 2


def test_10_ecoflow_preset_in_shadow_read_only(_read_only) -> None:
    from ui.label_select import NEW_OPTION

    at = _tab("Batterien")
    at.selectbox(key="planning_battery_select").set_value(NEW_OPTION).run(timeout=_TIMEOUT_S)
    at.button(key="planning_battery_ecoflow_preset").click().run(timeout=_TIMEOUT_S)
    _assert_read_only_caption(at)


def test_10_id_from_label_in_shadow_read_only(_read_only) -> None:
    # Read-only: the label edit is not saved, so the button tries the save itself.
    at = _tab("Wechselrichter")
    at.text_input(key="wr_main__planning_inv_label").set_value("Anders").run(timeout=_TIMEOUT_S)
    at.button(key="planning_inv_id_from_label").click().run(timeout=_TIMEOUT_S)
    _assert_read_only_caption(at)
    assert [i["id"] for i in _raw_components()["inverters"]] == ["wr_main"]


# --- 11: EcoFlow preset with a taken id does not overwrite the other inverter -------------


def _ecoflow(at: AppTest) -> AppTest:
    from ui.label_select import NEW_OPTION

    at.selectbox(key="planning_battery_select").set_value(NEW_OPTION).run(timeout=_TIMEOUT_S)
    at.button(key="planning_battery_ecoflow_preset").click().run(timeout=_TIMEOUT_S)
    assert not at.exception
    return at


def test_11_second_ecoflow_preset_owns_its_own_inverter() -> None:
    _ecoflow(_tab("Batterien"))
    doc = _raw_components()
    first = next(b for b in doc["batteries"] if b["id"] == "ecoflow_delta_3")
    first["label"] = "Alte Powerstation"
    old_inv = next(i for i in doc["inverters"] if i["id"] == "wr_ecoflow_delta_3")
    old_inv["label"] = "WR alt"
    old_inv["max_ac_power_kw"] = 3.3
    _write_components(doc)

    _ecoflow(_tab("Batterien"))
    doc = _raw_components()
    old_inv = next(i for i in doc["inverters"] if i["id"] == "wr_ecoflow_delta_3")
    assert old_inv["label"] == "WR alt"
    assert old_inv["owned_by"] == "ecoflow_delta_3"
    assert old_inv["max_ac_power_kw"] == pytest.approx(3.3)
    new_bat = next(
        b for b in doc["batteries"] if b["label"] == "EcoFlow Delta 3"
    )
    assert new_bat["id"] != "ecoflow_delta_3"
    new_inv = next(i for i in doc["inverters"] if i["id"] == f"wr_{new_bat['id']}")
    assert new_inv["owned_by"] == new_bat["id"]
    assert new_inv["max_ac_power_kw"] == pytest.approx(1.8)


# --- 12: house profile load error in the Powerstation consumer list -----------------------


def _manual_consumers_app() -> None:
    from ui.planning_battery_fields import _manual_consumer_options

    _manual_consumer_options()


def test_12_house_profile_load_error_is_shown(monkeypatch) -> None:
    from ui import house_config_io

    def _broken():
        raise ValueError("house_profiles.json kaputt")

    monkeypatch.setattr(house_config_io, "load_house_profiles", _broken)
    at = AppTest.from_function(_manual_consumers_app).run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert any("house_profiles.json kaputt" in e.value for e in at.error)


# --- 14: stored inverter not offered is not replaced by the first option ------------------


def _battery_inverter_select_app() -> None:
    import streamlit as st

    from ui.planning_battery_inverter import render_inverter_select

    st.session_state["picked"] = render_inverter_select(
        "s", battery_id="bat", current_id="wr_gone"
    )


def _pv_inverter_select_app() -> None:
    import streamlit as st

    from ui.planning_pv_form import _render_pv_inverter_select

    st.session_state["picked"] = _render_pv_inverter_select("s", current_id="wr_gone")


_OTHER_INVERTERS = {"wr_a": {"id": "wr_a", "label": "WR A"}}


def test_14_battery_stored_inverter_not_offered_needs_a_pick(monkeypatch) -> None:
    from ui import planning_battery_inverter

    monkeypatch.setattr(
        planning_battery_inverter,
        "selectable_inverters_for_battery",
        lambda battery_id: dict(_OTHER_INVERTERS),
    )
    at = AppTest.from_function(_battery_inverter_select_app).run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert at.session_state["picked"] == ""
    assert any("wr_gone" in w.value for w in at.warning)


def test_14_pv_stored_inverter_not_offered_needs_a_pick(monkeypatch) -> None:
    from ui import planning_pv_form

    monkeypatch.setattr(planning_pv_form, "_pv_capable_inverters", lambda: dict(_OTHER_INVERTERS))
    at = AppTest.from_function(_pv_inverter_select_app).run(timeout=_TIMEOUT_S)
    assert not at.exception
    assert at.session_state["picked"] == ""
    assert any("wr_gone" in w.value for w in at.warning)
