"""Hausprofil tab, layout stage 2 (internal doc house-profile-layout § 6).

Fixture house ``test_home``: „Heizung betrachten“ on, the „Haus Wärme“ row ``wp`` (index 0)
with the reference system ``heating_test_home``, PV suggestion values 25° / 0°. Covered:

- the heating system renders in the group „Heizung“, not among the consumers, and the type
  select of a consumer no longer offers „Haus Wärme“ (Variant 1);
- switching „Heizung betrachten“ on creates the missing heating system; opening a profile with
  the switch on and no heating system writes nothing and offers a button;
- the absence setback sits in the group „Abwesenheit“;
- „Interner Gewinn“ is hidden without heating and cooling, its value passes through;
- the Basislast-Verteilung sits in the group „Historische Messdaten (CSV)“;
- one auto-save call per run; no ID button, no EHAL-Com hints in the consumer forms;
- a new collector starts from its own defaults, not from the PV suggestion values.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests.apptest.helpers import assert_clean
from ui.house_config_profile_heating_system import CREATE_LABEL, MISSING_TEXT

_SCRIPT = Path(__file__).parent / "scripts" / "run_page_house_config.py"
_TIMEOUT_S = 30.0
_P = "test_home__"
_SWITCH = f"{_P}house_heating_enabled"
_POWER = f"{_P}hc_g0_heat_power_0"
_SOURCE = f"{_P}hc_g0_heat_source_0"
_WP_TYPE = f"{_P}hc_g0_wp_0"
_ABSENT_USE = f"{_P}house_thermal_absent_use"
_ABSENT_REDUCTION = f"{_P}house_thermal_absent_reduction"
_CREATE = f"{_P}house_heating_create_system"
_DISH = {
    "id": "spueler",
    "label": "Geschirrspüler",
    "type": "generic",
    "nominal_power_kw": 1.5,
    "schedule": {"runs_per_week": 3, "duration_h": 2.0, "start_hour": 10},
    "internal_gain_factor": 0.3,
}


def _house_path() -> Path:
    return Path(os.environ["EARNIE_HOUSE_PROFILES_PATH"])


def _raw_profile() -> dict:
    doc = json.loads(_house_path().read_text(encoding="utf-8"))
    return next(p for p in doc["profiles"] if p["id"] == "test_home")


def _write_profile(update) -> None:
    from house_config.profiles_store import clear_house_profiles_doc_cache

    doc = json.loads(_house_path().read_text(encoding="utf-8"))
    update(doc["profiles"][0])
    _house_path().write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    clear_house_profiles_doc_cache()


@pytest.fixture(autouse=True)
def _isolated(_isolated_backtesting_config):
    from house_config.components_store import clear_components_doc_cache
    from tests.conftest import _reinit_config_offline

    def _room(profile: dict) -> None:
        # Room for the baseload check, as in test_house_thermal_apptest.
        profile["annual_kwh"] = 200000.0
        profile["consumers"].append(dict(_DISH))

    _write_profile(_room)
    clear_components_doc_cache()
    _reinit_config_offline()
    yield


def _run(at: AppTest) -> AppTest:
    at.run(timeout=_TIMEOUT_S)
    assert_clean(at)
    assert not at.error, [e.value for e in at.error]
    return at


def _session() -> AppTest:
    return _run(AppTest.from_file(str(_SCRIPT)))


def _group(at: AppTest, name: str):
    return next(e for e in at.expander if e.key == f"house_profile_group_{name}")


def _keys(container) -> set[str]:
    widgets = [*container.number_input, *container.checkbox, *container.selectbox]
    return {str(w.key) for w in widgets}


def _no_heating_system(profile: dict) -> None:
    profile["consumers"] = [c for c in profile["consumers"] if c["type"] != "thermal_annual"]


# --- Variant 1: the heating system in the group „Heizung“ ------------------------------------


def test_heating_system_renders_in_the_heating_group_not_among_the_consumers() -> None:
    at = _session()
    heating = _group(at, "heating")
    assert {_POWER, _SOURCE, _WP_TYPE} <= _keys(heating)
    assert any(m.value.startswith("**Heizsystem (Referenzsystem") for m in heating.markdown)
    consumers = _group(at, "consumers")
    assert _POWER not in _keys(consumers)
    assert not [
        e for e in at.expander if str(e.key or "").endswith("_thermal_annual")
    ], "no consumer expander for „Haus Wärme“"
    # The consumer group's status counts the consumers shown there (the dishwasher).
    assert consumers.label == "**Verbraucher** — 1"


def test_type_select_does_not_offer_haus_waerme() -> None:
    at = _session()
    type_select = at.selectbox(key=f"{_P}hc_g0_type_1")
    assert "thermal_annual" not in type_select.options
    assert "Haus Wärme" not in type_select.options


def test_switching_heating_on_creates_the_heating_system_with_preselected_source() -> None:
    def _off(profile: dict) -> None:
        _no_heating_system(profile)
        profile["heating_enabled"] = False

    _write_profile(_off)
    at = _session()
    assert _POWER not in _keys(_group(at, "heating"))
    at.checkbox(key=_SWITCH).check()
    at = _run(at)
    heating = _group(at, "heating")
    assert MISSING_TEXT not in [w.value for w in heating.warning]
    assert at.selectbox(key=f"{_P}hc_g0_heat_source_1").value == "heat_pump"
    assert at.selectbox(key=f"{_P}hc_g0_wp_1").value == "luft"
    assert at.number_input(key=f"{_P}hc_g0_heat_power_1").value == 10.0
    raw = _raw_profile()
    assert raw["heating_enabled"] is True
    assert [c["type"] for c in raw["consumers"]] == ["generic", "thermal_annual"]


def test_open_with_heating_on_and_no_system_writes_nothing_and_offers_the_button() -> None:
    _write_profile(_no_heating_system)
    _session()  # first open brings the fixture into the current format
    before = _house_path().read_bytes()
    at = _session()
    assert _house_path().read_bytes() == before
    heating = _group(at, "heating")
    assert MISSING_TEXT in [w.value for w in heating.warning]
    assert at.button(key=_CREATE).label == CREATE_LABEL
    at.button(key=_CREATE).click()
    at = _run(at)
    assert MISSING_TEXT not in [w.value for w in _group(at, "heating").warning]
    assert at.number_input(key=f"{_P}hc_g0_heat_power_1").value == 10.0
    assert [c["type"] for c in _raw_profile()["consumers"]] == ["generic", "thermal_annual"]


def test_new_collector_starts_from_its_own_defaults_not_the_pv_suggestion() -> None:
    from house_config.profile_schema_defaults import consumer_default

    def _off(profile: dict) -> None:
        _no_heating_system(profile)
        profile["heating_enabled"] = False
        profile["default_pv_tilt"] = 35.0
        profile["default_pv_azimuth"] = 45.0

    _write_profile(_off)
    at = _session()
    at.checkbox(key=_SWITCH).check()
    at = _run(at)
    assert at.number_input(key=f"{_P}hc_g0_solar_tilt_1").value == consumer_default(
        "solar_thermal_tilt_deg"
    )
    assert at.number_input(key=f"{_P}hc_g0_solar_azimuth_1").value == consumer_default(
        "solar_thermal_azimuth_deg"
    )


# --- Absence: setback in the group „Abwesenheit“ ---------------------------------------------


def test_setback_sits_in_the_absence_group_and_is_saved() -> None:
    at = _session()
    assert {_ABSENT_USE, _ABSENT_REDUCTION} <= _keys(_group(at, "absence"))
    assert not {_ABSENT_USE, _ABSENT_REDUCTION} & _keys(_group(at, "heating"))
    at.number_input(key=_ABSENT_REDUCTION).set_value(3.5)
    at = _run(at)
    assert _raw_profile()["thermal"]["absent_temp_reduction_c"] == 3.5
    at.checkbox(key=_ABSENT_USE).uncheck()
    at = _run(at)
    assert _raw_profile()["thermal"]["absent_mode_enabled"] is False
    fresh = _session()
    assert fresh.number_input(key=_ABSENT_REDUCTION).value == 3.5
    assert fresh.checkbox(key=_ABSENT_USE).value is False


def test_no_setback_with_heating_off() -> None:
    at = _session()
    at.checkbox(key=_SWITCH).uncheck()
    at = _run(at)
    assert not {_ABSENT_USE, _ABSENT_REDUCTION} & _keys(_group(at, "absence"))
    stored = _raw_profile()["thermal"]
    assert "absent_temp_reduction_c" in stored  # kept while the switch is off


# --- „Interner Gewinn“ only with heating or cooling ------------------------------------------


_GAIN = f"{_P}hc_g0_gain_generic_1"


def test_internal_gain_shown_with_heating_on() -> None:
    at = _session()
    assert at.number_input(key=_GAIN).value == 0.3


def test_internal_gain_hidden_without_heating_and_cooling_value_passes_through() -> None:
    at = _session()
    at.checkbox(key=_SWITCH).uncheck()
    at = _run(at)
    assert _GAIN not in {w.key for w in at.number_input}
    at.number_input(key=f"{_P}house_annual_kwh").set_value(190000.0)
    at = _run(at)
    raw = _raw_profile()
    assert raw["annual_kwh"] == 190000.0
    dish = next(c for c in raw["consumers"] if c["id"] == "spueler")
    assert dish["internal_gain_factor"] == 0.3


def test_internal_gain_shown_with_cooling_only(monkeypatch) -> None:
    # The offline climate has no hourly archive: a fixed cooling year (as test_house_cooling).
    monkeypatch.setattr(
        "optimizer.house_cooling._reference_year_hourly_kw", lambda _c, _p: [0.0] * 8760
    )

    from house_config.house_cooling import default_cooling, serialize_cooling

    def _cooling_only(profile: dict) -> None:
        profile["heating_enabled"] = False
        profile["cooling_enabled"] = True
        wp = next(c for c in profile["consumers"] if c["type"] == "thermal_annual")
        wp["cooling"] = serialize_cooling(default_cooling())

    _write_profile(_cooling_only)
    at = _session()
    assert at.checkbox(key=f"{_P}house_cooling_enabled").value is True
    # Saved with heating off, the „Haus Wärme“ row is an inactive consumer: listed last.
    assert at.number_input(key=f"{_P}hc_g0_gain_generic_0").value == 0.3


# --- Basislast-Verteilung in the CSV group ---------------------------------------------------


_DIST = f"{_P}house_hist_baseload_dist"


def test_baseload_distribution_sits_in_the_csv_group_with_measured_data(tmp_path) -> None:
    from ui.house_config_historical_csv import session_keys

    dist_key = session_keys("test_home")["baseload_dist"]
    at = _session()
    assert dist_key not in {r.key for r in at.radio}, "no measured data, no distribution"
    csv_path = tmp_path / "total.csv"
    rows = [f"2024-01-01 {h:02d}:00:00;1.5" for h in range(24)]
    csv_path.write_text("timestamp;power_kw\n" + "\n".join(rows) + "\n", encoding="utf-8")
    _write_profile(lambda profile: profile.update(total_profile_csv=str(csv_path)))
    at = _session()
    history = _group(at, "history")
    assert dist_key in {r.key for r in history.radio}
    at.radio(key=dist_key).set_value("monthly")
    at = _run(at)
    assert _raw_profile()["baseload_distribution"] == "monthly"


# --- One auto-save call; obsolete parameters --------------------------------------------------


def test_one_auto_save_call_per_run(monkeypatch) -> None:
    import ui.house_config_profile_form as form

    calls: list[str] = []
    original = form._render_house_profile_save

    def _counting(**kwargs):
        calls.append(kwargs["session_scope"])
        return original(**kwargs)

    monkeypatch.setattr(form, "_render_house_profile_save", _counting)
    at = _session()
    assert calls == ["test_home"]
    at.number_input(key=f"{_P}house_annual_kwh").set_value(190000.0)
    _run(at)
    assert calls == ["test_home", "test_home"]
    assert _raw_profile()["annual_kwh"] == 190000.0


def test_no_id_button_for_an_id_that_differs_from_the_label() -> None:
    # „Geschirrspüler“ would slug to geschirrspueler; the stored id is spueler.
    at = _session()
    assert not [b for b in at.button if "id_from_label" in str(b.key)]
    assert not [b for b in at.button if b.label == "ID aus Bezeichnung übernehmen"]


def test_no_ehal_com_hints_in_consumer_and_heating_forms() -> None:
    at = _session()  # default UI modes include Live
    for name in ("consumers", "heating"):
        captions = [c.value for c in _group(at, name).caption]
        assert not [c for c in captions if "EHAL-Com" in c], captions
