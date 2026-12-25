"""Regression tests for the config and migration findings of the review of December 2026.

CONF-3: filter start at midnight. CONF-8: EV without charging power. CONF-10: import on the
error page. CONF-2: ``tests/apptest/test_pool_filter_name_apptest.py``.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from runtime_store.migration.chain import apply_chain
from runtime_store.migration.io_util import load_pack_docs
from runtime_store.migration.registry import STEPS
from runtime_store.migration.runner import MigrationError, run_migration

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "migration"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _answers(docs: dict) -> dict:
    """Any valid answer for every question of the chain."""
    answers: dict = {}
    for _round in range(5):
        chain = apply_chain(docs, answers, STEPS)
        for q in chain.questions:
            answers.setdefault(q.id, q.choices[0] if q.kind == "choice" else 20.0)
    assert not chain.blockers, chain.blockers
    return answers


def _workspace(tmp_path: Path, fixture: str) -> Path:
    config = tmp_path / "config"
    shutil.copytree(FIXTURES / fixture, config)
    (tmp_path / "runtime").mkdir()
    for name in ("grid_fees.json", "tariffs.json"):
        if not (config / name).exists():
            shutil.copy(ROOT / "share" / "config" / name, config / name)
    return config


def _env(config: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("EARNIE_")}
    return env | {
        "EARNIE_ENV_PATH": str(config.parent),
        "EARNIE_CONFIG_PATH": str(config),
        "EARNIE_RUNTIME_PATH": str(config.parent / "runtime"),
        "EARNIE_DOTENV_PATH": str(config.parent / ".env"),
        "EARNIE_OFFLINE": "1",
        "PYTHONUTF8": "1",
        "PYTHONPATH": str(ROOT),
    }


def _python(code: str, config: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(code), *args],
        cwd=ROOT, env=_env(config), capture_output=True, text=True, encoding="utf-8",
        timeout=120,
    )


# --- CONF-10 ------------------------------------------------------------------------------


def test_conf10_error_page_can_import_a_pack(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    (tmp_path / "runtime").mkdir()
    assert _python("from runtime_store import bootstrap; bootstrap.run()", config).returncode == 0
    path = config / "backtesting_scenarios.json"
    doc = _read(path)
    doc["scenarios"][0]["settings"]["battery_ids"] = ["not_there"]
    path.write_text(json.dumps(doc), encoding="utf-8")
    page = _python(
        """
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_file("app.py").run(timeout=60)
        print("EXCEPTIONS", [e.value for e in at.exception])
        print("ERRORS", [e.value for e in at.error])
        print("UPLOADERS", len(at.get("file_uploader")))
        """,
        config,
    )
    assert "EXCEPTIONS []" in page.stdout, page.stdout + page.stderr
    assert "Die Konfiguration kann nicht geladen werden" in page.stdout
    assert "UPLOADERS 1" in page.stdout


# --- CONF-8 -------------------------------------------------------------------------------


def _pack_with_ev_power(tmp_path: Path, power) -> Path:
    config = _workspace(tmp_path, "v4_pre_topology")
    path = config / "house_profiles.json"
    house = _read(path)
    profiles = house["profiles"]
    for profile in profiles.values() if isinstance(profiles, dict) else profiles:
        for consumer in profile["consumers"]:
            if consumer.get("type") == "ev":
                consumer.pop("nominal_power_kw", None)
                consumer.pop("min_power_kw", None)
                if power is not None:
                    consumer["nominal_power_kw"] = power
    path.write_text(json.dumps(house), encoding="utf-8")
    return config


@pytest.mark.parametrize("power", [0, None])
def test_conf8_ev_without_power_is_asked_for(tmp_path, power):
    config = _pack_with_ev_power(tmp_path, power)
    before = load_pack_docs(config)
    chain = apply_chain(before, {}, STEPS)
    asked = [q for q in chain.questions if q.id.startswith("dm6.wallboxes.nominal_power_kw.")]
    assert len(asked) == 1 and asked[0].required and asked[0].kind == "number"
    others = {
        q.id: q.choices[0] if q.kind == "choice" else 20.0
        for q in chain.questions if q is not asked[0]
    }

    with pytest.raises(MigrationError, match="Fehlende Antworten"):
        run_migration(config, others)
    with pytest.raises(MigrationError, match="über 0"):
        run_migration(config, others | {asked[0].id: 0.0})
    assert load_pack_docs(config) == before

    run_migration(config, others | {asked[0].id: 3.68})
    wallbox = _read(config / "components.json")["wallboxes"][0]
    assert wallbox["max_current_a"] * wallbox["voltage_v"] * wallbox["phases"] == pytest.approx(3680)


def test_conf8_ev_with_power_is_not_asked_for(tmp_path):
    chain = apply_chain(load_pack_docs(_workspace(tmp_path, "v4_pre_topology")), {}, STEPS)
    assert not [q for q in chain.questions if q.id.startswith("dm6.wallboxes")]


def test_conf8_validation_reads_the_wallboxes():
    from runtime_store.migration.validate import validate_migrated_docs

    box = {"id": "w", "voltage_v": 230.0, "phases": 1, "min_current_a": 0.0,
           "max_current_a": 0.0, "ehal_bindings": {}}
    docs = {"components.json": {"earnie_data_model": 6, "batteries": [], "inverters": [],
                                "pv_systems": [], "wallboxes": [box]}}
    with pytest.raises(ValueError, match="max_current_a muss > 0"):
        validate_migrated_docs(docs)


# --- CONF-3 -------------------------------------------------------------------------------


@pytest.mark.parametrize(("schedule", "start", "duration"), [
    ({"start_hour": 0, "duration_h": 3.0}, 0, 3.0),
    ({"start_hour": 12, "duration_h": 3.0}, 12, 3.0),
    (None, 10, 4.0),
])
def test_conf3_filter_window_keeps_midnight(schedule, start, duration):
    from house_config.migrate_pool_filter import promote_pool_filter_milp

    house = {"profiles": [{"id": "h", "consumers": [
        {"id": "pool_filter", "type": "generic", "schedule": schedule}
    ]}]}
    out, changed, _warnings = promote_pool_filter_milp(house)
    assert changed
    fallback = out["profiles"][0]["consumers"][0]["filter_schedule"]["config_fallback"]
    assert fallback == {"native_start_hour": start, "native_duration_hours": duration}
