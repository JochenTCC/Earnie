"""User journey: a new visitor configures a house in the empty demo workspace.

The journey follows what the maintainer clicked by hand after each release candidate:
profile with location and household, heating with the „Haus Wärme“ consumer (climate data
from Open-Meteo), inverter and PV field, then synthetic consumption data in the
Szenario-Explorer, and finally the configuration ZIP export as proof that everything was saved.

Two targets (see ``docs/workflow/ui-e2e-journey.md``):

* **local** (default, CI job ``ui-e2e``): ``streamlit run app.py`` in Cloud-demo mode
  (``EARNIE_CLOUD_DEMO=1``, explorer only), so the browser sees the same empty workspace as on
  Streamlit Community Cloud. Session folders land in ``tmp_path``.
* **remote**: ``EARNIE_E2E_BASE_URL=https://earnie.streamlit.app``. Wakes a sleeping app, works
  inside the Community Cloud ``streamlitApp`` iframe and uses generous timeouts. Each browser
  session there gets its own temporary workspace, so shared demo data is never changed.

Selectors are widget keys (``.st-key-<key>``), labels and roles; no pixel positions.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
import zipfile

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Frame, Locator, Page, expect

from tests.apptest.e2e.conftest import AppServer

_BASE_URL_ENV = "EARNIE_E2E_BASE_URL"
_REMOTE_BASE_URL = os.environ.get(_BASE_URL_ENV, "").strip().rstrip("/")
_IS_REMOTE = bool(_REMOTE_BASE_URL)

# Remote: slow network calls (Open-Meteo, cold caches) and a shared small container.
_STEP_TIMEOUT_MS = (300 if _IS_REMOTE else 120) * 1000
_GENERATE_TIMEOUT_MS = (1200 if _IS_REMOTE else 600) * 1000
_WAKE_TIMEOUT_S = 600
_EXPECT_VERSION_ENV = "EARNIE_E2E_EXPECT_VERSION"
_REDEPLOY_TIMEOUT_S = 900
_APP_IFRAME = "iframe[title='streamlitApp']"

# Helpers take the app document: the page itself locally, the app iframe remotely.
Ui = Page | Frame

_PROFILE_LABEL = "E2E Haus"
_PROFILE_ID = "e2e_haus"
# Location of the fixture profile ``test_home``: locally its Open-Meteo bundles are already
# in the seeded climate cache (``_seeded_climate_cache``); remote they are fetched live.
_LATITUDE, _LONGITUDE = "47.4", "9.7"
_GRID_AREA = "Vorarlberg"
_ANNUAL_KWH = "8000"  # above the default heat pump's demand, so a base load remains
_PERSONS = "3"
_LIVING_AREA_M2 = "130"
_INVERTER_LABEL, _INVERTER_ID = "E2E WR", "e2e_wr"
_PV_LABEL, _PV_ID = "E2E Dach Sued", "e2e_dach_sued"
_PV_KWP = "8"

_GENERATE_FAILED = "Generierung fehlgeschlagen"
_CONS_DATA_MATCH_OK = "Passt zur aktuellen Konfiguration"


# --- target -------------------------------------------------------------------------------


def _app_frame(page: Ui) -> Frame:
    """Community Cloud: the app runs in the ``streamlitApp`` iframe of the outer page.

    The app document is not opened directly: without the outer page's session the Cloud
    redirects ``/~/+/`` to an error page. A sleeping app shows a wake-up button instead of the
    frame; after the click the container boots (minutes).
    """
    wake = page.get_by_role("button", name=re.compile(r"get this app back up", re.IGNORECASE))
    iframe = page.locator(_APP_IFRAME)
    deadline = time.monotonic() + _WAKE_TIMEOUT_S
    while time.monotonic() < deadline:
        if wake.count() and wake.first.is_visible():
            wake.first.click()
        try:  # the iframe can be replaced between lookups while the container boots
            handle = iframe.first.element_handle(timeout=2000) if iframe.count() else None
            frame = handle.content_frame() if handle is not None else None
            if frame is not None and frame.locator("[data-testid='stApp']").count():
                return frame
        except PlaywrightError:
            pass
        page.wait_for_timeout(2000)
    raise TimeoutError(f"App unter {page.url} ist nach {_WAKE_TIMEOUT_S} s nicht aufgewacht")


@pytest.fixture
def journey_url(request, tmp_path, monkeypatch) -> str:
    """URL of the app under test: the remote demo, or a local server in Cloud-demo mode."""
    if _IS_REMOTE:
        return _REMOTE_BASE_URL
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    for name in ("TMP", "TEMP", "TMPDIR"):  # per-session workspaces (tempfile.mkdtemp)
        monkeypatch.setenv(name, str(sessions))
    monkeypatch.setenv("EARNIE_CLOUD_DEMO", "1")
    monkeypatch.setenv("EARNIE_UI_MODES", "scenario_explorer")
    monkeypatch.setenv("EARNIE_USAGE_PING", "off")  # no demo-session count to earnie-server
    server = AppServer(tmp_path / "server.log")
    # Finalizers run last-in-first-out: stop the server (also after a failed start), then
    # print its log.
    request.addfinalizer(lambda: _print_server_log_if_failed(request, server))
    request.addfinalizer(server.stop)
    server.start()
    return server.url


def _print_server_log_if_failed(request, server: AppServer) -> None:
    report = getattr(request.node, "rep_call", None)
    if report is None or not report.failed or not server.log_path.exists():
        return
    log = server.log_path.read_text(encoding="utf-8", errors="replace")
    print(f"\n----- Streamlit-Server-Log ({server.log_path}) -----\n{log}\n----- Ende Server-Log -----")


# --- helpers ------------------------------------------------------------------------------


def _wait_until_idle(page: Ui) -> None:
    """Waits until no script run is active; the quiet state has to last a second."""
    status = page.locator("[data-testid='stStatusWidget']")
    for _ in range(2):
        expect(status).to_have_count(0, timeout=_STEP_TIMEOUT_MS)
        page.wait_for_timeout(1000)
    expect(status).to_have_count(0, timeout=_STEP_TIMEOUT_MS)


def _click(page: Ui, target: Locator) -> None:
    """Clicks after centring the element: the sticky app header would cover it at the top edge."""
    expect(target).to_be_visible(timeout=_STEP_TIMEOUT_MS)
    target.evaluate("e => e.scrollIntoView({block: 'center'})")
    target.click()
    _wait_until_idle(page)


def _widget(page: Ui, key: str) -> Locator:
    return page.locator(f".st-key-{key}")


def _type(page: Ui, key: str, text: str) -> None:
    field = _widget(page, key).locator("input")
    expect(field).to_be_visible(timeout=_STEP_TIMEOUT_MS)
    field.evaluate("e => e.scrollIntoView({block: 'center'})")
    field.click()
    field.press("Control+a")
    field.type(text)
    field.press("Enter")  # Streamlit takes the value on Enter/blur
    _wait_until_idle(page)


def _choose(page: Ui, key: str, option: str) -> None:
    """Selectbox: typing filters the list, then the option is clicked by its exact name."""
    field = _widget(page, key).locator("input")
    field.evaluate("e => e.scrollIntoView({block: 'center'})")
    field.click()
    field.press_sequentially(option)
    page.get_by_role("option", name=option, exact=True).click()
    _wait_until_idle(page)


def _go_to(page: Ui, title: str) -> None:
    link = page.locator("[data-testid='stSidebarNav'] a", has_text=title)
    expect(link).to_be_visible(timeout=_STEP_TIMEOUT_MS)
    link.click()
    _wait_until_idle(page)


def _house_config_tab(page: Ui, name: str) -> None:
    _click(page, _widget(page, "house_config_active_tab").get_by_role("radio", name=name))


def _open_app(page: Page, url: str) -> Ui:
    page.goto(url)
    ui = _app_frame(page) if _IS_REMOTE else page
    expect(_widget(ui, "house_profile_select")).to_be_visible(timeout=_STEP_TIMEOUT_MS)
    _wait_until_idle(ui)
    return ui


def _open_expected_version(page: Page, url: str) -> Ui:
    """Remote after a push: reloads until the footer shows ``EARNIE_E2E_EXPECT_VERSION``.

    Community Cloud redeploys a few minutes after a push; until then the old version answers.
    """
    expected = os.environ.get(_EXPECT_VERSION_ENV, "").strip()
    if not expected:
        return _open_app(page, url)
    shown = re.compile(rf"Version {re.escape(expected)}(?![\w.])")  # rc.1 must not match rc.10
    deadline = time.monotonic() + _REDEPLOY_TIMEOUT_S
    while True:
        try:  # during the redeploy the app may not render at all
            ui = _open_app(page, url)
            # text_content: the version sits in the collapsed "Info / About" expander
            if shown.search(ui.get_by_test_id("stSidebar").text_content() or ""):
                return ui
        except (AssertionError, PlaywrightError, TimeoutError):
            if time.monotonic() > deadline:
                raise
        if time.monotonic() > deadline:
            pytest.fail(f"Version {expected} nach {_REDEPLOY_TIMEOUT_S} s nicht ausgeliefert")
        page.wait_for_timeout(30_000)


def _open_empty_demo(page: Page, url: str) -> Ui:
    page.set_default_timeout(_STEP_TIMEOUT_MS)
    ui = _open_expected_version(page, url)
    expect(ui.locator("main")).to_contain_text(
        "Diese Session startet mit einer leeren", timeout=_STEP_TIMEOUT_MS
    )
    _click(ui, _widget(ui, "earnie_cloud_intro_dismiss").get_by_role("button"))
    return ui


# --- journey steps ------------------------------------------------------------------------


def _create_profile(page: Ui) -> None:
    """Pflichtgruppen: Bezeichnung, Verbrauch & Haushalt, Standort, Netzbereich.

    The profile is stored once a grid area is chosen; the widget keys then switch from the
    ``__new__`` scope to the profile id.
    """
    new = "__new__"
    _type(page, f"{new}__house_profile_label", _PROFILE_LABEL)
    _type(page, f"{new}__house_annual_kwh", _ANNUAL_KWH)
    _type(page, f"{new}__house_persons", _PERSONS)
    _type(page, f"{new}__house_profile_latitude", _LATITUDE)
    _type(page, f"{new}__house_profile_longitude", _LONGITUDE)
    _choose(page, f"{new}__house_profile_nne_area", _GRID_AREA)
    expect(_widget(page, f"{_PROFILE_ID}__house_profile_label").locator("input")).to_have_value(
        _PROFILE_LABEL, timeout=_STEP_TIMEOUT_MS
    )


def _add_heating(page: Ui) -> None:
    """Heizung an, Wohnfläche, dann „Haus Wärme“ über den Button der Heizungsgruppe.

    The consumer's heat demand comes from the Open-Meteo archive at the profile location;
    its caption names the archive year once the climate data has loaded.
    """
    p = _PROFILE_ID
    _click(page, _widget(page, "house_profile_group_heating").locator("summary"))
    _click(page, _widget(page, f"{p}__house_heating_enabled").locator("label"))
    _type(page, f"{p}__house_thermal_area", _LIVING_AREA_M2)
    _click(page, _widget(page, f"{p}__house_heating_goto_consumer").get_by_role("button"))
    consumers = _widget(page, "house_profile_group_consumers")
    expect(_widget(page, f"{p}__hc_g0_type_0").get_by_role("combobox")).to_have_value(
        "Haus Wärme", timeout=_STEP_TIMEOUT_MS
    )
    expect(consumers).to_contain_text("Basis: Open-Meteo-Archiv", timeout=_STEP_TIMEOUT_MS)
    expect(consumers).not_to_contain_text("nicht erreichbar", timeout=_STEP_TIMEOUT_MS)


def _add_inverter_and_pv(page: Ui) -> None:
    _house_config_tab(page, "Wechselrichter")
    if not _widget(page, "house_config_active_tab").is_visible():
        # Known bug (xfail below): the click landed on the Szenario-Explorer. A user goes back
        # through the sidebar, which now shows the full navigation.
        _go_to(page, "Hauskonfigurator")
        _house_config_tab(page, "Wechselrichter")
    _type(page, "__new____planning_inv_label", _INVERTER_LABEL)
    expect(_widget(page, f"{_INVERTER_ID}__planning_inv_label").locator("input")).to_have_value(
        _INVERTER_LABEL, timeout=_STEP_TIMEOUT_MS
    )
    _house_config_tab(page, "PV-Felder")
    _type(page, "__new____planning_pv_label", _PV_LABEL)
    _type(page, f"{_PV_ID}__planning_pv_kwp", _PV_KWP)
    expect(
        _widget(page, f"{_PV_ID}__planning_pv_inverter_select").get_by_role("combobox")
    ).to_have_value(_INVERTER_LABEL, timeout=_STEP_TIMEOUT_MS)


def _check_live_scenario(page: Ui) -> None:
    """Szenarienkonfigurator: the live scenario takes the new profile and PV field and saves.

    Consumption data is built from the live scenario's house profile; without this visit the
    generation stops with „Das Live-Szenario hat kein Hausprofil“.
    """
    _go_to(page, "Szenarienkonfigurator")
    expect(_widget(page, "live__scenario_profile").get_by_role("combobox")).to_have_value(
        _PROFILE_LABEL, timeout=_STEP_TIMEOUT_MS
    )
    expect(_widget(page, "live__scenario_pv")).to_contain_text(_PV_LABEL, timeout=_STEP_TIMEOUT_MS)
    expect(page.locator("main")).to_contain_text("Gespeichert", timeout=_STEP_TIMEOUT_MS)


def _generate_consumption_data(page: Ui) -> None:
    _go_to(page, "Szenario-Explorer")
    button = _widget(page, "backtesting_cons_data_generate_btn").get_by_role("button")
    expect(button).to_be_enabled(timeout=_STEP_TIMEOUT_MS)
    button.evaluate("e => e.scrollIntoView({block: 'center'})")
    button.click()
    main = page.locator("main")
    deadline = time.monotonic() + _GENERATE_TIMEOUT_MS / 1000
    while time.monotonic() < deadline:
        if main.get_by_text(_GENERATE_FAILED).count():
            failed = page.locator("[data-testid='stExpander']", has_text=_GENERATE_FAILED).first
            # text_content also reads the collapsed status block, where the error text sits
            pytest.fail(f"Verbrauchsdaten-Generierung fehlgeschlagen: {failed.text_content()}")
        if main.get_by_text(_CONS_DATA_MATCH_OK).count():
            break
        page.wait_for_timeout(2000)
    else:
        pytest.fail(f"Verbrauchsdaten nach {_GENERATE_TIMEOUT_MS // 1000} s nicht generiert")
    _wait_until_idle(page)
    expect(main).to_contain_text("Zeitraum:", timeout=_STEP_TIMEOUT_MS)
    expect(main).not_to_contain_text(
        "Keine gültigen Verbrauchsdaten vorhanden", timeout=_STEP_TIMEOUT_MS
    )


def _export_configuration(page: Ui) -> dict[str, dict]:
    """Konfiguration sichern: builds the ZIP in the sidebar and returns its JSON files."""
    sidebar = page.get_by_test_id("stSidebar")
    section = sidebar.locator("summary", has_text="Sichern & Übertragen")
    if not _widget(page, "config_pack_build_btn").is_visible():
        _click(page, section)
    _click(page, _widget(page, "config_pack_build_btn").get_by_role("button"))
    download_button = sidebar.get_by_test_id("stDownloadButton").get_by_role("button")
    expect(download_button.first).to_be_visible(timeout=_STEP_TIMEOUT_MS)
    browser_page = page.page if isinstance(page, Frame) else page
    with browser_page.expect_download(timeout=_STEP_TIMEOUT_MS) as info:
        download_button.first.click()
    data = info.value.path().read_bytes()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {
            name.rsplit("/", 1)[-1]: json.loads(archive.read(name))
            for name in archive.namelist()
            if name.endswith(".json")
        }


def _assert_saved(files: dict[str, dict]) -> None:
    profiles = files["house_profiles.json"]["profiles"]
    (profile,) = [p for p in profiles if p["id"] == _PROFILE_ID]
    assert profile["label"] == _PROFILE_LABEL
    assert (profile["latitude"], profile["longitude"]) == (float(_LATITUDE), float(_LONGITUDE))
    assert profile["annual_kwh"] == float(_ANNUAL_KWH)
    assert profile["persons"] == int(_PERSONS)
    assert profile["heating_enabled"] is True
    consumer_types = [c.get("type") for c in profile["consumers"]]
    assert consumer_types == ["thermal_annual"], consumer_types
    components = files["components.json"]
    assert [i["id"] for i in components["inverters"]] == [_INVERTER_ID]
    (pv,) = components["pv_systems"]
    assert (pv["id"], pv["kwp"], pv["inverter_id"]) == (_PV_ID, float(_PV_KWP), _INVERTER_ID)
    scenarios = files["backtesting_scenarios.json"]["scenarios"]
    (live,) = [s for s in scenarios if s["id"] == "live"]
    assert live["settings"]["house_profile_id"] == _PROFILE_ID
    assert live["settings"]["pv_system_ids"] == [_PV_ID]


# --- tests --------------------------------------------------------------------------------


def test_new_house_journey_ends_in_a_saved_configuration(page: Page, journey_url: str) -> None:
    ui = _open_empty_demo(page, journey_url)
    _create_profile(ui)
    _add_heating(ui)
    _add_inverter_and_pv(ui)
    _check_live_scenario(ui)
    _generate_consumption_data(ui)
    _assert_saved(_export_configuration(ui))


class _LeftHouseConfigurator(AssertionError):
    """The known bug, kept apart from step failures so the xfail cannot hide those."""


@pytest.mark.xfail(
    strict=True,
    raises=_LeftHouseConfigurator,
    reason=(
        "Bug: when planning becomes ready the Szenario-Explorer replaces the house configurator "
        "as start page '/', so the next click in the house configurator jumps to the explorer"
    ),
)
def test_house_config_stays_open_when_planning_becomes_ready(page: Page, journey_url: str) -> None:
    ui = _open_empty_demo(page, journey_url)
    _create_profile(ui)
    _add_heating(ui)
    tabs = _widget(ui, "house_config_active_tab")
    tab = tabs.get_by_role("radio", name="Wechselrichter")
    tab.evaluate("e => e.scrollIntoView({block: 'center'})")
    tab.click()
    _wait_until_idle(ui)
    if not tabs.is_visible():
        heading = ui.locator("main h1").first.inner_text()
        if "Szenario-Explorer" not in heading:  # anything else is a real failure, not the bug
            pytest.fail(f"Hauskonfigurator verlassen, unerwartete Seite: {heading!r}")
        raise _LeftHouseConfigurator(f"Hauskonfigurator verlassen, jetzt auf: {heading!r}")
    expect(_widget(ui, "__new____planning_inv_label")).to_be_visible(timeout=_STEP_TIMEOUT_MS)
