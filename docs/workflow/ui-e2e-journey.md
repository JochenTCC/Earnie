# UI journey test: new house in the demo

`tests/apptest/e2e/test_journey_new_house.py` drives a real browser (Playwright) through the
path a new visitor of the online demo takes. It replaces the manual click-through after each
release candidate on the Streamlit Community Cloud demo (`https://earnie.streamlit.app`, branch
`streamlitcloud`).

## What the journey covers

1. Empty Cloud-demo workspace, welcome note dismissed.
2. **Hausprofil:** label, annual consumption, persons, location (lat/lon), grid area. The
   profile is saved once the grid area is set.
3. **Heizung:** heating on, living area, then „Haus Wärme“ via the button in the heating group.
   The consumer must show its climate basis (`Basis: Open-Meteo-Archiv …`), i.e. the Open-Meteo
   archive was loaded for the location, and no "unreachable" error.
4. **Wechselrichter** and **PV-Felder:** one hybrid inverter, one PV field (8 kWp) on it.
5. **Szenarienkonfigurator:** the live scenario shows the new house profile and PV field and is
   saved. The consumption data is built from the live scenario's house profile.
6. **Szenario-Explorer:** „Verbrauchsdaten generieren“ until the data matches the configuration.
   A failed generation fails the test with the error text from the status block.
7. **Sichern & Übertragen:** builds the configuration ZIP, downloads it and checks
   `house_profiles.json`, `components.json` and `backtesting_scenarios.json` (profile, heating
   consumer, inverter, PV, live scenario).

Selectors are widget keys (`.st-key-<key>`), labels and roles, never pixel positions. A renamed
widget key in the house configurator needs the matching change in this test.

A second test, `test_house_config_stays_open_when_planning_becomes_ready`, is a strict `xfail`
for a known bug: once planning is ready the Szenario-Explorer replaces the house configurator as
start page `/`, so the next click in the configurator jumps to the explorer. The journey reacts
like a user: when the click on the Wechselrichter tab lands on the explorer, it goes back to the
configurator through the sidebar. Backlog: `backlog/Backlog-Bugfixes.md`, „house configurator
jumps to the Szenario-Explorer once planning is ready“. When the bug is fixed the xfail turns
into XPASS and fails the run; then drop the marker.

## Targets

| Target | How | Used by |
|---|---|---|
| Local (default) | The test starts `streamlit run app.py` with `EARNIE_CLOUD_DEMO=1`, `EARNIE_UI_MODES=scenario_explorer`, `EARNIE_USAGE_PING=off`; session folders go to `tmp_path` | CI job `ui-e2e` in `.github/workflows/ui-tests.yml` (whole `tests/apptest/e2e`) |
| Remote | `EARNIE_E2E_BASE_URL=<url>` | Workflow `.github/workflows/ui-e2e-demo.yml` |

Remote specifics:

- **Sleeping app:** the test opens the outer Community Cloud page, clicks the wake-up button if
  there is one and waits (up to 10 min) until the app frame renders.
- **iframe:** Community Cloud shows the app in the iframe `streamlitApp` of the outer page; the
  test works inside that frame. Opening the app document `<url>/~/+/` directly does not work: a
  fresh browser without the outer page's session is redirected to an error page.
- **Timeouts:** 300 s per step and 20 min for the consumption data (local: 120 s / 10 min).
- **Redeploy:** with `EARNIE_E2E_EXPECT_VERSION=<version>` the test reloads every 30 s (up to
  15 min) until the sidebar (section „Info / About“) shows `Version <version>`.
- **Demo data:** every browser session of the demo has its own temporary workspace
  (`runtime_store/cloud_demo.py`), so the run changes no data other visitors see. Each run
  counts as one demo session (two tests, two sessions) in the anonymous session counter on
  earnie-server (`docs/workflow/usage-ping.md`); there is no client-side way to exclude it.

Location: the journey uses the fixture profile's location (47.4 / 9.7, grid area Vorarlberg).
Locally its Open-Meteo bundles come from the seeded climate cache of `tests/apptest/e2e/conftest.py`;
whatever is not cached, and everything on the remote target, is fetched live from Open-Meteo.

## Run it

One-time: `python -m playwright install chromium` in the venv.

Local server (PowerShell):

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'
.venv\Scripts\python.exe -m scripts.run_pytest tests/apptest/e2e/test_journey_new_house.py -m e2e -n 0 -q --tb=short
```

Against the demo:

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'; $env:EARNIE_E2E_BASE_URL='https://earnie.streamlit.app'
.venv\Scripts\python.exe -m scripts.run_pytest tests/apptest/e2e/test_journey_new_house.py -m e2e -n 0 -q --tb=short --tracing retain-on-failure --screenshot only-on-failure --output test-results
```

Remove `EARNIE_E2E_BASE_URL` afterwards (`Remove-Item Env:EARNIE_E2E_BASE_URL`), otherwise the
next local e2e run targets the demo. Add `--headed` to watch the browser.

On failure, `test-results/` holds a screenshot and a Playwright trace
(`python -m playwright show-trace test-results/<test>/trace.zip`). The local server log is
printed into the test output.

## GitHub Actions: `UI journey (Streamlit demo)`

- **Manual:** Actions → *UI journey (Streamlit demo)* → *Run workflow*. Inputs: `base_url`
  (default the demo) and optional `expect_version`. The test code comes from the chosen ref, so
  pick a ref whose UI matches the deployed app (normally `streamlitcloud`).
- **After a push to `streamlitcloud`:** waits 2 min, then the test waits for the pushed
  `version.py` version in the footer before it starts. A push without a version bump cannot be
  told apart from the old deployment; then the run may test the previous build. The push trigger
  only works when the workflow file is on `streamlitcloud` (it arrives with the next merge into
  that branch).
- **On failure:** artifact `ui-journey-demo-trace` with screenshot and trace.
