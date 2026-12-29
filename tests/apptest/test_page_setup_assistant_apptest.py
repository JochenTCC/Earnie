"""SetupAssistant: page „Einrichtung“ from an empty configuration to the Ist-Szenario."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from setup_assistant import geocoder
from tests.setup_assistant_fixtures import empty_config_dir

_TIMEOUT_S = 60.0
_DORNBIRN = geocoder.Place(
    label="Dornbirn, Politischer Bezirk Dornbirn, Vorarlberg",
    latitude=47.41427,
    longitude=9.74195,
    land="AT",
    region="8",
    timezone_name="Europe/Vienna",
)


_SCRIPT = Path(__file__).parent / "scripts" / "run_page_setup_assistant.py"


def _page_app() -> AppTest:
    return AppTest.from_file(str(_SCRIPT))


@pytest.fixture
def config_dir(tmp_path, monkeypatch):
    path = empty_config_dir(tmp_path / "assistant", monkeypatch)
    from tests.conftest import _reinit_config_offline

    _reinit_config_offline()
    return path


@pytest.fixture
def searches(monkeypatch):
    calls: list[tuple[str, str]] = []

    def fake(query, land):
        calls.append((query, land))
        return [_DORNBIRN]

    monkeypatch.setattr(geocoder, "search_places", fake)
    return calls


def _run(target) -> AppTest:
    at = target.run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    return at


def _text(at: AppTest) -> str:
    parts = [m.value for m in at.markdown] + [c.value for c in at.caption]
    parts += [e.value for e in at.error] + [w.value for w in at.warning]
    parts += [s.value for s in at.success] + [i.value for i in at.info]
    return "\n".join(str(p) for p in parts)


def _next(at: AppTest) -> AppTest:
    return _run(at.button(key="sa_nav_next").click())


def _option(at: AppTest, key: str, fragment: str) -> str:
    return next(o for o in at.selectbox(key=key).options if fragment in o)


def _fill_haus(at: AppTest) -> AppTest:
    _run(at.radio(key="sa_haus_land").set_value("AT"))
    at.text_input(key="sa_haus_query").set_value("Dornbirn")
    _run(at.button(key="sa_haus_search").click())
    _run(at.selectbox(key="sa_haus_place_choice").set_value(0))
    return _run(at.selectbox(key="sa_haus_area").set_value("Vorarlberg"))


def _fill_eauto(at: AppTest, *, km_workday: float = 40.0) -> AppTest:
    _run(at.radio(key="sa_ev_has").set_value("yes"))
    _run(at.radio(key="sa_ev_size").set_value("compact"))
    at.number_input(key="sa_ev_km_workday").set_value(km_workday)
    at.number_input(key="sa_ev_km_weekend").set_value(20.0)
    at.selectbox(key="sa_ev_leaves").set_value(7)
    at.selectbox(key="sa_ev_back").set_value(17)
    return _run(at.radio(key="sa_ev_connection").set_value("wallbox_11"))


def _walk_to_proposal(at: AppTest, *, pv: str = "yes") -> AppTest:
    _fill_haus(at)
    _next(at)
    _run(at.number_input(key="sa_haushalt_persons").set_value(3))
    _run(at.radio(key="sa_haushalt_at_home").set_value("partly"))
    _next(at)
    _run(at.checkbox(key="sa_geraete_washing_machine").check())
    _run(at.radio(key="sa_geraete_washing_machine_class").set_value("C"))
    _next(at)
    _fill_eauto(at)
    _next(at)
    _run(at.selectbox(key="sa_heat_source").set_value("gas"))
    at.number_input(key="sa_heat_area").set_value(140.0)
    _run(at.radio(key="sa_heat_age").set_value("existing"))
    _next(at)
    _run(at.radio(key="sa_pv_has").set_value(pv))
    if pv == "yes":
        at.number_input(key="sa_pv_1_kwp").set_value(8.2)
    at.radio(key="sa_pv_1_direction").set_value("SW")
    _run(at.radio(key="sa_pv_1_pitch").set_value("normal"))
    _run(at.radio(key="sa_bat_has").set_value("plan"))
    _next(at)
    _run(at.selectbox(key="sa_strom_import").set_value(_option(at, "sa_strom_import", "HOURLY")))
    _run(at.selectbox(key="sa_strom_export").set_value(_option(at, "sa_strom_export", "SUNNY SPOT")))
    return _next(at)


def test_empty_config_reaches_a_ready_reference_scenario(config_dir, searches):
    at = _run(_page_app())
    assert "**[1 Haus]**" in _text(at)

    _walk_to_proposal(at)

    assert searches == [("Dornbirn", "AT")]
    text = _text(at)
    assert "Haus Dornbirn" in text
    assert "4.200 kWh Richtwert für 3 Personen" in text and "berechnet" in text
    assert "ab 17:00 bis 07:00 Uhr · Ankunft mit 69,1 %" in text
    assert "Typ-Vorgabe" in text
    assert "Waschmaschine (Klasse C)" in text and "4 Läufe/Woche" in text
    assert "Gas braucht keinen Strom" in text
    assert not (config_dir / "setup_assistant.json").read_text(encoding="utf-8").count(
        "house_profile_id"
    )

    _run(at.button(key="sa_apply").click())

    text = _text(at)
    assert "Übernommen" in text and "So wird das Ergebnis genauer" in text
    (profile,) = json.loads((config_dir / "house_profiles.json").read_text(encoding="utf-8"))[
        "profiles"
    ]
    assert (profile["id"], profile["netznutzung"]["area_id"]) == ("haus_dornbirn", "AT-VBG")
    assert [c["id"] for c in profile["consumers"]] == ["waschmaschine", "e_auto", "heizung"]
    scenarios = json.loads((config_dir / "backtesting_scenarios.json").read_text(encoding="utf-8"))
    labels = [s["label"] for s in scenarios["scenarios"]]
    assert labels[1].startswith("Mit Batterie ")
    components = json.loads((config_dir / "components.json").read_text(encoding="utf-8"))
    assert [w["id"] for w in components["wallboxes"]] == ["wallbox"]
    from ui import setup_readiness

    assert setup_readiness.is_planning_ready() is True


def test_planned_pv_asks_for_the_export_tariff_and_reaches_the_proposal(config_dir, searches):
    """„PV: planen“ reaches the proposal with PV, without a missing export tariff or gap."""
    at = _walk_to_proposal(_run(_page_app()), pv="plan")
    text = _text(at)
    assert "Einspeisetarif" not in " ".join(e.value for e in at.error)
    assert "Mit PV" in text
    assert not [b for b in at.button if b.key and b.key.startswith("sa_gap_")]


def _open_pv_step(config_dir) -> AppTest:
    from setup_assistant.answers import save_answers_document
    from tests.setup_assistant_fixtures import complete_answers

    answers = complete_answers()
    answers["pv_batterie"].update(kwp=None, direction=None, pitch=None)
    save_answers_document(str(config_dir / "setup_assistant.json"), answers, {})
    at = _run(_page_app())
    assert "**[6 PV und Batterie]**" in _text(at)
    return at


def _stored_pv(config_dir) -> list[dict]:
    from setup_assistant.answers import load_answers_document, pv_fields

    doc = load_answers_document(str(config_dir / "setup_assistant.json"))
    return pv_fields(doc["answers"]["pv_batterie"])


def test_pv_fields_are_numbered_and_a_complete_one_offers_the_next(config_dir):
    at = _open_pv_step(config_dir)
    assert "**PV-Feld 1**" in _text(at)
    assert "sobald PV-Feld 1 vollständig ist" in _text(at)
    assert "sa_pv_add" not in [b.key for b in at.button]

    at.number_input(key="sa_pv_1_kwp").set_value(6.0)
    at.radio(key="sa_pv_1_direction").set_value("O")
    _run(at.radio(key="sa_pv_1_pitch").set_value("normal"))
    assert at.button(key="sa_pv_add").label == "PV-Feld 2 hinzufügen"
    _run(at.button(key="sa_pv_add").click())
    assert "**PV-Feld 2**" in _text(at)
    at.number_input(key="sa_pv_2_kwp").set_value(4.0)
    _run(at.radio(key="sa_pv_2_direction").set_value("custom"))
    at.number_input(key="sa_pv_2_azimuth").set_value(30.0)
    _run(at.radio(key="sa_pv_2_pitch").set_value("flat"))
    _next(at)

    first, second = _stored_pv(config_dir)
    assert (first["kwp"], first["direction"]) == (6.0, "O")
    assert (second["kwp"], second["direction"], second["azimuth_deg"]) == (4.0, "custom", 30.0)


def test_removing_a_pv_field_keeps_the_values_of_the_other(config_dir):
    at = _open_pv_step(config_dir)
    at.number_input(key="sa_pv_1_kwp").set_value(6.0)
    at.radio(key="sa_pv_1_direction").set_value("O")
    _run(at.radio(key="sa_pv_1_pitch").set_value("normal"))
    _run(at.button(key="sa_pv_add").click())
    _run(at.number_input(key="sa_pv_2_kwp").set_value(4.0))
    _run(at.button(key="sa_pv_1_remove").click())
    assert "**PV-Feld 1**" in _text(at) and "**PV-Feld 2**" not in _text(at)
    assert at.number_input(key="sa_pv_2_kwp").value == 4.0
    _next(at)
    assert [f["kwp"] for f in _stored_pv(config_dir)] == [4.0]


def test_times_are_shown_as_clock_times(config_dir, searches):
    at = _run(_page_app())
    _fill_haus(at)
    for _ in range(3):
        _next(at)
    _fill_eauto(at)
    assert at.selectbox(key="sa_ev_leaves").options[7] == "07:00"
    assert at.selectbox(key="sa_ev_back").value == 17


def test_annual_consumption_says_that_heat_pump_and_ev_belong_to_it(config_dir, searches):
    at = _run(_page_app())
    _fill_haus(at)
    _next(at)
    assert at.number_input(key="sa_haushalt_annual").label == "Jahresverbrauch insgesamt (kWh)"
    assert "der ganze Strom im Haus, auch für Wärmepumpe und E-Auto" in _text(at)
    _run(at.number_input(key="sa_haushalt_persons").set_value(4))
    text = _text(at)
    assert "4.700 kWh im Jahr nur für den Haushalt" in text
    assert "Wärmepumpe, andere Stromheizung und E-Auto ist darin nicht enthalten" in text


def test_time_fields_say_that_only_full_hours_exist(config_dir, searches):
    at = _run(_page_app())
    _fill_haus(at)
    for _ in range(3):
        _next(at)
    _run(at.radio(key="sa_ev_has").set_value("yes"))
    for key in ("sa_ev_leaves", "sa_ev_back"):
        assert "volle Stunde" in at.selectbox(key=key).label
    assert "Es gibt nur volle Stunden" in _text(at)


def test_click_on_the_map_sets_the_coordinates(config_dir, searches, monkeypatch):
    """A click on the map (component state + callback) sets the coordinates."""
    from ui import position_map_component

    mounted: list[dict] = []
    monkeypatch.setattr(
        position_map_component, "_position_map", lambda **kwargs: mounted.append(kwargs)
    )
    at = _run(_page_app())
    _run(at.radio(key="sa_haus_land").set_value("AT"))
    assert mounted[-1]["data"]["position"] is None
    _fill_haus(at)
    assert mounted[-1]["data"]["position"] == {"lat": 47.41427, "lon": 9.74195}


def test_map_click_callback_updates_answers_and_coordinate_fields(monkeypatch):
    from setup_assistant.answers import empty_answers
    from ui import setup_assistant_steps as steps

    answers = empty_answers()
    answers["haus"].update(land="AT", region="8", timezone_name="Europe/Vienna")
    state = {steps.ANSWERS_KEY: answers, steps.MAP_KEY: {"position": {"lat": 47.4123456, "lon": 9.7}}}
    monkeypatch.setattr(steps.st, "session_state", state)
    steps._on_map_position()
    assert (answers["haus"]["latitude"], answers["haus"]["longitude"]) == (47.41235, 9.7)
    assert (state["sa_haus_lat"], state["sa_haus_lon"]) == (47.41235, 9.7)
    assert answers["haus"]["region"] == "8"


def test_answers_are_kept_when_the_page_is_opened_again(config_dir, searches):
    at = _run(_page_app())
    _fill_haus(at)
    _next(at)

    again = _run(_page_app())

    assert "**[2 Haushalt]**" in _text(again)
    _run(again.button(key="sa_nav_back").click())
    assert again.number_input(key="sa_haus_lat").value == pytest.approx(47.41427)
    assert again.selectbox(key="sa_haus_area").value == "Vorarlberg"


def test_unreachable_place_search_shows_the_error_and_takes_coordinates(config_dir, monkeypatch):
    def down(query, land):
        raise geocoder.GeocoderError("Die Ortssuche (Open-Meteo) ist nicht erreichbar: x.")

    monkeypatch.setattr(geocoder, "search_places", down)
    at = _run(_page_app())
    _run(at.radio(key="sa_haus_land").set_value("AT"))
    at.text_input(key="sa_haus_query").set_value("Dornbirn")
    _run(at.button(key="sa_haus_search").click())

    assert "nicht erreichbar" in _text(at)
    assert at.number_input(key="sa_haus_lat").value is None
    at.number_input(key="sa_haus_lat").set_value(47.4)
    _run(at.number_input(key="sa_haus_lon").set_value(9.7))
    _run(at.selectbox(key="sa_haus_area").set_value("Vorarlberg"))
    _next(at)

    stored = json.loads((config_dir / "setup_assistant.json").read_text(encoding="utf-8"))
    assert (stored["answers"]["haus"]["latitude"], stored["answers"]["haus"]["longitude"]) == (
        47.4,
        9.7,
    )


def test_appliance_with_unknown_class_asks_for_the_age(config_dir, searches):
    at = _run(_page_app())
    _fill_haus(at)
    _next(at)
    _next(at)
    assert "**[3 Geräte ✓]**" in _text(at)
    _run(at.checkbox(key="sa_geraete_dishwasher").check())
    _run(at.radio(key="sa_geraete_dishwasher_class").set_value("unknown"))
    _run(at.radio(key="sa_geraete_dishwasher_age").set_value("older"))
    _next(at)

    stored = json.loads((config_dir / "setup_assistant.json").read_text(encoding="utf-8"))
    geraete = stored["answers"]["geraete"]
    assert (geraete["dishwasher"], geraete["dishwasher_class"], geraete["dishwasher_age"]) == (
        "yes",
        "unknown",
        "older",
    )
    assert geraete["washing_machine"] == "no"


def test_proposal_with_gaps_names_the_missing_steps(config_dir, searches):
    at = _run(_page_app())
    _fill_haus(at)
    for _ in range(7):
        _next(at)

    text = _text(at)
    assert "Für den Vorschlag fehlen noch Antworten" in text
    assert "Personen im Haushalt angeben" in text
    _run(at.button(key="sa_gap_haushalt").click())
    assert "**[2 Haushalt]**" in _text(at)


def test_distance_beyond_the_battery_shows_the_numbers_on_the_step(config_dir, searches):
    at = _run(_page_app())
    _fill_haus(at)
    _next(at)
    _next(at)
    _next(at)
    assert "**[4 E-Auto]**" in _text(at)
    _fill_eauto(at, km_workday=400.0)

    assert "400 km an einem Werktag brauchen" in _text(at)


def test_reopened_assistant_lists_the_changes_before_a_reapply(config_dir, searches):
    at = _run(_page_app())
    _walk_to_proposal(at)
    _run(at.button(key="sa_apply").click())
    components = json.loads((config_dir / "components.json").read_text(encoding="utf-8"))
    components["pv_systems"][0]["kwp"] = 5.0
    (config_dir / "components.json").write_text(json.dumps(components), encoding="utf-8")

    again = _run(_page_app())

    text = _text(again)
    assert "Was sich beim erneuten Übernehmen ändert" in text
    assert "PV-Feld „PV-Feld 1“:** geändert" in text and "kwp: 5.0 → 8.2" in text
    assert not again.button(key="sa_apply").disabled


def test_second_apply_in_the_same_session_lists_the_changes_first(config_dir, searches):
    """A second apply in the same session lists the changes to form edits first."""
    at = _run(_page_app())
    _walk_to_proposal(at)
    _run(at.button(key="sa_apply").click())
    assert at.button(key="sa_apply").disabled
    assert "Was sich beim erneuten" not in _text(at)
    path = config_dir / "components.json"
    components = json.loads(path.read_text(encoding="utf-8"))
    components["pv_systems"][0]["kwp"] = 5.0
    path.write_text(json.dumps(components), encoding="utf-8")

    _run(at)

    assert "kwp: 5.0 → 8.2" in _text(at)
    assert not at.button(key="sa_apply").disabled


def _first_result_controls(cons_data_ready: bool) -> None:
    import streamlit as st

    import ui.backtesting  # noqa: F401  (imports ui.backtesting_run in the app's order)
    from ui import backtesting_run
    from ui.setup_assistant_run import FIRST_RESULT_KEY

    if "started" not in st.session_state:
        st.session_state[FIRST_RESULT_KEY] = True
        st.session_state["started"] = []
    backtesting_run._execute_backtesting_run = lambda **kw: st.session_state["started"].append(kw)
    backtesting_run._start_requested_first_result(cons_data_ready=cons_data_ready, horizon_mode="h")


@pytest.mark.parametrize("ready", [True, False])
def test_first_result_request_starts_the_explorer_run_once(ready):
    at = AppTest.from_function(_first_result_controls, args=(ready,))
    at = _run(at)
    errors = [e.value for e in at.error]
    at = _run(at)

    from ui.setup_assistant_run import FIRST_RESULT_KEY, FIRST_RESULT_STATUS

    started = at.session_state["started"]
    assert FIRST_RESULT_KEY not in at.session_state
    if ready:
        assert started == [{"status_label": FIRST_RESULT_STATUS, "horizon_mode": "h"}]
    else:
        assert started == []
        assert "keine passenden Verbrauchsdaten" in errors[0]


def _first_result_while_running() -> None:
    import streamlit as st

    import ui.backtesting  # noqa: F401  (imports ui.backtesting_run in the app's order)
    from ui import backtesting_run
    from ui.setup_assistant_run import FIRST_RESULT_KEY

    if "started" not in st.session_state:
        st.session_state[FIRST_RESULT_KEY] = True
        st.session_state["started"] = []
        st.session_state["active"] = True
    backtesting_run.active_backtesting_run = lambda: object() if st.session_state["active"] else None
    backtesting_run._execute_backtesting_run = lambda **kw: st.session_state["started"].append(kw)
    backtesting_run._start_requested_first_result(cons_data_ready=True, horizon_mode="h")


def test_first_result_request_during_a_running_calculation_is_dropped_with_a_notice():
    """No second run starting on its own once the running one has finished."""
    at = _run(AppTest.from_function(_first_result_while_running))
    notice = " ".join(i.value for i in at.info)
    at.session_state["active"] = False
    at = _run(at)

    from ui.setup_assistant_run import FIRST_RESULT_KEY

    assert "läuft bereits" in notice
    assert at.session_state["started"] == []
    assert FIRST_RESULT_KEY not in at.session_state
