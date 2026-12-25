# Web UI POC: Cockpit and Monitor drawn in the browser

Status: proof of concept (2026-12-25), off by default. Question: how much memory does Earnie save when the browser draws the pages instead of a Streamlit process, and what would a complete rebuild bring?

## Result

Two open windows (Cockpit with its savings chart, Monitor), four planning cycles, PC lab:

| Variant | Daemon | Streamlit | Sum (USS) | Sum (PSS) |
| --- | ---: | ---: | ---: | ---: |
| Daemon alone, no UI | 106 MB | – | 106 MB | 114 MB |
| **Today:** daemon + Streamlit | 105 MB | 185 MB | **290 MB** | 310 MB |
| Today with `MALLOC_ARENA_MAX=1` | 106 MB | 178 MB | 284 MB | 304 MB |
| Web pages, Streamlit still running unused | 124 MB | 118 MB | 242 MB | 259 MB |
| **Web pages, Streamlit not running** | 124 MB | – | **124 MB** | 134 MB |

USS is the memory that is freed when a process ends. Two runs differ by at most 2 MB. The web pages cost the daemon 19 MB: about 3 MB of code, the rest working data (mainly log entries). They save **166 MB (57 %)**, but only if the Streamlit process does not run; with an unused one next to them it is 48 MB. Planning cycles took equally long in all variants (about 0.35 s once warm).

Freed heap has to be returned (`malloc_trim` after each answer, `ui/web/server.py`): without it the daemon jumped from 133 to 187 MB while paging through the history, with it it stayed at 125 MB.

## Extrapolation to a complete rebuild

| | Today | POC, Streamlit off | Complete rebuild (estimate) |
| --- | ---: | ---: | ---: |
| Daily use, two windows | 290 MB | 124 MB | about 130 MB |
| After visiting every configuration page | about 320 MB | Streamlit has to run: about 340 MB | 140–160 MB |

- Loading the logic of all other pages adds about **7 MB** (`import_cost.py`, stand-ins for Streamlit and Plotly, Scenario Explorer left out). The 10–25 MB of working data on top is an assumption: visiting those pages adds about 30 MB in the Streamlit process.
- So the two rebuilt pages already bring nearly the whole saving **in daily use**. Rebuilding the rest brings no further daily saving; it makes the saving permanent, because nothing needs Streamlit any more.
- Middle way: start Streamlit only for configuration and stop it afterwards. Daily use as in the POC, and 118 MB and more on top only while someone configures.
- Raspberry Pi: earlier Pi measurements put the Streamlit process at 205–230 MB. Less the 19 MB, up to 35 MB with reserve, that gives **170–210 MB** net. Not measured on a Pi.
- 1 GB instead of 2 GB: about 1,022 MB are in use today with a small house, about 985 MB would be usable. 812–852 MB would remain in use, 872–997 MB with a large house (60–145 MB more). That is between 113 MB free and 12 MB short, so 2 GB stays the safe choice.

Size of the rest: 135 of 202 modules in `ui/` use Streamlit (about 37,700 lines, 1,400 `st.` calls, at least 220 input widgets). The POC rebuilt the output of two pages and five inputs in about 1,500 lines. The configuration forms are the larger part of the work and save nothing in daily use.

## How it works

- `ui/frontend.py` is the one place chart and page modules take `st`, `go` and `make_subplots` from. The Streamlit process gets the real packages. In the daemon `select_web()` swaps in `ui/web/figure.py`, which records the same calls as Plotly.js JSON, and `ui/web/request.py`, which raises on every rendering call.
- `ui/web/payload.py` puts the answers together from the functions the Streamlit pages use, inputs included. It never reloads the configuration, because that would change the settings of a running cycle.
- `ui/web/server.py` listens on `EARNIE_WEB_UI_PORT`; nothing happens without that variable. One thread builds all answers, and chart answers are kept until plan, ledger or slot change.
- `ui/web/static/` is plain HTML, CSS and JavaScript without a build step. `plotly.min.js` comes from the installed package without importing it.

`tests/test_web_ui_poc.py` runs a planning cycle, builds every answer once with the recorder and once with the real packages (desktop and phone, several windows) and compares them. It also checks that no answer loads Streamlit or Plotly.

## Not part of the POC

- Monitor: simulation details table, energy comparison, snow switch, EV assignment, capacity charge, one-time simulation, notices on an outdated consumption baseline and the base load floor, absence notice, forecast comparison lines, data basis, start page button.
- Cockpit: weekly plan editor, resetting an unreadable inputs file, demo mode, start page button.
- All other pages.
- Operation: `scripts/run_streamlit.py` is still the container start and starts the daemon, and the health check asks Streamlit. Running without Streamlit needs its own start and health check, and the Home Assistant ingress needs a route to the new port.
- Access: no login, like Streamlit today. Home network only; requests for other host names are refused, and writes need an extra header.

## Limits of the measurement

x86 PC with Python 3.13, example house, synthetic log of 30 days, about 70 seconds per run, no 24-hour run, no Pi, no container.

## Repeat

```bash
python -m studies.poc_web_ui.lab build <lab>      # then start main.py and "lab push" once for a real log entry
python -m studies.poc_web_ui.lab history <lab> --days 30
python -m studies.poc_web_ui.measure <lab> <empty work dir>
```

`lab_site/sitecustomize.py` blocks every host outside the PC and answers price and weather requests itself. `measure.py` needs Node with Playwright.
