"""User test environment in a real browser: the reset, and a dry run with two persons.

The dry run is by hand only (full-year simulations and live weather data, about 10 minutes)::

    $env:EARNIE_E2E_USER_TEST='1'
    .venv\\Scripts\\python.exe -m scripts.run_pytest tests/apptest/e2e/test_user_test_two_runs.py -m e2e -n 0 -q -s

``scripts/run_user_test.py`` runs as in the real test. No step touches a file: consent,
assistant, storing and reset go through the pages; afterwards ``scripts/user_test_calculate.py``
calculates both houses. The houses are invented.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from runtime_store import user_test
from tests.apptest.e2e.conftest import _free_port
from tests.apptest.e2e.test_journey_new_house import (
    _choose,
    _click,
    _type,
    _wait_until_idle,
    _widget,
)

_long_run = pytest.mark.skipif(
    os.environ.get("EARNIE_E2E_USER_TEST") != "1",
    reason="long dry run; set EARNIE_E2E_USER_TEST=1",
)
_REPO = Path(__file__).resolve().parents[3]
_RESTART_TIMEOUT_MS = 90_000


@pytest.fixture
def launcher(tmp_path):
    root, port = tmp_path / "usertest", _free_port()
    log = open(tmp_path / "launcher.log", "w", encoding="utf-8")
    env = {**os.environ, "PYTHONUTF8": "1"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "scripts.run_user_test", "--root", str(root),
         "--port", str(port), "--no-browser"],
        cwd=_REPO, env=env, stdout=log, stderr=subprocess.STDOUT,
        start_new_session=sys.platform != "win32",
    )
    yield root, f"http://localhost:{port}"
    # The launcher ends its app only when it can clean up; on Windows end the whole tree.
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        os.killpg(proc.pid, signal.SIGTERM)
    proc.wait(timeout=30)
    log.close()


def _open(page: Page, url: str) -> None:
    deadline = time.monotonic() + 90
    while True:
        try:
            page.goto(url)
            return
        except Exception:
            if time.monotonic() > deadline:
                raise
            time.sleep(1)


def _radio(page: Page, key: str, label: str) -> None:
    _click(page, _widget(page, key).get_by_text(label, exact=True))


def _next(page: Page) -> None:
    _click(page, _widget(page, "sa_nav_next").get_by_role("button"))


def _consent(page: Page) -> None:
    expect(page.get_by_text("Willkommen zum Test von Earnie")).to_be_visible(
        timeout=_RESTART_TIMEOUT_MS
    )
    _click(page, _widget(page, "user_test_consent").locator("label"))
    _click(page, _widget(page, "user_test_start").get_by_role("button"))


def _interview(page: Page, *, place: str, persons: str, kwp: str, battery: bool) -> None:
    _radio(page, "sa_haus_land", "Österreich")
    _type(page, "sa_haus_query", place)
    _click(page, _widget(page, "sa_haus_search").get_by_role("button"))
    _widget(page, "sa_haus_place_choice").locator("input").click()
    page.get_by_role("option").first.click()
    _wait_until_idle(page)
    _choose(page, "sa_haus_area", "Vorarlberg")
    _next(page)
    _type(page, "sa_haushalt_persons", persons)
    _next(page)
    _next(page)  # no appliances
    _radio(page, "sa_ev_has", "nein")
    _next(page)
    _choose(page, "sa_heat_source", "nicht betrachten")
    _next(page)
    _radio(page, "sa_pv_has", "ja")
    _type(page, "sa_pv_1_kwp", kwp)
    _radio(page, "sa_pv_1_direction", "Süd")
    _radio(page, "sa_pv_1_pitch", "normal")
    _radio(page, "sa_bat_has", "ja" if battery else "nein")
    if battery:
        _type(page, "sa_bat_capacity", "10")
    _next(page)
    _choose(page, "sa_strom_import", "VKW — Strom Einfach")
    _choose(page, "sa_strom_export", "VKW — PV-Einspeisetarif Flex")
    _next(page)


def _apply(page: Page, shots: Path, name: str) -> str:
    page.screenshot(path=shots / f"{name}-vorschlag.png", full_page=True)
    _click(page, _widget(page, "sa_apply").get_by_role("button"))
    saved = page.get_by_text("Ihre Angaben sind gespeichert als")
    expect(saved).to_be_visible(timeout=60_000)
    expect(page.get_by_text("Übernommen:")).to_be_visible()
    page.screenshot(path=shots / f"{name}-gespeichert.png", full_page=True)
    return saved.locator("strong").inner_text()


def _script(name: str, *args: str) -> str:
    done = subprocess.run(
        [sys.executable, "-m", f"scripts.{name}", *args],
        cwd=_REPO, env={**os.environ, "PYTHONUTF8": "1"}, capture_output=True, text=True,
        encoding="utf-8",
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def _next_person(page: Page, *, stored: bool) -> None:
    confirm, button = (
        ("user_test_reset_confirm", "user_test_reset")
        if stored
        else ("user_test_lossy_confirm", "user_test_lossy_reset")
    )
    page.get_by_text("Test beenden").click()
    _click(page, _widget(page, confirm).locator("label"))
    _widget(page, button).get_by_role("button").click()


def test_open_tab_comes_back_empty_after_the_reset(page: Page, launcher):
    """Regression 2026-12-21: the open tab stayed on „Die Umgebung wird geleert“."""
    root, url = launcher
    _open(page, url)
    _consent(page)
    _radio(page, "sa_haus_land", "Österreich")
    _next(page)
    page.goto(f"{url}/house-config")  # not the start page
    _wait_until_idle(page)
    _next_person(page, stored=False)
    expect(page.get_by_text("Willkommen zum Test von Earnie")).to_be_visible(
        timeout=_RESTART_TIMEOUT_MS
    )
    assert user_test.has_consent(root) is False
    _consent(page)
    assert _widget(page, "sa_haus_land").get_by_role("radio", checked=True).count() == 0


@_long_run
def test_two_persons_in_a_row(page: Page, launcher, tmp_path):
    root, url = launcher
    shots = Path(os.environ.get("EARNIE_E2E_SHOTS") or tmp_path)
    page.set_viewport_size({"width": 1280, "height": 900})
    _open(page, url)

    _consent(page)
    _interview(page, place="Dornbirn", persons="3", kwp="9", battery=True)
    first = _apply(page, shots, "person-1")
    first_files = {p: p.read_bytes() for p in (root / "results").rglob("*") if p.is_file()}
    _next_person(page, stored=True)

    _consent(page)  # the open tab comes back by itself after the restart
    page.screenshot(path=shots / "person-2-start.png")
    assert "Dornbirn" not in page.locator("body").inner_text()
    assert _widget(page, "sa_haus_land").get_by_role("radio", checked=True).count() == 0
    # Nothing of the first person in any file of the workspace.
    for path in (root / "workspace").rglob("*"):
        if path.is_file():
            assert b"ornbirn" not in path.read_bytes(), path
    components = json.loads(
        (root / "workspace" / "config" / "components.json").read_text(encoding="utf-8")
    )
    assert (components["batteries"], components["pv_systems"]) == ([], [])
    _interview(page, place="Bludenz", persons="2", kwp="6", battery=False)
    second = _apply(page, shots, "person-2")

    assert [first, second] == user_test.result_ids(root)
    assert first.endswith("-01") and second.endswith("-02")
    assert {p: p.read_bytes() for p in first_files} == first_files
    for folder in (root / "results").rglob("lauf-*"):
        stored = "".join(p.read_text(encoding="utf-8") for p in folder.glob("*.json")).lower()
        assert "dornbirn" not in stored and "bludenz" not in stored
    print(_script("user_test_calculate", "--root", str(root)))
    assert all(result["calculation"] for result in user_test.list_results(root))
    print(_script("user_test_results", "--root", str(root), "list"))
