# Backlog — current version

This file holds the open work of the version in progress. What comes after it is outlined in the [roadmap](../ROADMAP.md).

Completed items → [Backlog-Erledigt.md](Backlog-Erledigt.md)

Open bugfixes → [Backlog-Bugfixes.md](Backlog-Bugfixes.md)

## Feature Backlog

### Version 2.8.1

- **Note (2026-11-18, maintainer):** **Earnie-TarEd share consent — release gate** and **Grid catalog upkeep** moved here from Version 2.8; 2.8 ships without opening the tariff sharing and with the 2026 levy set. Wherever the items below say "2.8 release", read the 2.8.1 release.
- **Note (2026-12-10, maintainer):** the inverter form labels (Minor change from tester support) are done on `main` (`0ebf599a`, [Erledigt](Backlog-Erledigt.md)) and go into 2.8.1: pick them to `release/2.8` in the release clone (`git cherry-pick -x 0ebf599a`). The levy research for 2027 is in `docs/dev/AT-levies-2027-research.md` (item **Grid catalog upkeep** below).
- **Note (2026-12-10, maintainer):** **Earnie-TarEd share consent — release gate** moved to Version 2.+1: 2.8.0 shipped the toggle with contributions closed on the server, and opening the sharing follows the changed tariff database model and the legal review.

- [ ] **Signal thread — field check of the gapless samples** `[dev]` *(2026-12-10, left from the grid counter mean check)*: the grid check was decided on gapless samples rebuilt from the Prod push feed, not on the raw log of a running signal thread. **Done when:** the raw log (`EARNIE_POWER_SAMPLE_LOG_DAYS`) of an install with the signal thread shows a sample every 30 s also while a cycle runs (no 2-min gap per quarter hour), and `python -m scripts.evaluate_grid_counter_mean --samples-dir <runtime>/power_samples --tz <zone>` on a week of it shows no grid mismatch.
  - **Started 2026-12-10 (maintainer):** NAS Shadow `earnie-dev` runs `2.8.1-dev.1` since 20:23 (raw log on, 21 days). First 14 min: a sample every 30 s, also during the cycles at 20:24 (83 s) and 20:30 (24 s); push times 5–11 s before each sample. Open: run the script on the week up to ~2026-12-17.
- [ ] **Grid catalog upkeep** `[chore]` *(2026-11-07, left from Earnie-TarEd grid fixed fees)*: the values in `share/config/grid_fees.json` come from the 2026 regulations. **Done when:** the levy set holds the 2027 rates and the earnie-server file matches the seed
  - [ ] **Levy set 2027:** update it with the ordinances for 2027. The household rate of the electricity levy is limited to 2026; the rate from 2027 was not confirmed (2026-11-07).
    - **Note (2026-12-10, research):** [`docs/dev/AT-levies-2027-research.md`](../docs/dev/AT-levies-2027-research.md). The Elektrizitätsabgabe returns to 1.5 ct/kWh on 2027-01-01 (sunset of the 2026 reduction; check the law text in the RIS). Förderpauschale and Förderbeitrag are announced to be 0 in 2027; the EAG amendment passed on 2026-12-10 only allows that by ordinance, and neither ordinance is published yet. Add the 2027 set once both are in BGBl. II.
  - [ ] **earnie-server grid file:** add the renewables contribution on the flat fee (3.796 EUR per metering point) and the electricity levy; a package built from the file as it is would replace these seed values (2026-11-07).
  - [ ] **Study packs:** existing study packs do not fit this branch, because `tf1.grid_area_levies` is pending in them and stops a run. After the merge, rebuild them with `make_houses`. Their totals then also hold the fixed amounts (92.18 EUR/year at 20 % VAT) and the VAT on tariff fees; L2 − L3 stays the same when the tariffs are equal on both levels.
- [ ] **SonarCloud code smells — the daemon cycle and the gate value** `[qual]` *(snapshot 2026-11-26, `main`; mechanical cleanup, the complexity splits over 30, the false positives and the split of `main.py` `_main_cycle` done 2026-12-10, [Erledigt](Backlog-Erledigt.md))*: what is left of the Sonar triage after the cleanup.
  - [ ] **Lower the gate value towards 15:** gate value 25 since 2026-12-10 (maintainer decision; skill `quality-gate`; no exception left since the `_main_cycle` split). Local check 2026-12-10: 262 functions over 15 — 31 at 26–30 (split them in the next quality gate, list: `python -m scripts.check_cognitive_complexity --max 25`), 56 at 21–25, 174 at 16–20. Then 20, then 15, one step per quality gate; between gates split a function over the gate value when it is touched anyway.
    - **Parameter counts (`S107`, added 2026-11-30):** `optimizer/milp_model._solve_milp_to_model` (25), `_build_milp_model_with_objective` (14), `optimizer/milp_control_slot._add_control_slot_constraints` (15), `optimizer/thermal_house_sim._step_hour_with_store` (16), `_simulate_rows` (14): bundle into a parameter object when the function is touched, same rule as the complexity below the gate value.
  - **Note:** remaining smaller groups (`S1192` duplicated literals 48, `S1172` unused parameters 33, `S107` too many parameters 23, PHP naming `S100` 22, PowerShell `Write-Host` 21, shell `[[` 20) are left for opportunistic fixes when the file is touched.

- [ ] **Snow switch: checkboxes side by side, shown only when relevant** `[feat]` *(2026-11-30, maintainer)*: the Cockpit panel `ui/pv_snow_panel.py` (spec `docs/dev/pv-snow-switch.md`) renders one checkbox per markable PV plane below each other and always, although it is only needed in winter. **Done when:** both points below work, a test covers each visibility case, and the user docs describe when the switches appear
  - [ ] **Layout:** the plane checkboxes sit side by side (`st.columns`, one per plane; wrap to a new row when there are many planes), each with its status caption below it.
  - [ ] **Visibility:** show the panel only (a) in the winter season, or (b) when the weather forecast or report for the site has snowfall and at the same time the PV delivers no more power that day. A plane that is currently marked keeps the panel visible in any case, so it can still be ended by hand.
  - [ ] **Open points:** define "winter season" (fixed months, or from the site's frost/temperature data); fetch snowfall (Open-Meteo `snowfall` / `snow_depth`, not requested yet); define "no PV power that day" (measured PV below a threshold at a time when the clear-sky forecast expects output).

- [ ] **Grid import measurement: push lag as offset** `[qual]` *(from **Grid import measurement: after the boundary interpolation**, moved here 2026-11-30)*: the field test fitted best with the quarter-hour boundaries about 45 s later (the push lags the meter). Check the lag on a second install before building it in. **Parked (2026-11-30, maintainer):** no second install available; the boundaries stay unshifted until other users report peaks that do not match their operator's bill.
