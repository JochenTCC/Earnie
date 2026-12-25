"""Hauskonfigurator, CSV import, Monitor and health check (review December 2026)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from streamlit.testing.v1 import AppTest

import config
from tests.test_entity_id_lock import components_env as components_env  # fixture

TZ = "Europe/Vienna"


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_CONFIG_PATH", str(tmp_path / "config"))
    monkeypatch.setattr(config, "get_planning_timezone", lambda: TZ)
    (tmp_path / "config").mkdir()
    return tmp_path / "config" / "uploads"


def _power_csv(kw: float, hours: int = 400) -> bytes:
    start = datetime(2026, 1, 1)
    rows = [f"{start + timedelta(hours=n)};{kw}" for n in range(hours)]
    return "\n".join(["timestamp;power_kw", *rows]).encode()


def test_uicfg1_a_saved_battery_keeps_its_place():
    from ui.house_config_battery_io import _replaced_in_place

    live, compare = {"id": "live"}, {"id": "vergleich"}
    renamed = {"id": "keller"}
    assert _replaced_in_place([live, compare], renamed, {"live", "keller"}) == [renamed, compare]
    assert _replaced_in_place([live, compare], {"id": "neu"}, {"neu", ""}) == [
        live, compare, {"id": "neu"},
    ]


def test_uicfg1_editing_the_first_battery_keeps_it_primary(components_env):
    from ui.house_config_entities_io import upsert_battery

    path = components_env["components"]
    spec = {
        "type": "house", "battery_capacity_kwh": 10.0, "battery_max_power_kw": 5.0,
        "battery_efficiency": 0.97, "battery_min_soc": 10.0, "battery_max_soc": 100.0,
        "inverter_id": "wr_main", "regulates_on": "grid", "battery_wear": {"enabled": False},
    }
    first = upsert_battery({**spec, "label": "Live"}, stable_id="")
    second = upsert_battery({**spec, "label": "Vergleich"}, stable_id="")
    edited = upsert_battery({**spec, "label": "Live", "battery_capacity_kwh": 12.0}, stable_id=first)
    batteries = json.loads(path.read_text(encoding="utf-8"))["batteries"]
    assert [item["id"] for item in batteries] == [edited, second]
    assert batteries[0]["battery_capacity_kwh"] == 12.0


def test_uicfg3_a_rejected_grid_file_leaves_the_stored_one(uploads):
    from ui.house_config_historical_modes import _save_signed_component_csv

    _save_signed_component_csv("p", _power_csv(-2.0), "netz.csv", role="grid")
    stored = uploads / "p_grid_netz_resampled.csv"
    before = stored.read_bytes()
    with pytest.raises(ValueError):
        _save_signed_component_csv("p", b"kaputt", "netz.csv", role="grid")
    assert stored.read_bytes() == before
    assert [path.name for path in uploads.iterdir()] == [stored.name]


def _balance_app() -> None:
    from types import SimpleNamespace

    import streamlit as st

    from ui import house_config_historical_modes as modes

    class Upload(SimpleNamespace):
        def getvalue(self):
            return self.content

    pending = st.session_state.pop("test_upload", None)

    def upload_row(label, *, path_key, ckeys):
        is_grid = path_key == keys["grid"]
        return (Upload(name="netz.csv", content=pending) if pending and is_grid else None), False

    keys = modes.session_keys("p")
    modes._render_component_upload_row = upload_row
    modes._render_balance_mode("p", keys)


def test_uicfg2_a_corrected_file_of_the_same_name_is_used(uploads):
    from house_config.consumption_csv import load_hourly_profile_csv
    from ui import house_config_historical_modes as modes

    keys = modes.session_keys("p")
    original = modes._render_component_upload_row
    try:
        app = AppTest.from_function(_balance_app, default_timeout=30)
        app.session_state[keys["pv"]] = modes.save_profile_consumption_csv(
            "p", _power_csv(1.0), "pv.csv", role="pv"
        )
        for grid_kw, load_kw in ((1.0, 2.0), (3.0, 4.0)):
            app.session_state["test_upload"] = _power_csv(grid_kw)
            app.run()
            assert not app.exception
            rows = load_hourly_profile_csv(app.session_state[keys["verbrauch"]])
            assert {value for _stamp, value in rows} == {load_kw}
    finally:
        modes._render_component_upload_row = original


def test_uicfg5_an_upload_in_a_new_profile_gets_its_own_file(monkeypatch):
    from ui import house_config_profile_csv as page

    state = {"house_profile_selected_id": "haus_a", page._scoped_key("__new__", "house_profile_label"): "Haus A"}
    monkeypatch.setattr(page.st, "session_state", state)
    monkeypatch.setattr(page, "load_house_profiles", lambda: {"profiles": {"haus_a": {}}})
    assert page._upload_profile_slug("haus_a") == "haus_a"
    assert page._upload_profile_slug("__new__") not in ("haus_a", "")


@pytest.mark.parametrize("charge_now", [True, False])
def test_uicfg6_charge_now_follows_the_raised_limit(monkeypatch, charge_now):
    from runtime_store import cockpit_inputs as store
    from ui import cockpit_inputs_panel as panel

    now = datetime(2026, 12, 25, 18, tzinfo=ZoneInfo(TZ))
    box = {"state": store.empty_state()}
    monkeypatch.setattr(panel, "_now", lambda: now)
    monkeypatch.setattr(panel, "read_state", lambda: box["state"])
    monkeypatch.setattr(panel, "_save_state", lambda state: box.update(state=state))
    monkeypatch.setattr(panel, "_bound", lambda _ev, _kind: False)
    day = {"ready_by_hour": 7, "car_available_from_hour": 17, "daily_rest_soc": 30}
    ev = {
        "id": "auto", "type": "ev",
        "charging_schedule": {"target_soc_percent": 60.0, "weekday": day, "weekend": day},
    }
    state = {panel._key("auto", "limit"): 90}
    monkeypatch.setattr(panel.st, "session_state", state)
    if charge_now:
        state[panel._key("auto", "now")] = True
        panel._on_charge_now(ev)
    panel._on_limit(ev)
    assert panel._ERROR_KEY not in state
    floor, _origin = panel.active_input(box["state"], ev, store.KIND_SOC_MIN_IMMEDIATE, now)
    assert (floor or 0) == (90 if charge_now else 0)


def _pool_app() -> None:
    import streamlit as st

    from ui.house_config_profile_thermal import _render_thermal_rc_fields

    rc = {
        "water_volume_liters": 5000.0, "setpoint_c": 35.0, "tolerance_c": 0.0,
        "heat_loss_kw_per_k": 0.0, "heating_efficiency": 0.99,
    }
    st.session_state["result"] = _render_thermal_rc_fields(
        {"type": "thermal_rc", "thermal_rc": rc}, 0, session_scope="p"
    )


def test_uicfg7_a_stored_zero_stays_zero():
    app = AppTest.from_function(_pool_app).run()
    assert not app.exception
    result = app.session_state["result"]
    result = result.get("thermal_rc", result)
    assert (result["tolerance_c"], result["heat_loss_kw_per_k"]) == (0.0, 0.0)


# --- CSV with energy counter ---------------------------------------------------------------


def _loxone_file(tmp_path, header: str, columns) -> str:
    start = datetime(2026, 1, 1)
    lines = [header]
    for n in range(4 * 24 * 20):
        stamp = start + timedelta(minutes=15 * n)
        cells = [f"{column(n):.3f}".replace(".", ",") for column in columns]
        lines.append(";".join([stamp.strftime("%d.%m.%Y;%H:%M:%S"), *cells]))
    path = tmp_path / "verbrauch.csv"
    path.write_text("\n".join(lines), encoding="latin-1")
    return str(path)


def _power(n: int) -> float:
    return 0.4 if n % 8 < 6 else 1.2


def _counter(n: int) -> float:
    blocks, rest = divmod(n, 8)
    return 100.0 + (blocks * (6 * 0.4 + 2 * 1.2) + sum(_power(k) for k in range(rest))) / 4


@pytest.mark.parametrize(
    ("header", "columns"),
    [
        ("Datum;Zeit;Counter [kWh];Leistung [kW]", (_counter, _power)),
        ("Datum;Zeit;Leistung [kW];Counter [kWh]", (_power, _counter)),
        ("Datum;Zeit;Leistung;Counter [kWh]", (_power, _counter)),
        ("Datum;Zeit;Counter [kWh]", (_counter,)),
    ],
)
def test_hcdata3_the_unit_of_the_column_that_is_read_counts(tmp_path, header, columns):
    from house_config.consumption_csv import detect_and_load_raw_series

    series = detect_and_load_raw_series(_loxone_file(tmp_path, header, columns), timezone_name=TZ)
    assert float(series.mean()) == pytest.approx(0.6, abs=0.01)


def test_hcdata2_energy_per_interval_is_refused(tmp_path):
    from house_config.consumption_csv import detect_and_load_raw_series

    path = _loxone_file(tmp_path, "Datum;Zeit;Verbrauch [kWh]", (lambda n: _power(n) / 4,))
    with pytest.raises(ValueError, match="Energie je Intervall"):
        detect_and_load_raw_series(path, timezone_name=TZ)


def test_hcdata2_a_counter_with_one_reset_is_still_read(tmp_path):
    from house_config.consumption_csv import detect_and_load_raw_series

    path = _loxone_file(
        tmp_path, "Datum;Zeit;Verbrauch [kWh]", (lambda n: _counter(n) - (90 if n > 500 else 0),)
    )
    assert float(detect_and_load_raw_series(path, timezone_name=TZ).mean()) == pytest.approx(0.6, abs=0.01)


# --- Climate cache, health check -----------------------------------------------------------


def test_hcdata4_an_interrupted_write_keeps_the_climate_file(tmp_path, monkeypatch):
    from data import open_meteo_solar_archive as archive

    path = tmp_path / "raw.json"
    archive._save_raw_to_cache(path, {"a": {"x": 1}})

    def power_cut(*_args):
        raise OSError("power cut")

    monkeypatch.setattr(archive.os, "replace", power_cut)
    with pytest.raises(OSError, match="power cut"):
        archive._save_raw_to_cache(path, {"b": {}})
    assert archive._load_raw_from_cache(path) == {"a": {"x": 1}}
    assert list(tmp_path.iterdir()) == [path]


def test_climate_bundles_in_memory_are_limited():
    from data import open_meteo_solar_archive as archive

    archive.clear_open_meteo_bundle_mem_cache()
    try:
        for n in range(50):
            archive._remember_bundle(f"day{n}", 1, None)
        assert len(archive._bundle_mem_cache) == archive._BUNDLE_MEM_MAX
        assert "day49" in archive._bundle_mem_cache
    finally:
        archive.clear_open_meteo_bundle_mem_cache()


def test_hcdata7_the_health_check_asks_the_port_in_use(tmp_path, monkeypatch):
    from scripts.container_healthcheck import streamlit_health_url
    from ui.streamlit_server import store_served_port

    monkeypatch.setenv("EARNIE_RUNTIME_PATH", str(tmp_path))
    monkeypatch.delenv("EARNIE_UI_STREAMLIT_PORT", raising=False)
    assert ":8501/" in streamlit_health_url()
    store_served_port(8600)
    assert ":8600/" in streamlit_health_url()
    monkeypatch.setenv("EARNIE_UI_STREAMLIT_PORT", "8502")
    assert ":8502/" in streamlit_health_url()


# --- Monitor -------------------------------------------------------------------------------


@pytest.mark.parametrize("now_hour", [3, 8, 14])
def test_uilive2_one_walk_gives_the_same_cycles(monkeypatch, now_hour):
    from data import planning_window
    from ui import chart_context

    now = datetime(2026, 11, 5, now_hour, tzinfo=ZoneInfo(TZ))
    earliest = (now - timedelta(days=200)).replace(tzinfo=None)
    monkeypatch.setattr(config, "get", lambda key, cast=None: {"LATITUDE": 47.4, "LONGITUDE": 9.7}[key])
    monkeypatch.setattr(config, "get_planning_timezone", lambda: TZ)
    monkeypatch.setattr(
        chart_context.optimization_history, "earliest_replay_completed_at", lambda: earliest
    )
    steps = []
    real = planning_window._shift_sunrise_anchors_back
    monkeypatch.setattr(
        planning_window, "_shift_sunrise_anchors_back",
        lambda *args: steps.append(1) or real(*args),
    )
    cycles = chart_context.s2_navigable_cycles(now)
    assert len(steps) <= 201
    assert chart_context.max_sunrise_cycle_offset(now) == len(cycles) - 1
    for offset in (0, 1, 7, 100, len(cycles) - 1):
        window = planning_window.compute_ui_chart_window(now, 47.4, 9.7, TZ, cycle_offset=offset)
        assert cycles[offset] == (offset, window.sa0)
    beyond = planning_window.compute_ui_chart_window(now, 47.4, 9.7, TZ, cycle_offset=len(cycles))
    assert beyond.sa0.replace(tzinfo=None) < earliest


def test_uilive6_the_energy_flow_reads_the_soc_itself(monkeypatch):
    from ui import sankey

    values, seen = iter([50.0, 62.0]), []
    monkeypatch.setattr(sankey.ehal_live, "read_ess_soc", lambda: next(values))
    monkeypatch.setattr(sankey, "_render_live_power_flow_body", seen.append)
    sankey.render_live_power_flow.__wrapped__()
    sankey.render_live_power_flow.__wrapped__()
    assert seen == [50.0, 62.0]
