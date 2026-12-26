"""Regressions for the decided findings of the December 2026 review."""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

import config
from house_config.entity_resolution import strip_assets_for_reference
from scripts import startup_checks
from simulation.backtesting_fingerprint import compute_backtesting_fingerprint
from simulation.monthly_fees import fee_breakdown_from_params
from ui import backtesting_runner
from ui.cockpit_status import NO_PLAN_MISSING, StatusFacts, cockpit_status

REPO_ROOT = Path(__file__).resolve().parents[1]


# --- Scenario Explorer: a log belongs to the plant it was computed with ----------------------

_PLANT = {
    "pv_kwp": 8.0,
    "_house_profile": {
        "id": "home",
        "label": "Haus",
        "annual_kwh": 4000.0,
        "ha_fail_safe_values": {"x": 1},
        "consumers": [{"id": "wp", "label": "WP", "annual_kwh": 3000.0, "ehal_bindings": {"a": "b"}}],
    },
    "_planning_flex_consumers": [{"id": "wp", "nominal_power_kw": 2.0}],
    "_planning_inverters": [{"id": "wr", "label": "WR", "efficiency": 0.97, "id_locked": True}],
}


def _fingerprint_after(change) -> str:
    settings = copy.deepcopy(_PLANT)
    change(settings)
    return compute_backtesting_fingerprint(["live"], {"live": settings})


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s["_house_profile"].update(annual_kwh=8000.0),
        lambda s: s["_house_profile"]["consumers"].clear(),
        lambda s: s["_house_profile"]["consumers"][0].update(annual_kwh=4500.0),
        lambda s: s["_planning_flex_consumers"][0].update(nominal_power_kw=3.0),
        lambda s: s["_planning_inverters"][0].update(efficiency=0.8),
    ],
    ids=["house", "consumer removed", "heating", "heat pump power", "inverter"],
)
def test_changed_plant_makes_the_se_log_outdated(change):
    assert _fingerprint_after(change) != _fingerprint_after(lambda s: None)


@pytest.mark.parametrize(
    "change",
    [
        lambda s: s["_house_profile"].update(label="Neuer Name"),
        lambda s: s["_house_profile"].update(ha_fail_safe_values={"x": 2}),
        lambda s: s["_house_profile"]["consumers"][0].update(ehal_bindings={}),
        lambda s: s["_planning_inverters"][0].update(label="Neu", id_locked=False),
        # Written into the loaded profile at the first use, not a change of the configuration.
        lambda s: s["_house_profile"].update(baseload_kwh=714.6, consumer_kwh=3285.4, baseload_min_kwh=80.0),
    ],
    ids=["house name", "fail-safe", "binding", "inverter name", "derived base load"],
)
def test_names_and_connections_keep_the_se_log_current(change):
    assert _fingerprint_after(change) == _fingerprint_after(lambda s: None)


# --- Scenario Explorer: no feed-in contract without feed-in ----------------------------------


def _spec(supplier: str, fee: float) -> dict:
    return {"id": supplier, "supplier_id": supplier, "monthly_fee_eur": fee, "prices_include_vat": True}


def test_historisch_pays_no_fee_of_the_feed_in_supplier():
    params = {
        "pv_kwp": 8.0,
        "_import_tariff_spec": _spec("import_co", 2.99),
        "_export_tariff_spec": _spec("export_co", 4.79),
    }
    assert fee_breakdown_from_params(params).supplier_monthly_eur == pytest.approx(7.78)
    historical = strip_assets_for_reference(params)
    assert fee_breakdown_from_params(historical).supplier_monthly_eur == pytest.approx(2.99)


def test_battery_alone_keeps_the_feed_in_contract():
    params = {
        "battery_capacity_kwh": 5.0,
        "_import_tariff_spec": _spec("import_co", 2.99),
        "_export_tariff_spec": _spec("export_co", 4.79),
    }
    assert fee_breakdown_from_params(params).supplier_monthly_eur == pytest.approx(7.78)


def test_one_supplier_for_both_directions_is_unchanged():
    same = {"_import_tariff_spec": _spec("one", 4.79), "_export_tariff_spec": _spec("one", 4.79)}
    assert fee_breakdown_from_params(same).supplier_monthly_eur == pytest.approx(4.79)


# --- Scenario Explorer: workers fit into the free memory --------------------------------------


@pytest.mark.parametrize(
    "free_mb,workers",
    [(None, 7), (16000, 7), (0, 1)],
)
def test_worker_count_is_capped_by_free_memory(monkeypatch, free_mb, workers):
    monkeypatch.setattr("ui.backtesting_runner.os.cpu_count", lambda: 8)
    monkeypatch.setattr(backtesting_runner, "available_memory_mb", lambda: free_mb)
    assert backtesting_runner.auto_backtesting_workers(10) == workers


def test_two_workers_need_the_memory_of_two(monkeypatch):
    monkeypatch.setattr("ui.backtesting_runner.os.cpu_count", lambda: 8)
    need = 2 * backtesting_runner.WORKER_MEMORY_MB + backtesting_runner.RESERVED_MEMORY_MB
    monkeypatch.setattr(backtesting_runner, "available_memory_mb", lambda: need)
    assert backtesting_runner.auto_backtesting_workers(10) == 2
    monkeypatch.setattr(backtesting_runner, "available_memory_mb", lambda: need - 1)
    assert backtesting_runner.auto_backtesting_workers(10) == 1


def test_free_memory_respects_the_container_limit(tmp_path):
    (tmp_path / "meminfo").write_text("MemTotal: 4096000 kB\nMemAvailable: 2048000 kB\n")
    (tmp_path / "memory.max").write_text("1073741824\n")
    (tmp_path / "memory.current").write_text("805306368\n")
    (tmp_path / "memory.stat").write_text("anon 1\ninactive_file 268435456\n")  # file cache
    read = backtesting_runner.available_memory_mb
    assert read(meminfo=tmp_path / "meminfo", cgroup=tmp_path) == 512
    (tmp_path / "memory.max").write_text("max\n")
    assert read(meminfo=tmp_path / "meminfo", cgroup=tmp_path) == 2000
    assert read(meminfo=tmp_path / "missing", cgroup=tmp_path) is None


# --- start check of the live scenario ---------------------------------------------------------


@pytest.fixture
def live_pack(tmp_path, monkeypatch):
    """Copies of the plant files, writable by the test."""
    paths = {}
    for name, env in (
        ("components.json", "EARNIE_COMPONENTS_PATH"),
        ("house_profiles.json", "EARNIE_HOUSE_PROFILES_PATH"),
        ("backtesting_scenarios.json", "EARNIE_BACKTESTING_SCENARIOS_PATH"),
    ):
        source = REPO_ROOT / "tests" / "fixtures" / "backtesting" / name
        paths[name] = tmp_path / name
        paths[name].write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        monkeypatch.setenv(env, str(paths[name]))
    monkeypatch.setenv("EARNIE_STRICT_TARIFF_VALIDATE", "1")

    def edit(name: str, change) -> None:
        doc = json.loads(paths[name].read_text(encoding="utf-8"))
        change(doc)
        paths[name].write_text(json.dumps(doc), encoding="utf-8")

    edit("house_profiles.json", lambda d: d.setdefault("plant", {}).update(
        grid_meter={"at_house_connection": True, "single_tariff": True}))
    return edit


def _live_settings(doc: dict) -> dict:
    from house_config.scenario_resolution import get_live_scenario_id

    live_id = get_live_scenario_id(config.CONFIG._raw_config)
    return next(s for s in doc["scenarios"] if s["id"] == live_id)["settings"]


def _second_battery(doc: dict) -> None:
    first = doc["batteries"][0]
    bindings = {k.replace(f"ess.{first['id']}.", "ess.variant."): v for k, v in first["ehal_bindings"].items()}
    doc["batteries"].append({**first, "id": "variant", "label": "Variante", "ehal_bindings": bindings})


def test_start_check_runs_and_accepts_a_legal_plant(live_pack, caplog):
    with caplog.at_level("INFO"):
        startup_checks.run_live_scenario_entity_check_on_startup()
    assert "Live-Topology-Startup-Prüfung: OK" in caplog.text


def test_start_check_refuses_two_tariffs(live_pack, caplog):
    live_pack("house_profiles.json", lambda d: d["plant"]["grid_meter"].update(single_tariff=False))
    with pytest.raises(SystemExit):
        startup_checks.run_live_scenario_entity_check_on_startup()
    assert "müssen beide true sein" in caplog.text


def test_start_check_refuses_two_controllers(live_pack, caplog):
    live_pack("components.json", _second_battery)
    live_pack("backtesting_scenarios.json", lambda d: _live_settings(d)["battery_ids"].append("variant"))
    with pytest.raises(SystemExit):
        startup_checks.run_live_scenario_entity_check_on_startup()
    assert "mehr als ein geschlossener Regler" in caplog.text


def test_battery_of_another_scenario_does_not_count(live_pack):
    live_pack("components.json", _second_battery)
    startup_checks.run_live_scenario_entity_check_on_startup()


@pytest.mark.parametrize("key", ["battery_ids", "pv_system_ids"])
def test_house_without_battery_or_pv_starts(live_pack, key):
    live_pack("backtesting_scenarios.json", lambda d: _live_settings(d).update({key: []}))
    startup_checks.run_live_scenario_entity_check_on_startup()


def test_start_check_accepts_the_shipped_example_plant(monkeypatch):
    """Two house batteries in components.json, one of them for a comparison scenario."""
    share = REPO_ROOT / "share" / "config"
    for name in ("components", "house_profiles", "backtesting_scenarios"):
        monkeypatch.setenv(f"EARNIE_{name.upper()}_PATH", str(share / f"{name}.example.json"))
    startup_checks.run_live_topology_check_on_startup()


# --- Cockpit: Silent mode ---------------------------------------------------------------------


def _facts(**kwargs) -> StatusFacts:
    base = {"connected": True, "absent": True, "no_plan": None, "slots": (), "silent": True}
    return StatusFacts(now=datetime(2026, 12, 25, 12, tzinfo=timezone.utc), **{**base, **kwargs})


def test_silent_mode_states_that_nothing_is_controlled():
    status = cockpit_status(_facts())
    assert status.rule == "silent"
    assert status.sentence == "Earnie beobachtet nur und steuert nichts (Silent)."


def test_silent_mode_hides_neither_a_lost_connection_nor_a_missing_plan():
    assert cockpit_status(_facts(connected=False)).rule == "connection_lost"
    assert cockpit_status(_facts(no_plan=NO_PLAN_MISSING)).rule == "plan_missing"


# --- Docker: Earnie comes back after a reboot -------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "docker/compose/synology_productive.yml",
        "docker/compose/proxmox_productive.yml",
        "docker/compose/loxberry_productive.yml",
        "packaging/loxberry/data/docker/docker-compose.yml",
    ],
)
def test_productive_compose_restarts_after_a_reboot(path):
    text = (REPO_ROOT / path).read_text(encoding="utf-8")
    assert "    restart: unless-stopped\n" in text
    assert "restart: on-failure" not in text
