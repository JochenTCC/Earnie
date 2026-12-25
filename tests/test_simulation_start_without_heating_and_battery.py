"""The simulation process starts for a house without heating and battery (defect of 2.8.0).

``scripts/run_backtesting.py`` ended with a circular import: ``data.market_prices`` →
``data.ols_forecaster`` → ``optimizer`` → ``data.price_forecast_live`` → ``data.market_prices``.
Heating or a battery load ``optimizer`` together with the configuration, in an order that works.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.fixtures.backtesting_fixtures import FIXTURE_CONFIG_ENV, FIXTURES_ROOT

_ROOT = Path(__file__).resolve().parents[1]


def _write_house(config_dir: Path, *, heating: bool, battery: bool) -> None:
    """The fixture house with only the live scenario, reduced to the requested parts."""
    config_dir.mkdir()
    docs = {
        name: json.loads((FIXTURES_ROOT / name).read_text(encoding="utf-8"))
        for name in FIXTURE_CONFIG_ENV.values()
    }
    scenarios = docs["backtesting_scenarios.json"]
    scenarios["scenarios"] = [s for s in scenarios["scenarios"] if s["id"] == "live"]
    if not battery:
        docs["components.json"]["batteries"] = []
        scenarios["scenarios"][0]["settings"]["battery_ids"] = []
    if not heating:
        docs["components.json"]["heating_systems"] = []
        (profile,) = docs["house_profiles.json"]["profiles"]
        profile["consumers"] = []
        profile["heating_enabled"] = False
        del profile["thermal"]  # reading it loads ``optimizer`` early and hides the defect
    for name, doc in docs.items():
        (config_dir / name).write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize(
    ("heating", "battery"),
    [(False, False), (True, False), (False, True)],
    ids=["neither", "heating", "battery"],
)
def test_simulation_process_starts(tmp_path, heating, battery):
    """A fresh interpreter, as the UI starts it: the import order depends on the configuration."""
    config_dir = tmp_path / "config"
    _write_house(config_dir, heating=heating, battery=battery)
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARNIE_")}
    env.update({key: str(config_dir / name) for key, name in FIXTURE_CONFIG_ENV.items()})
    env.update(
        EARNIE_GRID_FEES_PATH=str(FIXTURES_ROOT / "grid_fees.json"),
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
