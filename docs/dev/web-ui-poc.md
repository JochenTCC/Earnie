# Web UI POC: Cockpit and Monitor drawn in the browser

Status: proof of concept (2026-12-25), off by default; continued in [web-ui.md](web-ui.md), which describes the current state. Question: how much memory does Earnie save when the browser draws the pages instead of a Streamlit process, and what would a complete rebuild bring?

## Result

Four planning cycles, PC lab, open windows as named (Cockpit with its savings chart). PSS, variants measured **one after the other**:

| Variant | Daemon | Streamlit | Sum |
| --- | ---: | ---: | ---: |
| Daemon alone, no UI | 171 MB | – | 171 MB |
| **Today:** Streamlit, Cockpit + Monitor | 143 MB | 216 MB | **359 MB** |
| Streamlit, Cockpit only | 145 MB | 177 MB | 322 MB |
| Web pages, Streamlit still running unused | 167 MB | 145 MB | 312 MB |
| **Web pages, Cockpit + Monitor, no Streamlit** | 187 MB | – | **187 MB** |
| Web page, Cockpit only, no Streamlit | 168 MB | – | 168 MB |
| Same, without `pyarrow` | 120 MB | – | 120 MB |

**Correction:** the first version of this document said 290 → 124 MB. Its variants ran at the same time, shared the library pages and therefore looked too small. The saving is nearly the same (**172 MB**, before 166), but it is 48 % and not 57 %, and the daemon needs more than stated. Each value here is one run.

- The saving needs the Streamlit process to be off; with an unused one it is 48 MB. Planning cycles took equally long in all variants (about 0.35–0.6 s once warm; one waited 60 s for its trigger).
- The Monitor costs 37 MB in Streamlit and 19 MB as a web page.
- Freed heap has to be returned (`malloc_trim` after each answer, `ui/web/server.py`): 10 MB here, about 60 MB while paging through the history.
- `pyarrow` is loaded by pandas only because Streamlit installs it. Without it the daemon is 48 MB smaller, of which 21 MB are private data; the rest are library pages the kernel can drop. The Pi study measured only about 8 MB. All 16 available golden-master cases pass without it; the test suite was not run without it.

## Extrapolation to a complete rebuild

| | Today | POC, Streamlit off | Complete rebuild (estimate) |
| --- | ---: | ---: | ---: |
| Daily use, two windows | 359 MB | 187 MB | about 195 MB |
| After visiting every configuration page | about 390 MB | Streamlit has to run: at least 340 MB | 205–220 MB |

- Loading the logic of all other pages adds about **7 MB** (`import_cost.py`, stand-ins for Streamlit and Plotly, Scenario Explorer left out). The 10–25 MB of working data on top is an assumption: visiting those pages adds about 30 MB in the Streamlit process.
- So the two rebuilt pages already bring nearly the whole saving **in daily use**. The rest only makes it permanent, because nothing needs Streamlit any more.
- Middle way: start Streamlit only for configuration. That puts 145 MB and more on top while someone configures, which a 1 GB box with a large house does not have.

### Earnie-Box with 1 GB (calculated, not tested)

Pi 5, 24 h runs of 2026-12-19/20 with a 192 MB Java heap: 1,022 MB in use with Earnie and two windows, 656 MB without Earnie. Earnie's 366 MB there match the 359 MB here. About 985 MB are usable on 1 GB; a large house needs 60–145 MB more while solving.

| Step (cumulative) | In use, small house | Free, small house | Free, large house |
| --- | ---: | ---: | ---: |
| Today | 1,022 MB | −37 MB | −97 to −182 MB |
| Cockpit + Monitor as web pages, Streamlit off | 843 MB | 142 MB | −3 to 82 MB |
| Monitor left out | 824 MB | 161 MB | 16 to 101 MB |
| No `pyarrow` (8–48 MB), Java heap 128 MB (0–64 MB) | 712–816 MB | 169–273 MB | 24 to 213 MB |
| No Docker service (about 100 MB, estimate) | 612–716 MB | 269–373 MB | 124 to 313 MB |

The target of 25 % free is 246 MB. Not included: overlay file system and RAM buffers, updates, a large plant in OpenEMS. zram is not included either; it was active in all Pi runs.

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
