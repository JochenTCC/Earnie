"""User test environment through ``app.py``: consent, assistant, „Übernehmen“, storing, reset."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from runtime_store import user_test
from tests.setup_assistant_fixtures import complete_answers

_APP = Path(__file__).resolve().parents[2] / "app.py"
_TIMEOUT_S = 90.0


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    from scripts.run_user_test import child_env

    path = user_test.prepare_root(tmp_path / "usertest")
    # Only what the launcher sets: the autouse fixture points EARNIE_* to other files.
    for name in [n for n in os.environ if n.startswith("EARNIE_")]:
        monkeypatch.delenv(name)
    for name, value in child_env(path, "abc1234", {}).items():
        monkeypatch.setenv(name, value)
    _clear_caches()
    yield path
    _clear_caches()


def _clear_caches() -> None:
    from house_config.components_store import clear_components_doc_cache
    from house_config.profiles_store import clear_house_profiles_doc_cache

    clear_components_doc_cache()
    clear_house_profiles_doc_cache()


def _run(target) -> AppTest:
    at = target.run(timeout=_TIMEOUT_S)
    assert not at.exception, [e.value for e in at.exception]
    return at


def _titles(at: AppTest) -> list[str]:
    return [t.value for t in at.title]


def _keys(at: AppTest) -> list[str]:
    return [b.key for b in at.button]


def _start_test(at: AppTest) -> AppTest:
    _run(at.checkbox(key="user_test_consent").check())
    return _run(at.button(key="user_test_start").click())


def _finished_log(root: Path) -> None:
    runtime = root / "workspace" / "runtime"
    log = {
        "created_at": "2027-01-14T09:59:00+00:00",
        "period": {"start": "2026-01-01", "end": "2026-12-31"},
        "live_scenario_id": "live",
        "scenario_ids": ["live"],
        "labels": {"live": "Live"},
        "summary": {"total_eur": {"live": 900.0}},
    }
    (runtime / "backtesting_log.json").write_text(json.dumps(log), encoding="utf-8")
    (runtime / "backtesting.csv").write_text("ts;scenario_id\n", encoding="utf-8")


def test_starts_empty_with_consent_then_the_assistant(root):
    at = _run(AppTest.from_file(str(_APP)))
    assert _titles(at) == ["Willkommen zum Test von Earnie"]
    assert at.button(key="user_test_start").disabled

    _start_test(at)

    assert user_test.has_consent(root)
    assert _titles(at) == ["Einrichtung"]
    assert _titles(_run(AppTest.from_file(str(_APP)))) == ["Einrichtung"]  # page reload
    profiles = root / "workspace" / "config" / "house_profiles.json"
    assert not json.loads(profiles.read_text(encoding="utf-8")).get("profiles")


def test_result_by_mail_needs_its_own_consent_and_a_valid_address(root):
    contact = root / "workspace" / "runtime" / user_test.CONTACT_FILE
    at = _run(AppTest.from_file(str(_APP)))
    assert not at.checkbox(key="user_test_wants_mail").value
    assert not at.text_input
    _run(at.checkbox(key="user_test_wants_mail").check())
    assert at.button(key="user_test_start").disabled  # the mail wish alone is no consent

    _run(at.checkbox(key="user_test_consent").check())
    _run(at.text_input(key="user_test_mail").input("test@"))
    _run(at.button(key="user_test_start").click())
    assert any("gültige E-Mail" in e.value for e in at.error)
    assert not user_test.has_consent(root)

    _run(at.text_input(key="user_test_mail").input("test@example.org"))
    _run(at.button(key="user_test_start").click())
    assert _titles(at) == ["Einrichtung"]
    assert json.loads(contact.read_text(encoding="utf-8")) == {"email": "test@example.org"}


def test_from_the_answers_to_the_stored_result_and_the_reset_request(root):
    from setup_assistant.answers import save_answers_document

    at = _start_test(_run(AppTest.from_file(str(_APP))))
    answers = complete_answers()
    answers["strom"].update(
        import_tariff_id="at_vkw_strom_einfach", export_tariff_id="at_vkw_pv_flex"
    )
    config_dir = root / "workspace" / "config"
    save_answers_document(str(config_dir / "setup_assistant.json"), answers, {})
    at = _run(AppTest.from_file(str(_APP)))

    _run(at.button(key="sa_apply").click())

    # Regression 2026-12-21: the page „Konfigurations-Migration“ came up here.
    assert _titles(at) == ["Einrichtung"]
    assert "sa_compute" in _keys(at)
    scenarios = json.loads((config_dir / "backtesting_scenarios.json").read_text(encoding="utf-8"))
    assert [s["label"] for s in scenarios["scenarios"]] == [
        "Live", "VKW dynamisch (Bezug)", "VKW dynamisch (Bezug und Einspeisung)",
    ]

    _finished_log(root)
    _run(at)
    today = datetime.now(timezone.utc).astimezone().date().isoformat()
    assert user_test.result_ids(root) == [f"Testkandidat-{today}-01"]
    assert any(f"Testkandidat-{today}-01" in s.value for s in at.success)

    _run(at.checkbox(key="user_test_reset_confirm").check())
    _run(at.button(key="user_test_reset").click())
    assert user_test.reset_requested(root)
    assert any("geleert" in i.value for i in at.info)


def test_failed_storing_is_shown_and_warns_before_the_reset(root):
    at = _start_test(_run(AppTest.from_file(str(_APP))))
    _finished_log(root)  # without a house: nothing complete to store
    _run(at)
    assert any("nicht gespeichert" in e.value for e in at.error)
    assert any("ginge verloren" in w.value for w in at.warning)
    assert at.button(key="user_test_reset").disabled
    assert user_test.list_results(root) == []


def test_an_unexpected_error_while_storing_does_not_block_the_app(root, monkeypatch):
    """Regression 2026-12-21 (review): it escaped, and no page and no reset came up any more."""
    import ui.backtesting

    def broken(_log):
        raise KeyError("invented")

    at = _start_test(_run(AppTest.from_file(str(_APP))))
    _finished_log(root)
    monkeypatch.setattr(ui.backtesting, "log_stale_reason", broken)
    _run(at)
    assert any("nicht gespeichert" in e.value and "invented" in e.value for e in at.error)
    assert _titles(at) == ["Einrichtung"]
    assert "user_test_reset" in _keys(at)


def test_app_outside_the_workspace_stops_with_an_error(root, tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_ENV_PATH", str(tmp_path / "other"))
    at = _run(AppTest.from_file(str(_APP)))
    assert any("run_user_test" in e.value for e in at.error)
    assert _titles(at) == []
