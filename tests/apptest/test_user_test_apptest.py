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


def _answered(root: Path) -> AppTest:
    """The app with all answers given; the person is at the proposal."""
    from setup_assistant.answers import save_answers_document

    _start_test(_run(AppTest.from_file(str(_APP))))
    answers = complete_answers()
    answers["strom"].update(
        import_tariff_id="at_vkw_strom_einfach", export_tariff_id="at_vkw_pv_flex"
    )
    path = root / "workspace" / "config" / "setup_assistant.json"
    save_answers_document(str(path), answers, {})
    return _run(AppTest.from_file(str(_APP)))


def _pages(at: AppTest) -> set[str]:
    return set(at.session_state["_nav_pages_by_url"])


def _change_house(root: Path) -> None:
    path = root / "workspace" / "config" / "house_profiles.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["profiles"][0]["annual_kwh"] = 5000.0
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")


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


def test_from_the_answers_to_the_stored_house_and_the_reset_request(root):
    at = _answered(root)
    assert any("noch nichts gespeichert" in w.value for w in at.warning)

    _run(at.button(key="sa_apply").click())

    # Regression 2026-12-21: the page „Konfigurations-Migration“ came up here.
    assert _titles(at) == ["Einrichtung"]
    today = datetime.now(timezone.utc).astimezone().date().isoformat()
    assert user_test.result_ids(root) == [f"Testkandidat-{today}-01"]
    # At the top of every page and next to the button, where the person is looking.
    assert sum(f"Testkandidat-{today}-01" in s.value for s in at.success) == 2
    (result,) = user_test.list_results(root)
    assert result["calculation"] is None
    config_dir = root / "workspace" / "config"
    scenarios = json.loads((config_dir / "backtesting_scenarios.json").read_text(encoding="utf-8"))
    assert [s["label"] for s in scenarios["scenarios"]] == [
        "Live", "VKW dynamisch (Bezug)", "VKW dynamisch (Bezug und Einspeisung)",
    ]

    _run(at.checkbox(key="user_test_reset_confirm").check())
    _run(at.button(key="user_test_reset").click())
    assert user_test.reset_requested(root)
    assert any("geleert" in i.value for i in at.info)
    assert len(user_test.run_folders(root, result["id"])) == 1


def test_no_calculation_can_be_started(root):
    at = _answered(root)
    assert _pages(at) == {"setup", "house-config"}
    _run(at.button(key="sa_apply").click())
    assert "sa_compute" not in _keys(at)
    assert _pages(at) == {"setup", "house-config"}
    assert _titles(_run(AppTest.from_file(str(_APP)))) == ["Einrichtung"]  # page reload


def test_a_change_after_applying_is_stored_with_the_reset(root):
    at = _answered(root)
    _run(at.button(key="sa_apply").click())
    _change_house(root)
    _run(at)
    (result,) = user_test.list_results(root)
    assert result["run"] == 1
    assert any("mitgespeichert" in c.value for c in at.caption)

    _run(at.checkbox(key="user_test_reset_confirm").check())
    _run(at.button(key="user_test_reset").click())
    (result,) = user_test.list_results(root)
    assert (result["run"], result["house"]["annual_kwh"]) == (2, 5000.0)
    assert user_test.reset_requested(root)


@pytest.mark.parametrize("error", [user_test.UserTestError("invented"), KeyError("invented")])
def test_failed_storing_is_shown_and_warns_before_the_reset(root, monkeypatch, error):
    """Also an unexpected error: it must not take the pages and the reset away (2026-12-21)."""
    def broken(*_args, **_kwargs):
        raise error

    at = _answered(root)
    monkeypatch.setattr(user_test, "_store_run", broken)
    _run(at.button(key="sa_apply").click())
    assert any("nicht gespeichert" in e.value and "invented" in e.value for e in at.error)
    assert any("verloren" in w.value for w in at.warning)
    assert _titles(at) == ["Einrichtung"]
    assert at.button(key="user_test_lossy_reset").disabled
    assert user_test.list_results(root) == []


def test_failed_storing_of_a_change_needs_a_second_choice(root, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("invented")

    at = _answered(root)
    _run(at.button(key="sa_apply").click())
    _change_house(root)
    _run(at)
    monkeypatch.setattr(user_test, "_store_run", broken)
    _run(at.checkbox(key="user_test_reset_confirm").check())
    _run(at.button(key="user_test_reset").click())
    assert not user_test.reset_requested(root)
    assert any("Änderungen nicht gespeichert" in e.value for e in at.error)
    assert at.button(key="user_test_lossy_reset").disabled

    _run(at.checkbox(key="user_test_lossy_confirm").check())
    _run(at.button(key="user_test_lossy_reset").click())
    assert user_test.reset_requested(root)


def test_app_outside_the_workspace_stops_with_an_error(root, tmp_path, monkeypatch):
    monkeypatch.setenv("EARNIE_ENV_PATH", str(tmp_path / "other"))
    at = _run(AppTest.from_file(str(_APP)))
    assert any("run_user_test" in e.value for e in at.error)
    assert _titles(at) == []
