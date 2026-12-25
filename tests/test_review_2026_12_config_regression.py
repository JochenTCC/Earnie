"""Regression tests for the config and migration findings of the review of December 2026.

CONF-1 / 9: a killed migration or pack import is undone at the next start.
CONF-3: filter start at midnight. CONF-4: file mode and fsync. CONF-5: plant bindings.
CONF-6: text for a battery efficiency above 0.97. CONF-7: change of the hub.
CONF-8: EV without charging power. CONF-10: import on the error page.
CONF-2: ``tests/apptest/test_pool_filter_choice_apptest.py`` and the Loxone import here.
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from runtime_store import config_write
from runtime_store.migration.chain import apply_chain
from runtime_store.migration.io_util import load_pack_docs, replace_pack_docs
from runtime_store.migration.registry import STEPS
from runtime_store.migration.runner import MigrationError, run_migration

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "migration"
posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX file modes / SIGKILL")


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


# Kills its own process right after the live file argv[2] was replaced.
_KILL_PATCH = """
import json, os, signal, sys
from pathlib import Path
root, last = Path(sys.argv[1]).resolve(), sys.argv[2]
real = os.replace
def replace(src, dst, *a, **k):
    real(src, dst, *a, **k)
    if Path(dst).resolve() == root / last:
        os.kill(os.getpid(), signal.SIGKILL)
os.replace = replace
"""
_KILLED_MIGRATION = _KILL_PATCH + """
from runtime_store.migration.runner import run_migration
run_migration(root, json.loads(sys.argv[3]))
"""


# --- CONF-1 -------------------------------------------------------------------------------


@posix_only
@pytest.mark.parametrize(
    "fixture", ["v4_pre_topology", "v4_pre_tariff_track", "v5_pre_heating_systems"]
)
def test_conf1_killed_migration_is_undone_and_can_run_again(tmp_path, fixture):
    source = _workspace(tmp_path / "source", fixture)
    before = load_pack_docs(source)
    answers = _answers(before)
    expected_dir = _workspace(tmp_path / "expected", fixture)
    report = run_migration(expected_dir, answers)
    expected = load_pack_docs(expected_dir)
    # Every position in the write order but the last leaves a mixed set; three show it.
    names = list(report.written_files)
    for name in {names[0], names[len(names) // 2], names[-2]}:
        config = _workspace(tmp_path / f"kill_{name}", fixture)
        killed = _python(_KILLED_MIGRATION, config, str(config), name, json.dumps(answers))
        assert killed.returncode == -9, killed.stderr
        assert load_pack_docs(config) != before

        notice = config_write.restore_interrupted_write(config)

        assert notice and "Konfigurations-Migration wurde unterbrochen" in notice
        assert load_pack_docs(config) == before
        assert not (config / config_write.MARKER_NAME).exists()
        assert config_write.consume_restore_notice(config) == notice
        assert config_write.consume_restore_notice(config) is None
        run_migration(config, answers)
        assert load_pack_docs(config) == expected


@posix_only
def test_conf1_process_start_restores_before_the_gate(tmp_path):
    config = _workspace(tmp_path, "v4_pre_topology")
    before = load_pack_docs(config)
    answers = json.dumps(_answers(before))
    assert _python(_KILLED_MIGRATION, config, str(config), "components.json", answers).returncode == -9

    start = _python(
        "from runtime_store.config_load import load_config_or_exit; load_config_or_exit()", config
    )

    # The normal migration is offered again, not a blocker about a half-written set.
    assert start.returncode == 1
    assert "Konfiguration muss zuerst migriert werden" in start.stderr
    assert "Blocker" not in start.stderr
    assert load_pack_docs(config) == before


def test_conf1_incomplete_backup_stops_the_start(tmp_path):
    config = tmp_path / "config"
    (config / "backups" / "b").mkdir(parents=True)
    (config / config_write.MARKER_NAME).write_text(
        json.dumps({"label_de": "Der Import", "backup": "backups/b",
                    "saved": ["config.json"], "created": []}),
        encoding="utf-8",
    )
    with pytest.raises(config_write.ConfigWriteError, match="fehlen config.json"):
        config_write.restore_interrupted_write(config)
    assert (config / config_write.MARKER_NAME).exists()


def test_conf1_running_write_is_not_undone(tmp_path, monkeypatch):
    """A marker with the lock held belongs to a live writer (UI writes, daemon starts)."""
    config = tmp_path / "config"
    config.mkdir()
    (config / "config.json").write_text('{"old": 1}', encoding="utf-8")
    monkeypatch.setattr(config_write, "LOCK_TIMEOUT_SEC", 0.2)
    backup = config_write.new_backup_dir(config, "pre-test")
    with config_write.config_write(
        config, ["config.json"], backup_dir=backup, label_de="Der Test"
    ):
        (config / "config.json").write_text('{"new": 1}', encoding="utf-8")
        with pytest.raises(config_write.ConfigWriteError, match="anderen Vorgang"):
            config_write.restore_interrupted_write(config)
    assert _read(config / "config.json") == {"new": 1}
    assert config_write.restore_interrupted_write(config) is None


def test_conf1_error_puts_the_old_files_back(tmp_path):
    config = tmp_path / "config"
    config.mkdir()
    (config / "config.json").write_text('{"old": 1}', encoding="utf-8")
    backup = config_write.new_backup_dir(config, "pre-test")
    with pytest.raises(OSError, match="disk full"):
        with config_write.config_write(
            config, ["config.json", "user_grid_fees.json"], backup_dir=backup,
            label_de="Der Test",
        ):
            (config / "config.json").write_text('{"new": 1}', encoding="utf-8")
            (config / "user_grid_fees.json").write_text("{}", encoding="utf-8")
            raise OSError("disk full")
    assert _read(config / "config.json") == {"old": 1}
    assert not (config / "user_grid_fees.json").exists()
    assert not (config / config_write.MARKER_NAME).exists()


# --- CONF-9 -------------------------------------------------------------------------------


@posix_only
def test_conf9_killed_import_is_undone_and_backs_up_first(tmp_path):
    prepare = """
    import sys
    from pathlib import Path
    from runtime_store import bootstrap
    bootstrap.run()
    from runtime_store.config_pack import build_config_pack_bytes
    from runtime_store.persist_paths import resolve_uploads_dir
    uploads = Path(resolve_uploads_dir()); uploads.mkdir(parents=True, exist_ok=True)
    (uploads / "load.csv").write_text("pack")
    Path(sys.argv[1]).write_bytes(build_config_pack_bytes())
    (uploads / "load.csv").write_text("live")
    """
    config = tmp_path / "config"
    config.mkdir()
    (tmp_path / "runtime").mkdir()
    pack = tmp_path / "pack.zip"
    done = _python(prepare, config, str(pack))
    assert done.returncode == 0, done.stderr
    # A live value that the pack does not have.
    doc = _read(config / "components.json") | {"note": "live"}
    (config / "components.json").write_text(json.dumps(doc), encoding="utf-8")
    before = {p.name: p.read_bytes() for p in config.glob("*.json")}

    code = _KILL_PATCH + """
from runtime_store.config_pack import import_config_pack_bytes
import_config_pack_bytes(Path(sys.argv[3]).read_bytes())
"""
    killed = _python(code, config, str(config), "tariffs.json", str(pack))
    assert killed.returncode == -9, killed.stderr
    assert (config / "components.json").read_bytes() != before["components.json"]

    start = _python("from runtime_store import bootstrap; bootstrap.run()", config)
    assert start.returncode == 0, start.stderr
    assert {p.name: p.read_bytes() for p in config.glob("*.json")} == before

    ok = _python(code, config, str(config), "none", str(pack))
    assert ok.returncode == 0, ok.stderr
    newest = sorted((config / "backups").glob("pre-import-*"))[-1]
    assert (newest / "components.json").read_bytes() == before["components.json"]
    assert next(newest.rglob("load.csv")).read_text() == "live"


# --- CONF-10 ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "content"),
    [("backtesting_scenarios.json", None), ("tariffs.json", "")],
    ids=["value the loader refuses", "invalid JSON"],
)
def test_conf10_error_page_can_import_a_pack(tmp_path, name, content):
    config = tmp_path / "config"
    config.mkdir()
    (tmp_path / "runtime").mkdir()
    assert _python("from runtime_store import bootstrap; bootstrap.run()", config).returncode == 0
    if content is None:
        doc = _read(config / name)
        doc["scenarios"][0]["settings"]["battery_ids"] = ["not_there"]
        content = json.dumps(doc)
    (config / name).write_text(content, encoding="utf-8")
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


# --- CONF-3, 4, 5, 6 ----------------------------------------------------------------------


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


@posix_only
def test_conf4_migration_keeps_the_mode_and_syncs(tmp_path, monkeypatch):
    import settings.json_io as json_io

    path = tmp_path / "components.json"
    path.write_text("{}", encoding="utf-8")
    path.chmod(0o644)
    calls: list[str] = []
    real_sync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(json_io.os, "fsync", lambda fd: (calls.append("fsync"), real_sync(fd)))
    monkeypatch.setattr(
        json_io.os, "replace", lambda a, b: (calls.append("replace"), real_replace(a, b))
    )
    replace_pack_docs(tmp_path, {"components.json": {"new": 1}})
    assert _read(path) == {"new": 1}
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert calls == ["fsync", "replace"]


def _plant_pack(battery_value: str | None) -> tuple[dict, dict]:
    bindings = {} if battery_value is None else {"ess.b.sens_ess_soc": battery_value}
    house = {"plant": {"ehal_bindings": {"sens_ess_soc": "M_SOC"}}, "profiles": []}
    return house, {"batteries": [{"id": "b", "ehal_bindings": bindings}]}


@pytest.mark.parametrize("held", [None, "", "M_SOC"])
def test_conf5_plant_binding_moves_into_an_empty_key(held):
    from runtime_store.migrate_v4 import migrate_plant_ess_to_components

    house, components, _changed = migrate_plant_ess_to_components(*_plant_pack(held))
    assert components["batteries"][0]["ehal_bindings"]["ess.b.sens_ess_soc"] == "M_SOC"
    assert "sens_ess_soc" not in house["plant"]["ehal_bindings"]


def test_conf5_two_names_for_one_signal_stop_the_step():
    from runtime_store.migrate_v4 import MigrateV4Error, migrate_plant_ess_to_components

    with pytest.raises(MigrateV4Error, match="M_SOC.*M_OTHER"):
        migrate_plant_ess_to_components(*_plant_pack("M_OTHER"))


@pytest.mark.parametrize(("old", "same"), [(0.90, True), (0.98, False)])
def test_conf6_todo_names_a_lower_efficiency(old, same):
    from house_config.migrate_conversion_efficiency import (
        migrate_components_conversion_efficiency,
    )
    from runtime_store.migration.steps.conversion_efficiency import manual_todos

    before = {"inverters": [{"id": "wr"}],
              "batteries": [{"id": "b", "inverter_id": "wr", "battery_efficiency": old}]}
    after, _changed = migrate_components_conversion_efficiency(before)
    text = manual_todos({"components.json": before}, {"components.json": after})[0].text_de
    assert ("Produkt bleibt gleich" in text) is same
    assert ("rechnet jetzt mit 0,970 statt 0,980" in text) is not same


# --- CONF-7, CONF-2 (Loxone import) -------------------------------------------------------


def test_conf7_change_to_loxone_leaves_nothing_pending(monkeypatch):
    import ui.ehal_connection as connection
    import ui.house_config_entities_io as entities

    components = {"inverters": [], "batteries": [
        {"id": "b", "control": "full", "ehal_bindings": {"ess.b.sens_ess_soc": "x"}}
    ]}
    order: list = []
    monkeypatch.setattr(entities, "_load_components_document", lambda: components)
    monkeypatch.setattr(
        entities, "_save_components_document", lambda doc: order.append(("components", doc))
    )
    monkeypatch.setattr(connection, "load_main_config", lambda: {"ehal": {"backend": "ha"}})
    monkeypatch.setattr(connection, "save_main_config", lambda doc: order.append(("config", doc)))
    connection.persist_ehal_backend("loxone")
    assert [name for name, _doc in order] == ["components", "config"]
    saved = order[0][1]["batteries"][0]["ehal_bindings"]
    assert "ess.b.set_ess_mode" in saved and saved["ess.b.sens_ess_soc"] == "x"


def test_conf2_loxone_import_creates_a_complete_filter():
    from house_config.migrate_pool_filter import needs_pool_filter_migration
    from integrations.greenfield_match import EntityMatch
    from integrations.loxone_greenfield_import import apply_typed_matches

    house = {"profiles": {"h": {"id": "h", "consumers": []}}}
    matches = [
        EntityMatch("generic", "generic", "a", "Pool Filter", {}),
        EntityMatch("pool_filter", "generic", "b", "Filterpumpe", {}),
    ]
    out = apply_typed_matches(house, matches, profile_id="h")
    ids = [c["id"] for c in out["profiles"]["h"]["consumers"]]
    assert ids == ["pool_filter_2", "pool_filter"]
    assert not needs_pool_filter_migration(out)
