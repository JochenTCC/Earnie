# Web UI without Streamlit

Status: in work on branch `claude/epic-thompson-9aapz9` (decided 2026-12-25: stays on the branch until further notice, not merged to `main`). Goal: Earnie runs on a 1 GB box without Streamlit; a reserve smaller than 25 % is accepted. Measurements and the reasons: [web-ui-poc.md](web-ui-poc.md).

## Decisions

- The daemon serves the UI (`ui/web/`), one process. The browser draws; there is no build step and no JavaScript framework.
- Pages are rebuilt one at a time, each complete before the next. The Streamlit pages stay and share texts and rules with the web pages, so both can be compared and `main` can go on.
- The **Monitor** is only in the expert version (`EARNIE_WEB_UI_EXPERT=1`). What a household needs from it moved to the web Cockpit: wallbox assignment, PV snow switch, plant notices.
- The tariff editor of Earnie-TarEd is part of it: embedded in Earnie, the released package (0.1.19) runs unchanged on `ui/web/editor/`. Its standalone page stays on Streamlit.
- Scenario Explorer, price forecast (Dev) and the example house (`EARNIE_COCKPIT_DEMO`) stay Streamlit-only; none of them runs on the box.

## Start

| Variable | Effect |
| --- | --- |
| `EARNIE_UI=web` | The container's command starts the daemon with the web UI and no Streamlit (`scripts/run_web.py`); the health check asks the web UI. Default `streamlit` |
| `EARNIE_WEB_UI_PORT` | Port. With `EARNIE_UI=web` by default the port of Streamlit; without it, setting the port runs the web UI next to Streamlit |
| `EARNIE_WEB_UI_EXPERT=1` | Adds the Monitor |

Wrong values stop the start.

`run_web.py` checks the configuration before it starts `main.py`. While a migration is pending or the configuration does not load, it serves one page instead (`ui/web/setup_mode.py`), which never imports `config`; every other address answers 503. Both ways out, a migration and a config pack, end with a restart of the process, which then decides anew. The port is then the one of the last start (`setup_port`), because `config.json` cannot be read.

The web UI listens before the daemon waits for the first values of the smart home (up to 40 s).

## Pages

| # | Page | State |
| --- | --- | --- |
| 1 | Cockpit, page frame (notices, attribution, links), start without Streamlit | done 2026-12-25 |
| 2 | Manual devices (`page_devices`, web: `ui/web/devices.py`) | done 2026-12-25 |
| 3 | Optimizer service (`page_daemon`, web: `ui/web/service.py`) and the sidebar as a page: backup, support package, contact (`ui/web/backup.py`) | done 2026-12-25 |
| 4 | Smarthome backend (`page_smarthome_backend`, web: `ui/web/backend.py`) | done 2026-12-25 |
| 5 | EHAL-Com (`page_loxone_debug`, web: `ui/web/ehal_com.py`, `write_test.py`) | done 2026-12-25 |
| 6 | Configuration migration (`page_config_migration`, web: `ui/web/migration.py`) and the page for a configuration that does not load (`ui/web/config_error.py`); moved forward, because without Streamlit neither has a way out on the box | done 2026-12-25 |
| – | Early test on a Raspberry Pi with 1 GB, before the largest page ([plan](web-ui-pi-test.md)) | prepared, not run |
| 7 | House configurator (`page_house_config`), runs unchanged on `ui/web/editor/` | done 2026-12-26 |
| 8 | Setup assistant (`page_setup_assistant`, runs unchanged on `ui/web/editor/`), first start without a configuration | done 2026-12-26 |
| 9 | Tariffs (`page_tariffs`) with the embedded Earnie-TarEd editor, both run unchanged on `ui/web/editor/` | done 2026-12-26 |
| 10 | Scenario configurator (`page_scenario_editor`), runs on `ui/web/editor/` in its form without the Scenario Explorer | done 2026-12-26 |
| 11 | Analysis of consumption and costs (`page_consumer_analysis`), runs unchanged on `ui/web/editor/` | done 2026-12-26 |
| 12 | Packaging: [image without Streamlit](#image-without-streamlit), Altair, Plotly and `pyarrow`; Home Assistant Ingress | built and tested on the PC 2026-12-26; open: Raspberry Pi, a real Home Assistant, release workflow |

Memory after page 1 (PC lab, started with `EARNIE_UI=web`, right after a browser pass): 180 MB PSS for all of Earnie, 359 MB with Streamlit in the POC comparison.

## Editor pages

The house configurator is 18,000 lines with about 800 Streamlit calls. Its page modules are not rebuilt, they run unchanged on a small replacement for Streamlit; pages 8 to 11 use it too.

| Part | Task |
| --- | --- |
| `ui/web/editor/state.py` | `st.session_state` with Streamlit's rules for widget values |
| `ui/web/editor/runtime.py` | the calls the pages use; each adds a node to a tree |
| `ui/web/editor/tables.py` | `dataframe` (with row selection), `data_editor`, `column_config` |
| `ui/web/editor/altair.py` | stands in for `altair`: the line charts of Earnie-TarEd, drawn with Plotly |
| `ui/web/editor/worker.py` | the process that runs the pages |
| `ui/web/editor/client.py` | the daemon's side: starts, asks and ends that process |
| `ui/web/static/editor.js` | draws the tree, changes only what is different, sends back changed values |

- **Own process:** an editor saves files and reloads `config`, which must not happen in the daemon during a cycle. The process starts with the first editor page and ends 15 minutes after the last input. It needs about 130 to 145 MB (PC lab) while it runs. On Linux it is the first to go when memory runs out, not the daemon.
- **In the worker**, `import streamlit` gives the replacement and `import plotly` fails; charts take `go` from `ui.frontend`. A call or parameter that is not covered raises and is shown on the page. A new page usually needs a few more calls in `runtime.py`.
- **Input:** one session per browser window, as in Streamlit; a reload starts anew. When the process ended in the meantime, the last input is not saved and the page says so. A saved change is used by the next planning run (no extra run is requested), as in Streamlit.
- **Fragments** run as a whole page, `run_every` is refused.
- **Differences to the Streamlit page:** a number outside its limits is refused with the limits named; the help texts open on a click, so they work on a phone; a time is refused when it is not on a full step (15 minutes).
- **Tables** are sorted in the browser only. A table to edit sends all its rows; its value in `st.session_state` is these rows, not Streamlit's list of changes.
- **Earnie-TarEd** is pinned by tag. After raising the tag, run its UI tests (`tests/test_ui_embed.py` there) with `-p tests.web_editor_apptest`; Earnie's own group `tariffs` covers the embedded page.
- **Scenario configurator:** the web UI never offers the Scenario Explorer (`mode_selector.set_missing_modes` in the worker), whatever `EARNIE_UI_MODES` says. As in Streamlit with that mode off, no scenario can be added. The page then shows a short list instead of the overview table, only when there is more than the current scenario ("Ist-Szenario"): open and remove.
- **Analysis:** reads the whole log day by day and keeps the finished days in the process, so only the first visit takes long (PC lab, one year of log, 280 MB: 9 s). Titles and legends of its charts are drawn above the chart, not in it.
- **From page to page:** `st.switch_page` ends the run and the browser opens the page named in `worker.LINKED_PAGES`; the session goes along. `st.dialog` is drawn as a card on the page.
- **Tests:** `tests/test_web_editor_parity.py` runs the existing AppTests of the page on the replacement, `tests/test_web_editor.py` covers rules and process, `tests/test_web_editor_tables.py` tables and curves. A new editor page adds its AppTests to the groups there.

## What has to run on the box

Decided 2026-12-26: a page that needs too much memory and is not tied to the running operation gets a solution that does not run on the box. Review of the pages (PC lab, one year of log; PSS):

| Page | Needed while Earnie runs | Memory |
| --- | --- | --- |
| Cockpit, manual devices | yes: daily use, inputs for the planning | in the daemon, a few MB together |
| Optimizer service, smarthome backend, EHAL-Com | yes: state, connection, faults of this plant | in the daemon, a few MB together; search and import run in a short extra process |
| Backup, configuration migration, configuration error | yes: the files are on the box, the last two are the only way out | in the daemon |
| Tariffs | partly: a tariff with monthly prices needs a new price every month | editor process |
| Scenario configurator, house configurator | no: only when the house or the tariff changes | editor process |
| Setup assistant | no: once | editor process |
| Analysis | no: only looks back, but reads the log on the box | editor process, the most of all |
| Monitor (expert version only) | no | in the daemon, about 25 MB more, stay until the restart |

All editor pages share one process: 85 to 105 MB with one of the configuration pages, 145 to 220 MB with the analysis (it keeps a year of quarter hours; how much that is depends on the log), 225 MB at most. It ends 15 minutes after the last input and is the first to go when memory runs out. Nothing is moved before the test on the Pi has shown what is free. If it is too much, the analysis goes first, then the house configurator and the setup assistant; the configuration pack already carries a configuration prepared elsewhere to the box. The monthly price and the choice of tariff then still need a small form in the daemon.

## Image without Streamlit

`docker/Dockerfile` builds two images from the build argument `EARNIE_IMAGE_UI`. `streamlit` (default) is the released image with the same packages as before. `web` leaves out `streamlit`, `starlette` and `plotly`, takes `earnie-tared` without its extra `ui` (`docker/image_deps.py`), and so loses everything these bring along: Altair, `pyarrow`, pydeck, Pillow, protobuf and others.

```bash
python -m scripts.build_container --ui web --tag earnie-web:test
```

- `--ui web` needs its own `--tag`; the default tags belong to the image with Streamlit. The release workflow does not build the web image.
- The browser's `plotly.min.js` comes from the same Plotly version range, as a file in `ui/web/static/`. Without the file, `server.py` takes it from the installed package (development), and without both it stops the start.
- `EARNIE_UI` is preset to the UI of the image. `EARNIE_UI=streamlit` in the web image ends with an error.
- `tests/test_web_ui_image.py` imports the daemon, all web pages and all editor pages while the left-out packages cannot be imported.

Measured on the PC (amd64, 2026-12-26):

| | with Streamlit | web |
| --- | --- | --- |
| Files in the container | 823 MB | 446 MB |
| Compressed image | 254 MB | 145 MB |
| Editor process, house configurator (PSS) | 156 MB | 126 MB |
| Editor process, tariffs (PSS) | 137 MB | 110 MB |

pandas loads `pyarrow` whenever it is installed; that is what the editor process saves. The daemon stays at about 115 MB.

### Home Assistant add-on

The add-on wraps the image; its build argument `EARNIE_IMAGE` takes another base image for local tests. When the base image presets `EARNIE_UI=web`, `run.sh` starts the web UI on 8501 without nginx and base path, because all its addresses are relative.

- Home Assistant passes on the browser's `Host`, with remote access a public name. The host check therefore accepts requests from the Supervisor (172.30.32.2), but only in the add-on (`EARNIE_INSTALL_CONTEXT=homeassistant_addon`). Everyone else still needs a name of the home network.
- The option `auto_start_main` is dropped without a replacement (decided 2026-12-26): UI and optimizer are one process, so the optimizer always runs. A saved `false` only gives a line in the log. The add-on with Streamlit still uses the option; when the add-on moves to the web image, remove it from `config.yaml`, `translations/`, `DOCS.md`, `run.sh` and `docs/einrichtung/homeassistant-addon.md`, and name it in the release notes.
- nginx also showed the page „Earnie startet noch“. Without it Home Assistant shows its own 502 page until the web UI listens (2 seconds on the PC).
- `ingress_stream` must stay off: the server needs `Content-Length`, which the Supervisor only sends when it reads the whole body first.

Tested with the add-on image behind a stand-in for both proxies of Home Assistant (headers filtered as in `homeassistant/components/hassio/ingress.py`): all pages on desktop and phone width in a frame, charts, download, import with restart. Start test of the add-on image: `python -m scripts.ha_addon_smoke --image <image> --ui web`.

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

- **One process:** the page is served by the service it shows, so there is no Start and Stop, only a restart. `ui/web/restart.py` replaces the process by `exec` (same process id, a container goes on). Without `EARNIE_UI=web` it is refused while a migration is pending, because `main.py` would not come up again; with it the migration page comes up. The browser waits for another `boot` number in `/api/meta` and loads anew. Not yet tried in a container or on Windows.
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

## Configuration migration

- **Restart instead of a daemon start:** after a successful run Earnie restarts at once, so the EHAL port answers again soon. The report stays in the browser; "Weiter zur App" is active as soon as Earnie is back. A reload before that loses the report (Streamlit: too); it is also in `report.json` of the backup.
- **Only a plan someone has seen is carried out:** the browser sends back an id of the plan. A second window, or files changed in the meantime, are refused.
- **Answers** are checked for their type; whether one is missing is decided by the run, because an earlier answer can settle a later question.
- **Configuration error:** as in `app.py`, the page says why and takes a config pack; new are the download of the present files and the restart button for files corrected by hand.

## First start

- Without a configuration the daemon creates the minimal files and waits at its setup gate (`main._closed_setup_gate`), the web UI already answers. It checks again every 60 s, so no restart is needed after the assistant.
- **Pages** (`shell.pages`): Cockpit, Monitor and manual devices appear once planning and the smart home are set up, as in Streamlit. The browser asks for them again after each step while `meta.incomplete` is set.
- **Scenario configurator and tariffs** appear once the house configuration is ready (`is_scenario_editor_unlocked`), as in Streamlit.
- **Start page** meanwhile: Smarthome backend, once that is configured the setup assistant, then EHAL-Com. Streamlit always starts with the backend when live operation is enabled.
- **What is still open** stands above every page (Streamlit: side bar), from `ui/setup_progress.py`.
- **Consumption data** (`ui/web/consumption.py`): the planning needs them from the first run on. In Streamlit they are generated in the Scenario Explorer and renewed in the Monitor; here a card on the page Optimizer service does both, in a process of its own (`scripts/generate_consumption_baseline.py`). When they are missing or outdated, every page says so. They are not generated by themselves: this needs climate data from Open-Meteo.
- **"Jetzt rechnen"** is missing, because the Scenario Explorer does not run on the box.
- **Map:** the browser loads the tiles from OpenStreetMap; the content security policy allows only that host.
- A planned PV system or battery ends up in a comparison scenario, which only the Scenario Explorer calculates.

## Left out of the Cockpit

- Example house (see above) and the start page button: without the Monitor there is nothing to choose; in the expert version `ui.start_page` still applies.

There is no login, as in the Streamlit UI: the port belongs in the home network only.
