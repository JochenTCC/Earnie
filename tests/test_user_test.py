"""User test environment (SetupAssistant P8): folder rules, storing, numbers, reset, results.

All houses and places here are invented; the tests work in ``tmp_path`` only.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from runtime_store import user_test
from runtime_store.user_test import UserTestError
from scripts import run_user_test, user_test_calculate, user_test_results
from setup_assistant.comparisons import VKW_COMPARISON
from setup_assistant.proposal import build_proposal
from setup_assistant.type_defaults import type_defaults
from tests.setup_assistant_fixtures import (
    DYNAMIC_IMPORT_IDS,
    GRID_AREA_LABELS,
    TARIFF_LABELS,
    complete_answers,
)

_NOW = datetime(2027, 1, 14, 10, 0, tzinfo=timezone.utc)
_PLACE = "Musterdorf"


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    path = user_test.prepare_root(tmp_path / "test")
    monkeypatch.setenv("EARNIE_USER_TEST_ROOT", str(path))
    monkeypatch.setenv("EARNIE_USER_TEST_COMMIT", "abc1234")
    monkeypatch.setenv("EARNIE_ENV_PATH", str(path / "workspace"))
    return path


def _fill(root: Path) -> None:
    """A person after „Übernehmen“: consent, answers and configuration."""
    user_test.record_consent(root, now=_NOW - timedelta(hours=1))
    config = root / "workspace" / "config"
    answers = complete_answers()
    answers["haus"].update(
        place_query=f"Testweg 5, {_PLACE}",
        place_label=f"{_PLACE}, Bezirk {_PLACE}, Vorarlberg",
        latitude=47.41427,
        longitude=9.74195,
    )
    docs = {
        "setup_assistant.json": {"answers": answers, "created": {"profile_id": "haus_musterdorf"}},
        "config.json": {"live_scenario_id": "live"},
        "house_profiles.json": {
            "profiles": [
                {
                    "id": "haus_musterdorf",
                    "label": f"Haus {_PLACE}",
                    "latitude": 47.41427,
                    "longitude": 9.74195,
                    "annual_kwh": 4200.0,
                }
            ]
        },
        "components.json": {"batteries": [{"id": "batterie", "label": f"Akku {_PLACE}"}]},
        "backtesting_scenarios.json": {
            "scenarios": [
                {
                    "id": sid,
                    "settings": {
                        "house_profile_id": "haus_musterdorf",
                        "import_tariff_id": tariff,
                        "export_tariff_id": "fest",
                    },
                }
                for sid, tariff in (("live", "fest"), ("vkw", "at_vkw_strom_dynamisch"))
            ]
        },
    }
    for name, doc in docs.items():
        (config / name).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _finish_simulation(runtime: Path) -> None:
    """What the simulation leaves in the runtime folder of the calculation workspace."""
    log = {
        "created_at": "2027-01-15T09:59:00+00:00",
        "period": {"start": "2026-01-01", "end": "2026-12-31"},
        "live_scenario_id": "live",
        "scenario_ids": ["historical_reference", "live", "vkw"],
        "labels": {"historical_reference": "Historisch", "live": "Live", "vkw": "VKW dynamisch"},
        "summary": {"total_eur": {"historical_reference": 1500.0, "live": 900.0, "vkw": 750.5}},
    }
    runtime.mkdir(parents=True, exist_ok=True)
    (runtime / "backtesting_log.json").write_text(json.dumps(log), encoding="utf-8")
    (runtime / "backtesting.csv").write_text("ts;scenario_id\n", encoding="utf-8")


def _calculate(folder: Path, tmp_path: Path) -> None:
    _finish_simulation(tmp_path / "runtime")
    user_test.add_calculation(
        folder, tmp_path / "runtime", now=_NOW + timedelta(days=1), commit="def5678", seconds=1200
    )


def _store(root: Path, *, now: datetime = _NOW) -> Path:
    return user_test.store_house(root, now=now)


def _change(root: Path) -> None:
    """The person corrects a value in the Hauskonfigurator."""
    path = root / "workspace" / "config" / "components.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["batteries"][0]["capacity_kwh"] = doc["batteries"][0].get("capacity_kwh", 10) + 1
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


def _next_person(root: Path) -> None:
    user_test.reset_workspace(root)
    _fill(root)


# --- folder ----------------------------------------------------------------------------------


def test_new_folder_gets_an_empty_workspace(root):
    assert sorted(p.name for p in (root / "workspace").iterdir()) == ["cache", "config", "runtime"]
    assert not [p for p in (root / "workspace").rglob("*") if p.is_file()]
    assert user_test.has_consent(root) is False


def test_folder_in_a_git_repository_is_refused():
    repo = Path(__file__).resolve().parents[1]
    for path in (repo / "greenfield_usertest", repo / "earnie_env"):
        with pytest.raises(UserTestError, match="Git-Repository"):
            user_test.check_root(path)


def test_folder_with_foreign_files_is_refused_and_untouched(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "config.json").write_text("{}", encoding="utf-8")
    with pytest.raises(UserTestError, match="kein Testordner"):
        user_test.prepare_root(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["config"]


def test_reset_without_marker_deletes_nothing(tmp_path):
    keep = tmp_path / "workspace" / "config" / "config.json"
    keep.parent.mkdir(parents=True)
    keep.write_text("{}", encoding="utf-8")
    with pytest.raises(UserTestError, match="kein Testordner"):
        user_test.reset_workspace(tmp_path)
    assert keep.is_file()


def test_reset_refuses_a_workspace_that_is_a_link(root, tmp_path):
    outside = tmp_path / "productive"
    outside.mkdir()
    (outside / "config.json").write_text("{}", encoding="utf-8")
    shutil.rmtree(root / "workspace")
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(outside), str(root / "workspace"))
    else:
        (root / "workspace").symlink_to(outside, target_is_directory=True)
    with pytest.raises(UserTestError, match="Verknüpfung"):
        user_test.reset_workspace(root)
    assert (outside / "config.json").is_file()


def test_app_outside_the_workspace_is_refused(root, tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_ENV_PATH", str(tmp_path / "earnie_env"))
    with pytest.raises(UserTestError, match="run_user_test"):
        user_test.active_root()


# --- storing ---------------------------------------------------------------------------------


def test_house_is_stored_without_a_simulation(root):
    _fill(root)
    folder = _store(root)
    assert folder == root / "results" / "Testkandidat-2027-01-14-01" / "lauf-01"
    result = user_test.read_result(folder)
    assert result["consent"]["text_version"] == user_test.CONSENT_TEXT_VERSION
    assert result["commit"] == "abc1234"
    assert result["house"]["annual_kwh"] == 4200.0
    assert result["calculation"] is None
    assert {p.name for p in folder.iterdir()} == {
        "result.json", "answers.json", "house_profiles.json", "components.json",
        "backtesting_scenarios.json",
    }


def test_before_the_proposal_is_applied_nothing_is_stored(root):
    _fill(root)
    path = root / "workspace" / "config" / "setup_assistant.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**doc, "created": {}}), encoding="utf-8")
    with pytest.raises(UserTestError, match="noch nicht übernommen"):
        _store(root)
    assert user_test.has_unstored_changes(root) is False
    assert user_test.result_ids(root) == []


def test_stored_files_do_not_tell_the_place(root):
    _fill(root)
    folder = _store(root)
    text = "".join(p.read_text(encoding="utf-8") for p in folder.iterdir())
    for secret in ("musterdorf", "testweg", "47.41", "9.74"):
        assert secret not in text.lower()
    profile = json.loads((folder / "house_profiles.json").read_text(encoding="utf-8"))["profiles"][0]
    assert (profile["id"], profile["latitude"], profile["longitude"]) == ("haus_1", 47.4, 9.7)
    scenarios = json.loads((folder / "backtesting_scenarios.json").read_text(encoding="utf-8"))
    assert scenarios["scenarios"][0]["settings"]["house_profile_id"] == "haus_1"


def test_mail_address_and_place_are_stored_only_on_request(root, tmp_path, capsys):
    _fill(root)
    without = _store(root)
    assert not (without / user_test.CONTACT_FILE).exists()

    _next_person(root)
    user_test.record_consent(root, now=_NOW, result_mail=" test@example.org ")
    folder = _store(root)
    contact = json.loads((folder / user_test.CONTACT_FILE).read_text(encoding="utf-8"))
    assert contact == {"email": "test@example.org", "place": f"{_PLACE}, Bezirk {_PLACE}, Vorarlberg"}
    for path in folder.iterdir():
        text = path.read_text(encoding="utf-8")
        assert "Testweg" not in text and "47.41427" not in text, path.name
        if path.name != user_test.CONTACT_FILE:
            assert "example.org" not in text and _PLACE.lower() not in text.lower(), path.name

    table = tmp_path / "results.csv"
    assert user_test_results.main(["--root", str(root), "list", "--csv", str(table)]) == 0
    shown = capsys.readouterr().out
    assert shown.count("test@example.org") == 1 and f"{folder.parent.name} (Lauf 1): test@" in shown
    assert "example.org" not in table.read_text(encoding="utf-8-sig")

    user_test.reset_workspace(root)
    user_test.delete_result(root, folder.parent.name)
    left = [p for p in root.rglob("*") if p.is_file()]
    assert not any("example.org" in p.read_text(encoding="utf-8") for p in left)


@pytest.mark.parametrize("bad", ["", "test", "test@example", "a b@example.org", "a@example..org"])
def test_an_invalid_mail_address_is_refused_and_gives_no_consent(root, bad):
    with pytest.raises(UserTestError, match="gültige E-Mail"):
        user_test.record_consent(root, now=_NOW, result_mail=bad)
    assert not user_test.has_consent(root)


def test_a_short_place_name_only_replaces_whole_words(root):
    clean = user_test._place_scrubber(
        {"place_label": "Au, Bezirk Bregenz, Vorarlberg", "place_query": "au"}, {"profiles": []}
    )
    assert clean({"a": "Haus Au", "b": "E-Auto", "c": "pv_au"}) == {
        "a": "Haus Ort", "b": "E-Auto", "c": "pv_Ort",
    }


def test_a_place_name_of_several_words_is_removed_from_ids_too():
    """Regression 2026-12-21 (review): „batterie_haus_bad_neudorf“ kept „bad“ or the whole name."""
    clean = user_test._place_scrubber(
        {"place_label": "Bad Neudorf, Vorarlberg", "place_query": "Bad Neudorf"},
        {"profiles": [{"id": "haus_bad_neudorf"}]},
    )
    assert clean({"a": "batterie_haus_bad_neudorf", "b": "Haus Bad Neudorf"}) == {
        "a": "batterie_haus_Ort", "b": "Haus Ort",
    }


def test_a_place_name_in_a_catalog_id_does_not_break_the_id():
    """Regression 2026-12-21 (review): „at_wien_energie_…“ was stored as „at_Ort_energie_…“."""
    clean = user_test._place_scrubber(
        {"place_label": "Wien, Wien", "place_query": "Vienna, Wien"},
        {"profiles": [{"id": "haus_wien"}]},
    )
    doc = {
        "id": "haus_wien",
        "label": "Haus Wien",
        "timezone_name": "Europe/Vienna",
        "grid_area_id": "AT-WIEN",
        "netznutzung": {"area_id": "AT-WIEN"},
        "settings": {
            "house_profile_id": "haus_wien",
            "import_tariff_id": "at_wien_energie_optima",
            "export_tariff_id": "at_wien_energie_pv",
        },
    }
    assert clean(doc) == {
        **doc,
        "id": "haus_1",
        "label": "Haus Ort",
        "settings": {**doc["settings"], "house_profile_id": "haus_1"},
    }


def test_an_own_grid_fee_is_stored_and_reaches_the_calculation(root, monkeypatch):
    """Regression 2026-12-21 (review): user_grid_fees.json was missing, the area unknown."""
    from house_config.own_grid_fee import own_area_id

    _fill(root)
    config = root / "workspace" / "config"
    area_id = own_area_id("haus_musterdorf")
    path = config / "house_profiles.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["profiles"][0]["netznutzung"] = {"area_id": area_id}
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    fees = {"areas": [{"id": area_id, "label": f"Eigener Arbeitspreis – Haus {_PLACE}"}]}
    (config / "user_grid_fees.json").write_text(json.dumps(fees), encoding="utf-8")
    folder = _store(root)

    calls = _fake_simulation(monkeypatch)
    assert user_test_calculate.main(["--root", str(root)]) == 0
    (area,) = json.loads(calls[0]["files"]["user_grid_fees.json"])["areas"]
    (profile,) = json.loads(calls[0]["files"]["house_profiles.json"])["profiles"]
    assert area["id"] == profile["netznutzung"]["area_id"] == own_area_id(profile["id"])
    assert area["label"] == "Eigener Arbeitspreis – Haus Ort"
    assert user_test.has_unstored_changes(root) is False
    assert _PLACE.lower() not in (folder / "user_grid_fees.json").read_text("utf-8").lower()


def test_only_a_change_gives_a_further_run_and_the_first_one_stays(root):
    _fill(root)
    first = _store(root)
    before = {p: p.read_bytes() for p in first.iterdir()}
    assert user_test.has_unstored_changes(root) is False
    assert _store(root) == first

    _change(root)
    assert user_test.has_unstored_changes(root) is True
    second = _store(root)
    assert second.relative_to(root / "results").as_posix() == "Testkandidat-2027-01-14-01/lauf-02"
    assert {p: p.read_bytes() for p in first.iterdir()} == before
    assert user_test.latest_runs(root) == [second]


def test_without_consent_nothing_is_stored(root):
    _fill(root)
    (root / "workspace" / "runtime" / user_test.CONSENT_FILE).unlink()
    with pytest.raises(UserTestError, match="Einwilligung"):
        _store(root)
    assert user_test.result_ids(root) == []


def test_failed_storing_is_an_error_leaves_nothing_half_and_can_be_repeated(root):
    _fill(root)
    path = root / "workspace" / "config" / "components.json"
    components = path.read_bytes()
    path.unlink()
    with pytest.raises(UserTestError, match="components.json ist nicht lesbar"):
        _store(root)
    assert user_test.list_results(root) == []
    assert not list((root / "results").rglob("*.json"))
    path.write_bytes(components)
    assert _store(root).parent.name == "Testkandidat-2027-01-14-01"


def test_a_house_without_its_present_scenario_is_an_error(root):
    _fill(root)
    (root / "workspace" / "config" / "config.json").write_text(
        '{"live_scenario_id": "other"}', encoding="utf-8"
    )
    with pytest.raises(UserTestError, match="nicht gespeichert"):
        _store(root)
    assert user_test.result_ids(root) == []


# --- later calculation -----------------------------------------------------------------------


def test_calculation_adds_the_costs_and_keeps_house_and_contact(root, tmp_path):
    _fill(root)
    user_test.record_consent(root, now=_NOW, result_mail="test@example.org")
    folder = _store(root)
    before = {p.name: p.read_bytes() for p in folder.iterdir() if p.name != "result.json"}
    stored = user_test.read_result(folder)

    _calculate(folder, tmp_path)

    result = user_test.read_result(folder)
    calculation = result.pop("calculation")
    assert {**result, "calculation": None} == stored
    assert [(s["id"], s["cost_eur"]) for s in calculation["scenarios"]] == [
        ("live", 900.0), ("vkw", 750.5),
    ]
    assert calculation["period"]["days"] == 365
    assert (calculation["computing_seconds"], calculation["commit"]) == (1200, "def5678")
    after = {p.name: p.read_bytes() for p in folder.iterdir()}
    assert before.items() <= after.items() and user_test.CONTACT_FILE in after
    assert after.keys() - before.keys() == {"result.json", "backtesting_log.json", "backtesting.csv"}


def test_an_incomplete_simulation_leaves_the_house_uncalculated(root, tmp_path):
    _fill(root)
    folder = _store(root)
    _finish_simulation(tmp_path / "runtime")
    log_path = tmp_path / "runtime" / "backtesting_log.json"
    log = json.loads(log_path.read_text(encoding="utf-8"))
    del log["summary"]["total_eur"]["vkw"]
    log_path.write_text(json.dumps(log), encoding="utf-8")
    with pytest.raises(UserTestError, match="unvollständig"):
        user_test.add_calculation(
            folder, tmp_path / "runtime", now=_NOW, commit="def5678", seconds=1
        )
    assert user_test.read_result(folder)["calculation"] is None


def _fake_simulation(monkeypatch, fail_for: tuple[int, ...] = ()) -> list[dict]:
    """Replace the child process; returns the environment and house file of every call."""
    calls: list[dict] = []

    def run(_cmd, *, cwd, env, check):
        workspace = Path(env["EARNIE_ENV_PATH"])
        calls.append({
            "env": env,
            "workspace": workspace,
            "files": {
                p.name: p.read_text(encoding="utf-8") for p in (workspace / "config").iterdir()
            },
        })
        prices = workspace / "runtime" / "tared_market" / "market_archive" / "AT"
        calls[-1]["prices"] = sorted(p.name for p in prices.glob("*.json"))
        prices.mkdir(parents=True, exist_ok=True)
        (prices / f"2026-{len(calls):02d}.json").write_text("{}", encoding="utf-8")
        if len(calls) in fail_for:
            return SimpleNamespace(returncode=1)
        _finish_simulation(workspace / "runtime")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(user_test_calculate, "current_commit", lambda: "def5678")
    monkeypatch.setattr(user_test_calculate.subprocess, "run", run)
    return calls


def test_command_calculates_the_last_run_of_each_person_once(root, monkeypatch, capsys):
    _fill(root)
    _store(root)
    _change(root)
    corrected = _store(root)
    _next_person(root)
    second = _store(root)
    calls = _fake_simulation(monkeypatch)
    args = ["--root", str(root)]

    assert user_test_calculate.main(args) == 0

    assert len(calls) == 2 and '"capacity_kwh": 11' in calls[0]["files"]["components.json"]
    assert all(user_test.read_result(run)["calculation"] for run in (corrected, second))
    assert user_test.read_result(corrected.parent / "lauf-01")["calculation"] is None
    for call in calls:
        assert "EARNIE_USER_TEST_ROOT" not in call["env"]
        assert call["workspace"] != root / "workspace" and not call["workspace"].exists()
    assert sorted(p.name for p in corrected.parent.iterdir()) == ["lauf-01", "lauf-02"]

    assert user_test_calculate.main(args) == 0
    assert len(calls) == 2 and "Nichts zu rechnen" in capsys.readouterr().out


def test_a_house_with_an_uploaded_csv_is_refused_not_calculated_without_it(root, monkeypatch, capsys):
    _fill(root)
    path = root / "workspace" / "config" / "house_profiles.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["profiles"][0]["total_profile_csv"] = "runtime/meter.csv"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    folder = _store(root)
    calls = _fake_simulation(monkeypatch)
    assert user_test_calculate.main(["--root", str(root)]) == 1
    assert "total_profile_csv" in capsys.readouterr().err and calls == []
    assert user_test.read_result(folder)["calculation"] is None


def test_the_command_does_not_load_the_configuration_of_the_installation():
    from data.tared_market_range import CACHE_DIR_NAME

    assert user_test_calculate.MARKET_CACHE_NAME == CACHE_DIR_NAME
    code = "import sys, scripts.user_test_calculate; sys.exit('config' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=run_user_test.REPO_ROOT).returncode == 0


def test_houses_and_a_repeated_call_share_the_exchange_prices(root, monkeypatch):
    """Regression 2026-12-21 (dry run): every house loaded 13 months again; one answer was missing.

    The prices of a failed house are not kept: a month with a gap would stay for every house.
    """
    _fill(root)
    _store(root)
    _next_person(root)
    _store(root)
    calls = _fake_simulation(monkeypatch, fail_for=(1,))
    assert user_test_calculate.main(["--root", str(root)]) == 1
    assert user_test_calculate.main(["--root", str(root)]) == 0
    assert [call["prices"] for call in calls] == [
        [], [], ["2026-02.json"],
    ]


def test_a_finished_calculation_survives_a_failed_copy_of_the_prices(root, monkeypatch, capsys):
    """Regression 2026-12-21 (review): the copy came first, its error discarded the result."""
    _fill(root)
    folder = _store(root)
    _fake_simulation(monkeypatch)
    (root / user_test_calculate.PRICES_NAME).write_text("not a folder", encoding="utf-8")
    assert user_test_calculate.main(["--root", str(root)]) == 0
    assert user_test.read_result(folder)["calculation"] is not None
    assert "Börsenpreise" in capsys.readouterr().err


def test_an_unreadable_run_does_not_stop_the_others(root, monkeypatch, capsys):
    """Regression 2026-12-21 (review): one broken result.json ended the whole command."""
    _fill(root)
    first = _store(root)
    _next_person(root)
    second = _store(root)
    (first / "result.json").write_text("{", encoding="utf-8")
    _fake_simulation(monkeypatch)
    assert user_test_calculate.main(["--root", str(root)]) == 1
    assert first.parent.name in capsys.readouterr().err
    assert user_test.read_result(second)["calculation"] is not None


def test_a_failed_house_is_reported_and_the_others_go_on(root, monkeypatch, capsys):
    _fill(root)
    first = _store(root)
    _next_person(root)
    second = _store(root)
    _fake_simulation(monkeypatch, fail_for=(1,))
    assert user_test_calculate.main(["--root", str(root)]) == 1
    captured = capsys.readouterr()
    assert first.parent.name in captured.err and "1 gescheitert" in captured.out
    assert user_test.read_result(first)["calculation"] is None
    assert user_test.read_result(second)["calculation"] is not None
    assert [p.name for p in first.parent.iterdir()] == ["lauf-01"]


# --- numbers and reset -----------------------------------------------------------------------


def test_numbers_count_per_day_and_are_never_given_twice(root):
    _fill(root)
    first = _store(root).parent
    first_files = {p: p.read_bytes() for p in first.rglob("*") if p.is_file()}
    _next_person(root)
    assert _store(root).parent.name == "Testkandidat-2027-01-14-02"
    _next_person(root)
    user_test.delete_result(root, "Testkandidat-2027-01-14-02")
    assert _store(root).parent.name == "Testkandidat-2027-01-14-03"
    _next_person(root)
    assert _store(root, now=_NOW + timedelta(days=1)).parent.name == "Testkandidat-2027-01-15-01"
    assert {p: p.read_bytes() for p in first.rglob("*") if p.is_file()} == first_files


def test_reset_leaves_nothing_of_the_person_but_the_result(root):
    _fill(root)
    _store(root)
    user_test.request_reset(root)
    user_test.reset_workspace(root)
    assert not [p for p in (root / "workspace").rglob("*") if p.is_file()]
    assert not user_test.reset_requested(root)
    assert user_test.current_id(root) is None
    assert user_test.result_ids(root) == ["Testkandidat-2027-01-14-01"]


# --- launcher --------------------------------------------------------------------------------


def test_child_env_drops_settings_of_another_installation(root):
    env = run_user_test.child_env(
        root,
        "abc1234",
        {"PATH": "x", "EARNIE_CONFIG_PATH": "//nas/config", "EARNIE_CLOUD_DEMO": "1", "LOXONE_IP": "1"},
    )
    assert "EARNIE_CONFIG_PATH" not in env and "LOXONE_IP" not in env
    assert "EARNIE_CLOUD_DEMO" not in env
    assert env["PATH"] == "x"
    assert Path(env["EARNIE_ENV_PATH"]) == root / "workspace"
    assert Path(env["EARNIE_OPEN_METEO_CACHE_PATH"]).is_relative_to(root / "workspace")
    assert env["EARNIE_USAGE_PING"] == "off"


def test_a_dotenv_in_the_repository_is_not_read(root, tmp_path, monkeypatch):
    """Regression 2026-12-21 (review): without its own .env the app fell back to the one in cwd."""
    from runtime_store.persist_paths import resolve_dotenv_path

    checkout = tmp_path / "checkout"
    checkout.mkdir()
    (checkout / ".env").write_text("EARNIE_USAGE_PING=on\n", encoding="utf-8")
    monkeypatch.chdir(checkout)
    for name in [n for n in os.environ if n.startswith("EARNIE_")]:
        monkeypatch.delenv(name)
    for name, value in run_user_test.child_env(root, "abc1234", {}).items():
        monkeypatch.setenv(name, value)
    assert Path(resolve_dotenv_path()).resolve().is_relative_to(root / "workspace")


# --- reading and deleting --------------------------------------------------------------------


def test_list_names_a_house_that_is_not_calculated_yet(root, tmp_path, capsys):
    _fill(root)
    _store(root)
    target = tmp_path / "out.csv"
    assert user_test_results.main(["--root", str(root), "list", "--csv", str(target)]) == 0
    out = capsys.readouterr().out
    assert "Testkandidat-2027-01-14-01" in out and "noch nicht gerechnet" in out
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 2 and lines[1].startswith("Testkandidat-2027-01-14-01;1;")


def test_list_shows_the_difference_and_exports_csv(root, tmp_path, capsys):
    _fill(root)
    _calculate(_store(root), tmp_path)
    target = tmp_path / "out.csv"
    assert user_test_results.main(["--root", str(root), "list", "--csv", str(target)]) == 0
    out = capsys.readouterr().out
    assert "Testkandidat-2027-01-14-01" in out and "-149.50 EUR" in out
    lines = target.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 3 and "750,5;-149,5" in lines[2]


def test_csv_into_a_git_repository_is_refused():
    with pytest.raises(UserTestError, match="Git-Repository"):
        user_test.write_csv([], Path(__file__).with_name("out.csv"))


def test_results_past_the_limit_are_marked(root):
    _fill(root)
    _store(root)
    (result,) = user_test.list_results(root)
    assert user_test.is_past_retention(result, date(2027, 4, 14)) is False
    assert user_test.is_past_retention(result, date(2027, 4, 15)) is True


def test_result_of_the_current_person_is_deleted_only_after_the_reset(root):
    """Regression 2026-12-21 (review): the open page stored the deleted result again."""
    _fill(root)
    result_id = _store(root).parent.name
    with pytest.raises(UserTestError, match="Nächste Testperson"):
        user_test.delete_result(root, result_id)
    assert user_test.result_ids(root) == [result_id]
    user_test.reset_workspace(root)
    user_test.delete_result(root, result_id)
    assert user_test.result_ids(root) == []


def test_delete_asks_for_the_id(root, monkeypatch, capsys):
    _fill(root)
    _store(root)
    user_test.reset_workspace(root)
    args = ["--root", str(root), "delete", "Testkandidat-2027-01-14-01"]
    monkeypatch.setattr("builtins.input", lambda _prompt: "ja")
    assert user_test_results.main(args) == 1
    assert user_test.result_ids(root)
    monkeypatch.setattr("builtins.input", lambda _prompt: "Testkandidat-2027-01-14-01")
    assert user_test_results.main(args) == 0
    assert user_test.result_ids(root) == []
    assert "Gelöscht." in capsys.readouterr().out


@pytest.mark.parametrize("bad", ["../workspace", ".", "Testkandidat-2027-01-14-99"])
def test_delete_takes_only_a_stored_id(root, bad):
    with pytest.raises(UserTestError, match="kein Ergebnis"):
        user_test.delete_result(root, bad)
    assert (root / "workspace").is_dir()


# --- vkw comparison --------------------------------------------------------------------------

_LABELS = {
    **TARIFF_LABELS,
    ("import", "at_vkw_strom_dynamisch"): "VKW — Strom Dynamisch",
    ("export", "at_vkw_pv_dynamisch"): "VKW — PV-Einspeisetarif Dynamisch",
}


def _proposal(answers, labels=_LABELS):
    return build_proposal(
        answers,
        type_defaults(),
        tariff_labels=labels,
        grid_area_labels={**GRID_AREA_LABELS, "AT-KLWT": "Kleinwalsertal"},
        dynamic_import_ids=DYNAMIC_IMPORT_IDS,
        comparison=VKW_COMPARISON,
    )


def _tariffs(proposal) -> list[tuple[str, str]]:
    return [
        (s["settings"]["import_tariff_id"], s["settings"]["export_tariff_id"])
        for s in proposal.scenarios
    ]


def test_vkw_scenarios_replace_the_default_comparison():
    answers = complete_answers()
    answers["strom"].update(import_tariff_id="own_price", import_cent_kwh=30.0)
    proposal = _proposal(answers)
    present_export = answers["strom"]["export_tariff_id"]
    assert _tariffs(proposal) == [
        ("at_vkw_strom_dynamisch", present_export),
        ("at_vkw_strom_dynamisch", "at_vkw_pv_dynamisch"),
    ]
    assert all("cent" not in key for s in proposal.scenarios for key in s["settings"])
    assert proposal.conflicts == ()


def test_without_pv_only_the_import_is_compared():
    assert [t[0] for t in _tariffs(_proposal(complete_answers(pv=False)))] == [
        "at_vkw_strom_dynamisch"
    ]


def test_a_comparison_with_the_present_tariffs_is_left_out_and_named():
    answers = complete_answers()
    answers["strom"]["import_tariff_id"] = "at_vkw_strom_dynamisch"
    proposal = _proposal(answers)
    assert [t[1] for t in _tariffs(proposal)] == ["at_vkw_pv_dynamisch"]
    card = next(c for c in proposal.cards if c.title == "Szenarien")
    assert "entfällt" in next(i.value for i in card.items if i.label == "VKW dynamisch (Bezug)")


def test_another_grid_area_is_a_conflict_not_another_tariff():
    answers = complete_answers()
    answers["haus"]["grid_area_id"] = "AT-KLWT"
    (conflict,) = _proposal(answers).conflicts
    assert "gilt nur im Netzgebiet Vorarlberg" in conflict


def test_a_missing_vkw_tariff_is_an_error():
    with pytest.raises(ValueError, match="nicht im Tarifkatalog"):
        _proposal(complete_answers(), labels=TARIFF_LABELS)


def test_vkw_tariffs_and_grid_area_are_in_the_shipped_catalogs():
    share = Path(__file__).resolve().parents[1] / "share" / "config"
    tariffs = (share / "tariffs.json").read_text(encoding="utf-8")
    for entry in VKW_COMPARISON.comparisons:
        assert f'"{entry.import_tariff_id}"' in tariffs
        assert entry.export_tariff_id is None or f'"{entry.export_tariff_id}"' in tariffs
    assert f'"{VKW_COMPARISON.grid_area_id}"' in (share / "grid_fees.json").read_text(encoding="utf-8")
