"""Ebene 1 (T1, T2, T5): Verbraucher-Gruppen im Hausprofil.

Das Fixture-Profil enthält nur "Haus Wärme" (``wp``). Das Fixture hier ergänzt je
einen allgemeinen (``wasch``), einen E-Auto- (``ev1``) und einen RC-Verbraucher
(``pool``) und hebt den Jahresverbrauch an, damit die Grundlast-Prüfung nicht
das Speichern blockiert. Autosave wie beim Hausprofil.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from house_config.heating_systems import SYSTEM_FIELDS
from streamlit.testing.v1 import AppTest

from house_config.profiles_store import clear_house_profiles_doc_cache
from tests.apptest.fields import CONSUMER_FIELDS, Field
from tests.fixtures.ev_wallbox import ev_fields, merge_wallboxes, wallbox_entry

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 30.0
_PROFILE_ID = "test_home"
_KEY_PREFIX = f"{_PROFILE_ID}__hc_g0_"

_EXTRA_CONSUMERS = [
    {
        "id": "wasch", "label": "Waschmaschine", "type": "generic",
        "annual_kwh": 300.0, "nominal_power_kw": 2.0,
        "schedule": {"runs_per_week": 3, "duration_h": 2.0, "start_hour": 10, "start_shift_h": 1.0},
    },
    {
        "id": "ev1", "label": "Auto", "type": "ev",
        "battery_capacity_kwh": 50.0, **ev_fields("ev1", phases=3, max_current_a=16.0),
        "charging_schedule": {
            "weekday": {"car_available_from_hour": 15, "ready_by_hour": 7, "daily_rest_soc": 20.0},
            "weekend": {"car_available_from_hour": 20, "ready_by_hour": 8, "daily_rest_soc": 30.0},
        },
    },
    {
        "id": "pool", "label": "Pool", "type": "thermal_rc", "nominal_power_kw": 2.0,
        "water_volume_liters": 1000.0, "heating_efficiency": 0.9,
        "heat_loss_kw_per_k": 0.05, "setpoint_c": 25.0, "tolerance_c": 1.0,
    },
]


@pytest.fixture(autouse=True)
def _profile_with_all_consumer_types(_isolated_backtesting_config):
    # Explicit dependency: writes only after the conftest bound the env to the tmp_path copy.
    path = os.environ["EARNIE_HOUSE_PROFILES_PATH"]
    with open(path, encoding="utf-8") as handle:
        doc = json.load(handle)
    doc["profiles"][0]["annual_kwh"] = 200000.0
    doc["profiles"][0]["consumers"] += _EXTRA_CONSUMERS
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(doc, handle, ensure_ascii=False)
    components_path = os.environ["EARNIE_COMPONENTS_PATH"]
    with open(components_path, encoding="utf-8") as handle:
        components = json.load(handle)
    components = merge_wallboxes(
        components,
        [wallbox_entry("ev1", max_current_a=16.0), wallbox_entry("wb_garage")],
    )
    with open(components_path, "w", encoding="utf-8") as handle:
        json.dump(components, handle, ensure_ascii=False)
    clear_house_profiles_doc_cache()


def _new_session() -> AppTest:
    return AppTest.from_file(str(_SCRIPT)).run(timeout=_TIMEOUT_S)


def _widget(at: AppTest, spec: Field):
    return getattr(at, spec.kind)(key=_KEY_PREFIX + spec.suffix)


def _dig(obj, dotted: str):
    for part in dotted.split("."):
        obj = obj[part]
    return obj


def _stored(spec: Field):
    # Rohdatei statt normalisiertem Loader: der Loader legt thermal_annual-Felder anders ab.
    with open(os.environ["EARNIE_HOUSE_PROFILES_PATH"], encoding="utf-8") as handle:
        doc = json.load(handle)
    profile = next(p for p in doc["profiles"] if p["id"] == _PROFILE_ID)
    consumer = next(c for c in profile["consumers"] if c["id"] == spec.entity)
    if spec.profile_key.split(".")[0] in SYSTEM_FIELDS and "heating_system_id" in consumer:
        # Heat generation is written into the reference entry of the heating-system catalog.
        with open(os.environ["EARNIE_COMPONENTS_PATH"], encoding="utf-8") as handle:
            catalog = json.load(handle)["heating_systems"]
        consumer = next(e for e in catalog if e["id"] == consumer["heating_system_id"])
    return _dig(consumer, spec.profile_key)


def _set(at: AppTest, spec: Field, value) -> AppTest:
    _widget(at, spec).set_value(value)
    return at.run(timeout=_TIMEOUT_S)


def _ids(spec: Field) -> str:
    return f"{spec.entity}-{spec.suffix}"


@pytest.mark.parametrize("spec", CONSUMER_FIELDS, ids=_ids)
def test_t1_value_survives_save_and_new_session(spec: Field) -> None:
    at = _new_session()
    assert not at.exception
    at = _set(at, spec, spec.valid)
    assert not at.exception
    assert not at.error, [e.value for e in at.error]
    assert _stored(spec) == spec.valid

    assert _widget(_new_session(), spec).value == spec.valid


def _boundary_params():
    for spec in CONSUMER_FIELDS:
        for value in spec.boundaries:
            yield pytest.param(spec, value, id=f"{_ids(spec)}-{value}")


@pytest.mark.parametrize("spec,value", list(_boundary_params()))
def test_t2_boundary_values_roundtrip(spec: Field, value) -> None:
    at = _set(_new_session(), spec, value)
    assert not at.exception
    assert _stored(spec) == value
    assert _widget(_new_session(), spec).value == value


def test_t2_run_past_midnight_is_refused() -> None:
    """Start 23:00 with the pack's 2 h run would cross midnight: shown as an error, not saved."""
    spec = next(s for s in CONSUMER_FIELDS if _ids(s) == "wasch-start_1")
    at = _set(_new_session(), spec, 23)
    assert not at.exception
    assert any("Mitternacht" in str(e.value) for e in at.error), [e.value for e in at.error]
    assert _stored(spec) == 10


def test_t5_changes_across_consumer_types_are_all_persisted() -> None:
    by_id = {_ids(s): s for s in CONSUMER_FIELDS}
    picks = ["wp-solar_area_0", "wasch-runs_1", "ev1-ev_cap_2", "pool-rc_set_3"]
    at = _new_session()
    for pick in picks:
        _widget(at, by_id[pick]).set_value(by_id[pick].valid)
    at.run(timeout=_TIMEOUT_S)
    assert not at.exception
    for pick in picks:
        assert _stored(by_id[pick]) == by_id[pick].valid, pick


# --- T3: abgelehnte Eingaben -----------------------------------------------------------

def _consumer_field(entity: str, suffix: str) -> Field:
    return next(s for s in CONSUMER_FIELDS if s.entity == entity and s.suffix == suffix)


@pytest.mark.parametrize(
    "entity,suffix,value",
    [
        pytest.param("pool", "nom_3", 0.0, id="pool-nominal-power-zero"),
        pytest.param("ev1", "ev_min_a_2", 50.0, id="ev-min-current-above-max"),
    ],
)
def test_t3_rejected_value_shows_error_and_keeps_file(entity: str, suffix: str, value: float) -> None:
    spec = _consumer_field(entity, suffix)
    path = Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])
    at = _new_session()
    # Der erste Render normalisiert die Datei per Autosave; erst danach vergleichen.
    before = path.read_bytes()

    at = _set(at, spec, value)

    assert not at.exception
    assert path.read_bytes() == before
    assert at.error, "Ablehnung muss als Fehlermeldung sichtbar sein"
    assert not any("Gespeichert" in c.value for c in at.caption)


def test_ev_without_milp_block_shows_and_saves_the_suggested_values() -> None:
    """Fixture EV has no charging_schedule.milp: the form prefills 2 × P_min and the epsilons."""
    from optimizer.eauto_milp import (
        SUGGESTED_TIE_BREAK_ON_EPSILON,
        SUGGESTED_TIE_BREAK_TIME_EPSILON,
    )

    from optimizer.eauto_milp import suggested_min_remaining_kwh

    from house_config.wallboxes import pair_limits, wallboxes_by_id

    at = _new_session()
    car = {
        "phases": int(at.number_input(key=_KEY_PREFIX + "ev_phases_2").value),
        "min_current_a": float(at.number_input(key=_KEY_PREFIX + "ev_min_a_2").value),
        "max_current_a": float(at.number_input(key=_KEY_PREFIX + "ev_max_a_2").value),
    }
    with open(os.environ["EARNIE_COMPONENTS_PATH"], encoding="utf-8") as handle:
        wallbox = wallboxes_by_id(json.load(handle))["ev1"]
    # The suggestion uses the pair minimum (car and wallbox, D2).
    suggested = suggested_min_remaining_kwh(
        pair_limits(car, wallbox, label="ev1")["min_power_kw"]
    )
    assert at.number_input(key=_KEY_PREFIX + "ev_milp_rem_2").value == pytest.approx(suggested)
    assert at.number_input(key=_KEY_PREFIX + "ev_milp_eps_on_2").value == pytest.approx(
        SUGGESTED_TIE_BREAK_ON_EPSILON
    )
    at = _set(at, _consumer_field("ev1", "ev_cap_2"), 56.0)
    assert not at.exception
    milp = _stored(Field(
        kind="number_input", suffix="", profile_key="charging_schedule.milp", valid=None, entity="ev1"
    ))
    assert milp == {
        "live_modus_a_min_remaining_kwh": pytest.approx(suggested),
        "tie_break_on_epsilon": pytest.approx(SUGGESTED_TIE_BREAK_ON_EPSILON),
        "tie_break_time_epsilon": pytest.approx(SUGGESTED_TIE_BREAK_TIME_EPSILON),
    }


def test_new_wallbox_button_creates_a_wallbox_with_the_car_limits_and_assigns_it() -> None:
    from house_config.wallboxes import wallboxes_by_id

    at = _new_session()
    at.button(key=_KEY_PREFIX + "ev_new_wallbox_2").click().run(timeout=_TIMEOUT_S)
    assert not at.exception
    with open(os.environ["EARNIE_COMPONENTS_PATH"], encoding="utf-8") as handle:
        wallboxes = wallboxes_by_id(json.load(handle))
    assert set(wallboxes) == {"ev1", "wb_garage", "wallbox_auto"}
    created = wallboxes["wallbox_auto"]
    car = _stored(Field(kind="", suffix="", profile_key="max_current_a", valid=None, entity="ev1"))
    assert (created["voltage_v"], created["max_current_a"]) == (230.0, car)
    assigned = _stored(Field(
        kind="", suffix="", profile_key="wallbox_assignment.wallbox_id", valid=None, entity="ev1"
    ))
    assert assigned == "wallbox_auto"
