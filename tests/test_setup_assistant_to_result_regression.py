"""From „Übernehmen“ of the setup assistant to a running simulation (three defects, 2026-12-21).

1. The written components lacked the required signal keys: the configuration counted as not
   migrated and the app showed the migration page instead of the result.
2. ``scripts/run_backtesting.py`` ended with a circular import (``data.market_prices`` ↔
   ``optimizer`` through ``data.price_forecast_live``) for a house without heating and battery:
   either of them loads ``optimizer`` with the configuration, in an order that works.
3. A battery without ``battery_wear`` stopped the simulation.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from runtime_store.migration.planner import plan_migration
from setup_assistant.apply import apply_proposal, default_paths
from setup_assistant.proposal import build_proposal
from setup_assistant.type_defaults import type_defaults
from tests.setup_assistant_fixtures import (
    DYNAMIC_IMPORT_IDS,
    GRID_AREA_LABELS,
    TARIFF_LABELS,
    complete_answers,
    empty_config_dir,
)

_ROOT = Path(__file__).resolve().parents[1]


def _apply(answers: dict) -> None:
    proposal = build_proposal(
        answers,
        type_defaults(),
        tariff_labels=TARIFF_LABELS,
        grid_area_labels=GRID_AREA_LABELS,
        dynamic_import_ids=DYNAMIC_IMPORT_IDS,
    )
    apply_proposal(proposal, answers=answers, created={}, paths=default_paths())


@pytest.mark.parametrize(
    "parts",
    [
        {"pv": True, "battery": True, "ev": True, "appliances": True},
        {"pv": True, "battery": False},
        {"pv": False, "battery": True},
        {"pv": False, "battery": False, "ev": True},
        {"pv": False, "battery": False},
    ],
    ids=["all", "pv", "battery", "ev", "nothing"],
)
def test_applied_configuration_needs_no_migration(tmp_path, monkeypatch, parts):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    _apply(complete_answers(**parts))
    plan = plan_migration(str(config_dir))
    assert (plan.pending_step_ids, tuple(plan.blockers)) == ((), ())


def test_batteries_of_the_assistant_carry_wear(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    answers = complete_answers()
    answers["pv_batterie"].update(has_battery="plan", capacity_kwh=None)
    _apply(answers)
    (planned,) = json.loads((config_dir / "components.json").read_text(encoding="utf-8"))[
        "batteries"
    ]
    assert planned["battery_wear"] == {"enabled": False}


def test_battery_wear_resolves_for_the_reference_scenario(tmp_path, monkeypatch):
    config_dir = empty_config_dir(tmp_path, monkeypatch)
    _apply(complete_answers())
    from house_config.scenario_resolution import resolve_live_scenario_settings
    from settings.live_scenario import get_battery_wear_cent_per_kwh

    resolved = resolve_live_scenario_settings(
        json.loads((config_dir / "config.json").read_text(encoding="utf-8")),
        backtesting_scenarios_path=str(config_dir / "backtesting_scenarios.json"),
        components_path=str(config_dir / "components.json"),
        tariffs_path=str(config_dir / "tariffs.json"),
        house_profiles_path=str(config_dir / "house_profiles.json"),
    )
    wear = get_battery_wear_cent_per_kwh(
        resolved=resolved,
        live_scenario_id="live",
        backtesting_scenarios_path=str(config_dir / "backtesting_scenarios.json"),
        capacity_kwh=10.0,
    )
    assert wear == 0.0


def test_simulation_process_starts_without_heating_and_battery(tmp_path, monkeypatch):
    """A fresh interpreter, as the UI starts it: the import order depends on the configuration."""
    empty_config_dir(tmp_path, monkeypatch)
    (tmp_path / "runtime").mkdir()
    _apply(complete_answers(battery=False))
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARNIE_")}
    env.update(
        EARNIE_ENV_PATH=str(tmp_path),
        PYTHONPATH=str(_ROOT),
        PYTHONIOENCODING="utf-8",
        PYTHONUTF8="1",
    )
    done = subprocess.run(
        [sys.executable, str(_ROOT / "scripts" / "run_backtesting.py"), "--help"],
        cwd=_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
