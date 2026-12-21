# Test environment for the user tests — concept (SetupAssistant P8)

Dec 21, 2026 · **Place, storage and consent decided by the maintainer 2026-12-21 as proposed; built 2026-12-21 (§ 12)** ·
Backlog: `backlog/Backlog.md`, **SetupAssistant P8** · Assistant: [setup-assistant.md](setup-assistant.md)

Marks: **[Finding]** (checked on `main`, 2026-12-21), **[Proposal]** (accepted 2026-12-21, see § 11), **[Open]**.

## 1. Goal

From 2027-01-14 about five people without smarthome knowledge set up Earnie alone, one after the other:
empty start → setup assistant → simulation (present tariff against the dynamic vkw tariffs) → result
stored as `Testkandidat-<date>-<number>` → reset to empty.

**Done when:** two test runs in a row work without manual file work, each from the empty start to a stored
result, and the second starts without data of the first.

## 2. What exists and what is missing

**[Finding]** Checked by reading the code, by driving `app.py` with AppTest and by running the simulation
for an invented house in Vorarlberg in a throwaway folder.

| Step | Today | Missing |
| --- | --- | --- |
| Empty start | Bootstrap creates an empty configuration in any folder (`EARNIE_ENV_PATH`); the assistant is the start page | a folder of its own for the test, with no inherited `EARNIE_*` paths |
| Configuration | Assistant P1–P5 | defects 1 and 3 below |
| Simulation | „Jetzt rechnen“ generates the consumption data and starts the run | defect 2; the vkw comparison (§ 5) |
| Store the result | `runtime/backtesting_log.json`, `backtesting.csv`, config pack builder | naming, collecting, running number |
| Reset | by hand: stop, delete folders, start | everything |

### Defects that block the path today

| No. | Finding | Seen with |
| --- | --- | --- |
| 1 | After „Übernehmen“ the app shows the page „Konfigurations-Migration“ instead of the result. The assistant writes components without the required signal keys, so the step `dm4.required_signal_activation` counts as pending. | every variant with PV, battery or EV; confirmed in `app.py` |
| 2 | The simulation process ends at once with a circular import (`data.market_prices` → `data.ols_forecaster` → `optimizer` → `data.price_forecast_live` → `data.market_prices`). A heating or a battery with a wear block hides it, because the configuration then loads the modules in an order that works. | houses without heating and battery; also in the checkout of the 2.8 line |
| 3 | The simulation fails with „battery_wear fehlt in batteries[]“, up to a minute and a half after the start. The assistant writes no wear block, although § 5.5 of its concept names wear as a type default. | houses with a battery |

With 1–3 worked around by hand, the simulation ran through. No existing test covers the way from
„Übernehmen“ to a finished run. The three are ordinary defects of the product; each is fixed with a
regression in `tests/test_setup_assistant_to_result_regression.py`.

### Suitability of the two building blocks

- **Online demo** (`runtime_store/cloud_demo.py`): each browser session gets an empty temporary folder.
  It runs v2.8.0, which **does not contain the setup assistant**. The workspace hangs on the browser
  session: reloading the page starts empty again and the person's input is gone. The temporary folders are
  never deleted by Earnie. Files in the container do not survive a restart, so results would need a
  way out.
- **Greenfield stack** (`docker/compose/greenfield.yml`): persistent folder, reset by hand. It starts the
  optimizer daemon and shows the live pages, neither of which the test needs, and the local
  `greenfield/` folder already holds other data. An image build is needed for every fix.

**Consequence for the fallback:** „run the test in the online demo“ works only after a version with the
assistant and the three fixes is deployed there. That is a release decision and must be made before the
test day, not on it.

## 3. Place

**[Proposal] The maintainer's PC, as a separate instance of the app in the venv**, port 8534, reachable only
from the PC itself (`localhost`). The test person sits at the PC or gets control by screen sharing.

| | Maintainer's PC | Own container | Online demo |
| --- | --- | --- | --- |
| Assistant available | yes (`main`) | after an image build | after a deploy |
| Page reload keeps the input | yes (fixed folder) | yes | no |
| Computing time | 24 cores | same machine, or slower on a NAS | small shared container, not measured |
| Personal data | stays on one machine | stays with the operator | on a third party's server |
| Fix between two persons | restart | new image | new deploy |

Limits: one person at a time, and the maintainer has to be there. Both fit five supervised tests. A
container gains nothing on the same PC; it becomes interesting if people are to test unattended later.

## 4. Start and reset

**[Proposal]** One launcher, `python -m scripts.run_user_test --root <folder>`. It owns the test folder:

```text
<root>/
  .earnie-user-test          marker, written by the launcher
  workspace/                 config/, runtime/, cache/ of the current person; deleted on reset
  results/Testkandidat-2027-01-14-01/
  counter.json               last number per date
```

- The launcher starts Streamlit as a child process with `EARNIE_USER_TEST=1`, `EARNIE_ENV_PATH=<root>/workspace`,
  the weather cache inside the workspace (its file names contain the coordinates), planning pages only and
  no usage ping. All other inherited `EARNIE_*` path variables are removed.
- **Reset:** the button „Nächste Testperson“ asks for confirmation. The app only requests the reset; the
  launcher ends the child process, deletes `workspace/` and starts again. A new process is the simplest
  guarantee that no cached value of the first person survives; clearing the many in-process caches one by
  one would have to be kept complete forever.
- **Protection:** the reset deletes only `<root>/workspace`, and only if the marker exists and the resolved
  path lies directly under `<root>`. The launcher refuses a root that is inside a git repository, that is
  or contains `earnie_env`, or that is a non-empty folder without the marker. There is no default for `--root`.
- If a result is not stored yet, the confirmation says so; the reset is then possible only with a second,
  explicit choice. While a simulation runs, the reset is locked.

## 5. Simulation

**[Decided 2026-12-21, maintainer]** About 10 minutes per person on 2027-01-14, so nothing is calculated
during the test. The scenarios below are still created at „Übernehmen“; `scripts/user_test_calculate.py`
simulates the full year for every stored house after the appointment (§ 12). The parts on the run during
the session are kept as the original proposal.

**[Finding]** The assistant compares a fixed tariff with aWATTar (`planning.dynamic_import_tariff_by_land`),
not with vkw. The catalog has both dynamic vkw tariffs: `at_vkw_strom_dynamisch` (import) and
`at_vkw_pv_dynamisch` (feed-in).

**[Proposal]** In the test environment the assistant creates these scenarios instead of „Mit dynamischem Tarif“:

1. Ist-Szenario: the person's present tariffs.
2. „VKW dynamisch (Bezug)“: dynamic import, present feed-in.
3. „VKW dynamisch (Bezug und Einspeisung)“: only with PV.

- A scenario that equals the present tariffs is left out, and the proposal says so.
- The vkw tariffs hold for Vorarlberg without the Kleinwalsertal. For another grid area the proposal shows
  an error that names the reason; no other tariff is substituted.
- Planned PV or battery keeps its own comparison scenario as today.
- The run starts with the existing button „Jetzt rechnen“.

**[Finding] Computing time.** Measured on the maintainer's PC with PV, battery, EV, heat pump, three
scenarios and two references: 73 s for July alone; 89 to 165 s per month (January, April, July) with three
runs at the same time. Extrapolated, a **full year takes about 20 to 25 minutes** for such a house. A
smaller house is probably faster; that was not measured.

**[Proposal]** Compute the full year. The result is then a yearly amount without extrapolation and needs no
new calculation code. The wait is planned into the session, with the existing progress display. If it proves
too long in the dry run, the alternative is four single months side by side, labelled as four months;
that needs new code for merging the results.

## 6. What is stored

**[Decided 2026-12-21, maintainer]** Answers and configuration are stored automatically at „Übernehmen“,
without a simulation. The later calculation adds the costs to the stored run.

| Stored | Left out |
| --- | --- |
| `result.json`: id, date, Earnie version and commit, consent (text version, time); after the calculation also period, tariffs, costs per scenario, computing time | name, contact, free text |
| `user_test_contact.json`, only if the person wants the result by mail (2026-12-21): mail address and place name | searched text (may be a street), exact coordinates |
| `answers.json`: the answers of the assistant | searched text and place name; coordinates rounded to one decimal (about 10 km) |
| configuration documents (house profile, components, scenarios) | the same place data, uploads, `.env` |
| after the calculation: `backtesting_log.json`, `backtesting.csv` | `backtesting_window_snapshots.jsonl` (13 to 18 MB per computed month) |

- **Name:** `Testkandidat-2027-01-14-01`. The number counts per day. It comes from `counter.json`, so a
  deleted result never gives its number to somebody else.
- **Writing:** into a temporary folder first, then renamed. A half-written result never carries a valid name.
- **Failure:** a failed write is shown as an error with its reason and leaves the workspace as it is, so
  that the step can be repeated. A failed calculation is reported and leaves the stored house uncalculated,
  so that the next call tries it again.
- **Place:** outside every git repository, enforced by the launcher (§ 4). Results never reach Earnie's
  repository, its tests or its documentation. Tests use invented houses.
- **How long:** until the evaluation is finished, at the latest 90 days after the test. `list` marks
  results that are past the limit; deleting stays a deliberate step.

## 7. Consent and deletion

House data, tariff and consumption of one household can be personal data even without a name, above all
with a location. **[Proposal]**

- The first page of the environment explains in plain words what is stored, for what, how long and where,
  that taking part is voluntary, and that consent can be withdrawn. A checkbox (not preset) and „Test
  starten“ follow. Without consent the test does not start.
- The page also names what leaves the PC while the assistant runs: the searched place goes to the
  geocoder, the coordinates to the weather service (both Open-Meteo), and the browser loads map tiles from
  OpenStreetMap.
- For the example house the person enters no data of their own; the same page applies, so that there is
  only one path.
- At the end the person sees their id and can note it. Withdrawal works with the id:
  `python -m scripts.user_test_results delete <id>`. No list of names and ids is kept; a person who
  loses the id can then not be matched, and the page says so.
- The workspace of the person is deleted with the reset, in every case.

**[Decided 2026-12-21, maintainer]** Text version 2: the page also names the observer's notes (without a
name, no picture or sound), says that the result lies on Earnie's computer (the person may take part by
screen sharing) and that the exact entries are deleted right after the test. New: the result by mail on
request, with a checkbox of its own (not preset); only then the mail address and the place name are stored,
in a separate file next to the result. `list` shows them on the screen, the CSV never contains them, and
`delete` removes them with the result. The mail is sent by hand; sent mails and the notes fall under the
same limit of 90 days and are deleted by hand too. The page says that the costs are calculated after the
appointment from the stored answers (decided 2026-12-21). This concept is not legal advice.

## 8. Reading the results

**[Proposal]** `python -m scripts.user_test_results --root <folder>` with

- `list`: one row per result: id, persons, PV, battery, EV, heating, present tariff, yearly cost per
  scenario, difference to the present tariff, computing time; also as CSV;
- `delete <id>`: shows what will be deleted and asks before it deletes.

Costs are labelled with what they contain, as in the Szenario-Explorer. Opening a stored result in the
Explorer again is left for later.

## 9. Tests

- **Empty start:** a new root gives an empty configuration, and the first page is the consent page, then
  the assistant.
- **Store:** all files are there, no place name, search text or exact coordinates in any of them; a write
  error is visible and leaves no valid folder.
- **Number:** 01, 02 on one day, 01 on the next day, no reuse after a deletion.
- **Reset:** the workspace is empty, results are unchanged; `earnie_env`, a git repository and a folder
  without the marker are refused.
- **Whole path:** assistant → „Übernehmen“ → stored house → reset request, through `app.py`.
- By hand: two persons in a row in the browser, then the calculation of both houses over a full year.

## 10. Order of work

1. Fix defects 1–3, each with a test.
2. Launcher, workspace, reset, consent page.
3. vkw scenarios, storing, running number, result list.
4. Two full runs in the browser, then a dry run by the maintainer.

**Smallest version** that still fulfils „Done when“: steps 1 and 2, the vkw scenarios and storing; the
result list becomes reading `result.json` by hand. Defects 1–3 cannot be left out: without them neither this
environment nor the online demo reaches a result for every house.

## 11. Decisions

**[Decided 2026-12-21, maintainer]** all three as proposed:

| No. | Question | Decision |
| --- | --- | --- |
| E1 | Where does the test run? | separate instance on the maintainer's PC |
| E2 | What is stored, how exactly is the place kept, and for how long? | § 6: without name and address, place rounded to about 10 km, at the latest 90 days after the test |
| E3 | How do people consent? | page with a checkbox before the start; no consent, no test |

## 12. As built (2026-12-21)

| Part | Where |
| --- | --- |
| Folder rules, consent, numbers, storing, reset, list | `runtime_store/user_test.py` |
| Launcher | `scripts/run_user_test.py` |
| List, CSV, deletion | `scripts/user_test_results.py` |
| Calculation after the appointment | `scripts/user_test_calculate.py` |
| Consent page, storing at „Übernehmen“, „Test beenden“ in the sidebar | `ui/user_test_ui.py`, called from `app.py` |
| vkw comparison | `setup_assistant/comparisons.py`, used by `derive_scenarios.py` |

Start (any folder outside the repositories; it is created):

```powershell
.venv\Scripts\python.exe -m scripts.run_user_test --root C:\path\to\test-folder
```

Calculate all stored houses after the appointment (one after the other, without supervision; a house that is
calculated already is skipped; the exchange prices are kept in `<root>/prices` for all houses, so a repeated
call after a failed download asks only for the missing months):

```powershell
.venv\Scripts\python.exe -m scripts.user_test_calculate --root C:\path\to\test-folder
```

Read and delete results:

```powershell
.venv\Scripts\python.exe -m scripts.user_test_results --root C:\path\to\test-folder list --csv C:\path\to\results.csv
```

```powershell
.venv\Scripts\python.exe -m scripts.user_test_results --root C:\path\to\test-folder delete Testkandidat-2027-01-14-01
```

The result of the current person can be deleted only after „Nächste Testperson“; the open page would
store it again.

Deviations and additions:

- `EARNIE_USER_TEST_ROOT` (set by the launcher) switches the mode on; there is no separate flag. The app
  stops with an error when its configuration folder is not the workspace of that root.
- Only „Einrichtung“ and „Hauskonfigurator“ are in the navigation, so nobody can start a simulation.
- A correction after „Übernehmen“ (also in the Hauskonfigurator) is stored with „Nächste Testperson“ as
  `lauf-02` under the same id; nothing is overwritten. The list, the CSV and the calculation use the last run
  of each person. `--reset` of the launcher does not store such a correction.
- The calculation uses an empty workspace per house inside the person's result folder and deletes it
  afterwards. It works with the place rounded to about 10 km and with the last 12 months at the time of the
  calculation, not of the test.
- A consumption CSV that a person uploads in the Hauskonfigurator is not stored; the calculation
  refuses such a house with an error that names the field.
- House profile ids are replaced (`haus_1`), because they contain the place name. The name of the place and
  the searched text are replaced in all stored texts, also in labels the person typed.
- The star rating dialog is off in the test environment; nothing is reported to a server.
- Battery wear is off in the type defaults, as for a new battery in the Hauskonfigurator, and shown in the
  proposal. Replacement cost and cycle life are not asked. Without wear the simulation cycles the battery
  for small price differences too, so savings with a battery can come out too high.

Dry run in a real browser: `tests/apptest/e2e/test_user_test_two_runs.py` (by hand, needs
`EARNIE_E2E_USER_TEST=1`): two persons in a row up to the stored house, then the calculation of both. On
2026-12-21 a house with PV took about 3 to 4 minutes to calculate, with or without battery, without EV and
heating. Houses with EV and heat pump take longer (estimate in the spike: 20 to 25 minutes, not measured
over a full year).
