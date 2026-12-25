# Web UI without Streamlit

Status: in work on branch `claude/epic-thompson-9aapz9` (decided 2026-12-25: stays on the branch until further notice, not merged to `main`). Goal: Earnie runs on a 1 GB box without Streamlit; a reserve smaller than 25 % is accepted. Measurements and the reasons: [web-ui-poc.md](web-ui-poc.md).

## Decisions

- The daemon serves the UI (`ui/web/`), one process. The browser draws; there is no build step and no JavaScript framework.
- Pages are rebuilt one at a time, each complete before the next. The Streamlit pages stay and share texts and rules with the web pages, so both can be compared and `main` can go on.
- The **Monitor** is only in the expert version (`EARNIE_WEB_UI_EXPERT=1`). What a household needs from it moved to the web Cockpit: wallbox assignment, PV snow switch, plant notices.
- The tariff editor of Earnie-TarEd (its own Streamlit UI, embedded in Earnie) is rebuilt too, on the branch of the same name in that repo. Otherwise Streamlit stays installed.
- Scenario Explorer, price forecast (Dev) and the example house (`EARNIE_COCKPIT_DEMO`) stay Streamlit-only; none of them runs on the box.

## Start

| Variable | Effect |
| --- | --- |
| `EARNIE_UI=web` | The container's command starts the daemon with the web UI and no Streamlit (`scripts/run_web.py`); the health check asks the web UI. Default `streamlit` |
| `EARNIE_WEB_UI_PORT` | Port. With `EARNIE_UI=web` by default the port of Streamlit; without it, setting the port runs the web UI next to Streamlit |
| `EARNIE_WEB_UI_EXPERT=1` | Adds the Monitor |

Wrong values stop the start.

## Pages

| # | Page | State |
| --- | --- | --- |
| 1 | Cockpit, page frame (notices, attribution, links), start without Streamlit | done 2026-12-25 |
| 2 | Manual devices (`page_devices`, web: `ui/web/devices.py`) | done 2026-12-25 |
| 3 | Optimizer service (`page_daemon`, web: `ui/web/service.py`) and the sidebar as a page: backup, support package, contact (`ui/web/backup.py`) | done 2026-12-25 |
| 4 | Smarthome backend (`page_smarthome_backend`, web: `ui/web/backend.py`) | done 2026-12-25 |
| 5 | EHAL-Com (`page_loxone_debug`, web: `ui/web/ehal_com.py`, `write_test.py`) | done 2026-12-25 |
| 6 | Configuration migration (`page_config_migration`); moved forward, because without Streamlit a pending migration has no way out on the box | open |
| – | Early test on a Raspberry Pi with 1 GB, before the largest page | open |
| 7 | House configurator (`page_house_config`) | open |
| 8 | Setup assistant (`page_setup_assistant`), first start without a configuration | open |
| 9 | Tariffs (`page_tariffs`) and the Earnie-TarEd editor | open |
| 10 | Scenario configurator (`page_scenario_editor`): what the box needs of it | open |
| 11 | Analysis of consumption and costs (`page_consumer_analysis`) | open |
| 12 | Packaging: image without Streamlit, Plotly and `pyarrow`; Home Assistant ingress | open |

Until 6 and 8 are done, a new installation and a pending migration need Streamlit once; `run_web.py` says so for the migration.

Memory after page 1 (PC lab, started with `EARNIE_UI=web`, right after a browser pass): 180 MB PSS for all of Earnie, 359 MB with Streamlit in the POC comparison.

## Rules for a page

- `ui/web/payload.py`, `panels.py` and `shell.py` return JSON types and never render. A text or rule both UIs need lives in the Streamlit module as a function without `st`.
- The daemon's configuration is not reloaded from a request, because a cycle may be running. A change of the configuration is saved to its file, then a run is requested; every run reads the files again.
- Every write goes through `POST /api/input`, checks its input and answers with the page as it is now. A refused input shows the stored value again.
- Tests: rules and refusals per page (`tests/test_web_ui_<page>.py`), equality with the Streamlit content where both show the same (`tests/test_web_ui_poc.py`), one pass in a real browser on desktop and phone.

## Manual devices

- The browser names a start by its time, the Streamlit page by its place in the table. A start that is no longer offered is refused, and a window that still shows an old plan cannot remove a newer one.
- The star thresholds are read from and written to `config.json` directly; the page uses them at once, the configuration of the running daemon stays as it is.
- As on the Streamlit page, a plan is used by the next planning run (no extra run is requested), and a plan whose start is no longer in the table cannot be removed; it ends by itself.

## Optimizer service and backup

- **One process:** the page is served by the service it shows, so there is no Start and Stop, only a restart. `ui/web/restart.py` replaces the process by `exec` (same process id, a container goes on). It is refused while a migration is pending, because Earnie would not come up again. The browser waits for another `boot` number in `/api/meta` and loads anew. Not yet tried in a container or on Windows.
- **Silent mode** is read from and written to `local_settings.json`; a run is requested at once, so the switch does not wait for the next quarter hour (Streamlit page: it does).
- **Config import** runs in a process of its own (`scripts/import_config_pack.py`): it loads the new configuration to check it, which must not happen in the daemon during a cycle. After a successful import Earnie restarts.
- **Uploads:** raw bytes, at most 25 MB. A support request is one line of JSON (texts, file names and sizes) followed by the files.
- **Support package:** the charts of the running window are always included (Streamlit: only when the Monitor was open). When they cannot be built, the package is written without them and the page says why.
- **Contact form:** Earnie only builds the link to GitHub or the mail; it sends nothing.

## Smarthome backend

- **Passwords never go to the browser**, only "set" or "missing". An empty password field keeps the stored one, but only for the same address and user: the page has no login, and otherwise anyone in the home network could have the password sent to an address of their own.
- **Actions in a process of their own** (`scripts/smarthome_job.py`, `ui/web/backend_jobs.py`): search, test, save, import. One at a time, outside the builder thread, so other pages answer while a port scan runs for minutes. The input goes through stdin, never through arguments or the log.
- **Saving restarts Earnie:** the daemon reads `.env` and clears a stored Loxone login error only at its start. The restart is checked before anything is written.
- **All or nothing:** when a saving action fails, or Earnie would refuse to start with its result (pending migration), every file is put back.
- **Switching the backend** asks for confirmation (Streamlit: no question). The connection test is also offered once Loxone is connected (Streamlit: only while choosing a backend).
- **Import, new heat pump:** as in Streamlit, the import asks for the heating power and saves nothing before. The job answers `needs_heating_power` instead of a message, and Earnie does not restart.
- **Import:** the button is always active for Loxone; an unreachable Miniserver is reported after the click (Streamlit probes it with every page visit).
- **Shadow mode:** no actions, not even editing the credentials (Streamlit allows that with a writable configuration).

## EHAL-Com

- **Shared content:** the `*_parts` functions of `ui/loxone_debug.py` return what a section shows as (kind, content); both UIs only draw it.
- **Live reads** run in the thread of the request, not in the builder thread: with a slow Miniserver they take longer than any page. Windows that ask at the same time share one read. The separate "test connection" button of Home Assistant and OpenEMS is left out, the table reads the same telemetry every 10 s.
- **Write test** runs as a job of its own process (the same one-at-a-time lock as the Smarthome backend), so it uses the silent mode and configuration of now. Its input is checked against the bounds shown on the page and refused, not clamped; the shared code clamps again. A forced battery power needs the release and two confirmations, as in Streamlit.
- **Push token:** the page only says whether one is set. An empty field puts the stored one into the downloaded package, which cannot work without it; anyone in the home network can download it, as in Streamlit.
- **Switching an optional signal** saves the files and requests a run (Streamlit: valid with the next cycle).
- **Fail-safe values** are saved all at once and only for exactly the signals on offer.

## Left out of the Cockpit

- Example house (see above) and the start page button: without the Monitor there is nothing to choose; in the expert version `ui.start_page` still applies.

There is no login, as in the Streamlit UI: the port belongs in the home network only.
