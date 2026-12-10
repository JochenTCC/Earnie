# PV snow switch — design note

Status: implemented 2026-11-29; open questions Q1–Q6 approved as proposed (§ 8), deviations in § 9; panel layout and visibility § 12 (2026-12-10).
Backlog: **PV snow switch** in `backlog/Backlog.md` (Version 2.+1 block).

## 1. Problem

Live case 2026-11-28: clear sky, forecast ≈ 4 kW, snow-covered modules deliver ≈ 0. Only slot 0
of the planning matrix takes the measured PV (`data/live_consumption.apply_live_snapshot_to_matrix`);
slots 1…n keep the forecast.solar / Open-Meteo value. Each 15-min re-plan therefore expects PV
in the next hours: no cheap grid charging, battery discharged "to be refilled by PV", flexible
and PV-follow consumers moved into hours without PV.

## 2. What exists today (checked)

| Topic | Finding |
|---|---|
| Forecast per plane | `data/pv_forecast.get_hourly_pv_forecast_by_system_for_hours` → `{pv_system_id: [kW per slot]}`; summed by `sum_pv_forecast_by_system`. Only live caller: `data/live_planning_matrix.assemble_live_planning_rows` (writes `expected_p_pv` and `expected_p_pv_by_system`), plus the legacy `profile_manager.get_forecast_vectors` (24 h, sum only). |
| `forecast_scale` | Not implemented yet (only planned, **PV forecast calibration factor**, Adaptation P3). |
| Slot length | Planning slots are quarter-hours (`PlanningWindow.slot_datetimes`), the daemon re-plans every 15 min. |
| Measured PV per plane | Optional: `pv.{id}.sens_pv_production_active` (DC W, role `pv.json`). |
| Measured PV per inverter | Mandatory when PV is attached: `inv.{id}.sens_inv_power_pv` (DC W). Read via `ehal_live.collect_scoped_pv_live_w()`. |
| Typical site | E.g. two planes on one inverter with only the inverter-level PV mapped — **no per-plane measurement** in Earnie (see § 9 for one cause). |

Consequence: the auto release must work on the **measurement group** of a marked plane: the plane
itself when `pv.{id}.sens_pv_production_active` is mapped, otherwise the inverter it is attached to.

## 3. Where the factor is applied

- **Separate factor `snow_factor`**, multiplied with the (future) `forecast_scale`, not an override
  of it. Reason: the calibration factor is a long-lived property of the plane, the snow factor a
  short event with its own end; an override would lose the calibration while active and make the
  release logic restore a value. With both: `effective = forecast × forecast_scale × snow_factor`.
- **Point of application:** `data/live_planning_matrix.assemble_live_planning_rows`, right after
  `get_hourly_pv_forecast_by_system_for_hours`, before the sum — on the per-plane series, for
  **all slots**. `data/pv_forecast.py` keeps returning the raw weather forecast (it also feeds
  the PV forecast compare logger / shadow feed, which must stay raw). The pure function
  `apply_snow_factors(by_system, factors) -> by_system` lives in a new module
  `data/pv_snow.py`; the planned `forecast_scale` goes into the same place later.
- Slot 0 is unchanged: `apply_live_snapshot_to_matrix` still overwrites `expected_p_pv` with the
  measured value afterwards (test guards this).
- Values: factor per plane in [0, 1]; the switch sets **0** ("covered"). UI offers only 0 in step 1
  (see Q2). The unscaled per-plane series of slot 0 is kept on the matrix row as
  `expected_p_pv_by_system_raw` for the release check and the run log.
- Replays / regression / Scenario Explorer: unaffected (they do not call
  `assemble_live_planning_rows`, and the state file is a live runtime file). The live UI preview
  (`ui/live_mode.py`) builds the matrix via the same function and therefore shows the scaled plan.

## 4. State

New runtime file `runtime_store/pv_snow_state.json` (via `runtime_path`, survives daemon and
container restart; not a pack file, no migration):

```json
{
  "planes": {
    "roof_south": {
      "factor": 0.0,
      "since": "2026-11-28T08:10:00+01:00",
      "until": "2026-11-29T12:00:00+01:00",
      "set_by": "ui",
      "good_cycles": 0
    }
  },
  "history": [
    {"plane": "roof_south", "since": "…", "ended": "…", "reason": "measured_share"}
  ]
}
```

- `until` is mandatory; an entry without it is a load error (fail loud, no silent "forever").
- `history` keeps the last N (e.g. 50) ended entries: input for **PV yield watcher** (leave snow
  days out) and for the UI ("released at 10:45 — PV back").
- Unknown plane id (plane deleted in the configurator) → entry dropped with a WARN on load and a
  history row `reason: "plane_removed"`.

## 5. Release rules (each ends the entry, history `reason`)

1. **Measured share** (`measured_share`): in a daemon cycle the check runs only when the raw
   forecast of the marked planes in the group is large enough to judge
   (≥ 0.1 kW per kWp of the marked planes, see Q3). Share = measured group power ÷ expected group
   power, where
   - per-plane measurement: measured = `pv.{id}.sens_pv_production_active`, expected = raw
     forecast of that plane;
   - inverter group: measured = `inv.{id}.sens_inv_power_pv`; expected = raw forecast of the
     **marked** planes on that inverter; the unmarked planes' raw forecast is subtracted from the
     measurement first (`max(0, measured − Σ raw unmarked)`).
   Share ≥ 50 % in **3 consecutive** judged quarter-hours (≈ 45 min, § 10) → release of all marked planes of
   the group (with an inverter group the planes cannot be told apart). Cycles that are not
   judgeable (dark, low sun) neither count up nor reset `good_cycles`; a judgeable cycle below the
   threshold resets it.
2. **Time limit** (`until`): checked at the start of every cycle and on UI render.
3. **Manual** (`manual`): button in the UI.

Measured value missing / unreadable in a cycle → cycle not judgeable, WARN in the log (no release,
no reset); the time limit still applies.

Comparison basis: forecast is DC-side (before η_inv), the measurement is DC too
(`sens_inv_power_pv`, `sens_pv_production_active`), so no η_inv step in the ratio.

## 6. UI

- **Monitor page** (`ui/pages/page_cockpit.py`), panel like the EV assignment panel, collapsed
  when inactive:
  - Inactive: button **"❄️ Schnee auf den Modulen"** → marks all planes, end default (Q1);
    expander "Einzelne Flächen" with a checkbox per plane (label from the configurator) and the
    end time.
  - Active: info box "Schnee-Schalter aktiv: Dach Süd, Dach West — seit 08:10, endet spätestens
    morgen 12:00 oder sobald die PV wieder ≥ 50 % der Prognose liefert", button
    **"Schnee-Schalter beenden"**, per-plane release.
  - After a release: one-line note for the rest of the day ("Schnee-Schalter um 10:45 beendet:
    PV wieder da").
- Writes go through a small store API (`runtime_store/pv_snow_state.py`), then `st.rerun()`
  (rule `streamlit-ui-state.mdc`: no widget-key write after render, pending pattern for the
  per-plane checkboxes).
- The daemon picks the state up at the next cycle; the UI offers "jetzt neu planen" only if that
  path already exists for other switches (not new here).

## 7. Run log

- Daemon log line per cycle while active: `PV-Schnee-Schalter aktiv: roof_south×0.0 bis … (Prognose
  Slot 1…n reduziert um X kWh)`; release: `PV-Schnee-Schalter beendet (roof_south): measured_share
  62 % über 3 Zyklen`.
- Optimization history row (`optimization_history`): field `pv_snow` =
  `{"planes": {"roof_south": 0.0}, "until": "…"}` or absent when inactive, plus
  `pv_forecast_raw_kw` next to the existing `forecast_pv_kw` while active, so the run is traceable
  in dumps.

## 8. Open questions (need the maintainer's OK)

- **Q1 — default end:** proposal: **next day 12:00 local** (snow that lasts survives one
  morning check; re-activate daily if needed). Alternatives: today's sunset; free date/time
  input with max. 3 days. The UI allows changing the end in the per-plane expander (max. 3 days).
- **Q2 — factor values:** step 1 only 0 ("bedeckt"). Partial values (e.g. 0.5 "teilweise") later
  if needed?
- **Q3 — release thresholds:** share 50 %, 3 consecutive judged quarter-hours, judgeable only when the
  raw forecast of the marked planes ≥ 0.1 kW/kWp. Fixed constants in code (documented), or
  `plant` fields in the house configuration? Proposal: constants first.
- **Q4 — inverter group:** with only `inv.*.sens_inv_power_pv` (e.g. a site with two planes on one inverter) one plane of the
  group cannot be released alone; a release ends all marked planes on that inverter. Acceptable?
  (Otherwise manual release only for groups without per-plane measurement.)
- **Q5 — "Auto-Hinweis"** (Earnie asks "Schnee auf den Modulen?") stays out of this change
  (backlog "Later (optional)"). OK?
- **Q6 — main.py:** the release check needs the live per-inverter PV and the raw slot-0 forecast;
  it runs in `main.py` right after the existing `ehal_read` phase (a new helper call, no change to
  the ESS min-SoC code the other session added). OK?

## 9. As built (2026-11-29)

- Code: `runtime_store/pv_snow_state.py` (state), `data/pv_snow.py` (factor, groups, release,
  `run_daemon_check`), `data/live_planning_matrix.py` (application), `main.py` (call after
  `ehal_read`, history field), `ui/pv_snow_panel.py` + `ui/pages/page_cockpit.py`. Tests:
  `tests/test_pv_snow_switch.py`.
- Run log: field `pv_snow` = `{"planes": {id: factor}, "until": {id: iso}}`; the proposed
  `pv_forecast_raw_kw` was left out — the raw slot-0 values are on the matrix row
  (`expected_p_pv_by_system_raw`, in `live_optimization_debug.json`) and the daemon log names
  measured / expected / share per group.
- Release check without `expected_p_pv_by_system_raw` on row 0 (plane marked after the matrix
  was built in the same cycle) uses `expected_p_pv_by_system`, which is raw in that case.
- A plane entry without forecast series (plane removed) is not applied in the matrix (WARNING);
  the daemon check ends it with reason `plane_removed`.
- UI: inactive → button "❄️ Schnee auf den Modulen" (all planes, default end) plus expander
  "Einzelne PV-Felder / Ende wählen" (multiselect, date + time, ≤ 3 days); active → info box,
  "Schnee-Schalter beenden" and one button per plane; a caption names the last release of the day.
- Per-plane measurement needed a bug fix first: empty push keys
  `pv.{id}.sens_pv_production_active` were stripped on every PV save and by the dm4 steps
  (`tests/test_pv_push_key_activation.py`). After deploy the PV-field signals must be switched on
  in the signal list; until then, e.g. a site with two planes on one inverter is checked per inverter.

## 10. Review fixes (2026-11-29)

- `data/pv_snow.run_daemon_check` never raises: any error is logged as ERROR and returned
  as `pv_snow = {"error": …}`; the cycle plans and writes setpoints as usual.
  `live_planning_matrix._snow_factors_for_planning` logs an unreadable state file as ERROR and
  plans with the unscaled forecast (visible: ERROR line, run-log `pv_snow.error`, Monitor error
  with "Schnee-Schalter-Zustand zurücksetzen").
- Groups that cannot be measured (plane without inverter, missing raw slot-0 series, missing
  live value) are "not judgeable" with a WARNING; kWp 0 or forecast 0 is never judgeable
  (was a division by zero). The panel offers only planes with inverter and kWp > 0
  (`pv_snow.markable_planes`).
- `good_cycles` counts judged quarter-hours (`last_counted_slot`), not daemon cycles.
- Writes are atomic (`write_json_atomic`); the daemon re-reads the file right before saving and
  merges its change (`pv_snow_state.merge_daemon_result`, entry identity = plane + `since`), so a
  UI click during the live read is kept.
- Panel: while planes are active, the other markable planes can be added; options are the label,
  or `label (id)` when two planes share a label.
- A state file of the first build lacks `last_counted_slot`; it loads as `None` (only this key;
  any other missing field stays a load error), so an active switch survives the update.

## 11. Longer switch: frost-free day, planned end, checkboxes (2026-11-29, round 3)

Maintainer request: the switch stays on "until PV delivers enough again or there has been a day
without frost"; checkboxes instead of buttons. Rules approved as proposed.

- **Safety limit:** `until = since + 14 days`; no user-chosen end any more. Measured-share rule
  (≥ 50 % in 3 quarter-hours) and manual end stay.
- **Frost-free day (release):** `data/pv_snow.sample_frost`, one outdoor sample per quarter-hour
  per plane (`last_temp_slot`, same idea as `last_counted_slot`), bucket
  `frost_day = {date, frost, samples}`. Source: measured `sens_temperature_outside` when mapped
  and readable (`read_optional_temp_c`), else the Open-Meteo value of the current hour; no
  source → no sample (WARNING). On the first sample of a new day the finished day D is judged:
  it counts only when D > activation day (planning timezone) and it has samples for ≥ 80 % of
  its quarter-hours (`quarter_hours_in_day`, 92/96/100 on DST days); a day with fewer samples
  does not count (WARNING, no silent pass). No sample below 0 °C → release, reason
  `frost_free_day`. Why 80 %: a restart or a short outage must not void the day, but a day
  with hours of missing data cannot prove "never below 0 °C".
- **Planned end (planning):** `pv_snow.planned_end` / `planned_ends`: end of the first day D
  after the activation day that is frost-free — today = samples seen so far plus the forecast
  from the current hour on, later days = the whole-day Open-Meteo forecast (up to 15 days,
  `fetch_day_forecasts`, one fetch for all planes, the module's 30-min cache). None found →
  `until` (`no_frost_free_day_in_forecast`); forecast unavailable → `until` (`no_forecast`,
  WARNING). Planning without PV up to the safety limit is the conservative side (grid charging
  that may turn out unnecessary), and the measured-share rule still ends it as soon as PV is
  back. `live_planning_matrix` passes `(factor, planned_end)` per plane to
  `apply_snow_factors`, which scales only slots starting before the planned end. The daemon
  stores `planned_end` / `planned_end_reason` per plane for the panel and the run log
  (`pv_snow.planned_end`).
- **Older files:** dev.45 entries (no `frost_day`) load with the frost fields empty and
  `until = since + 14 days` (`pv_snow_state._upgrade_legacy_entry`); every other missing field
  stays a load error.
- **Panel:** one checkbox "❄️ <Label> verschneit" per markable plane; tick = activate,
  untick = end (`on_change`). The value is set from the state file before each widget renders,
  so an automatic release shows unticked on the next rerun. Active planes show since and
  "Planung ohne PV bis …" with the end reason. A caption names marked planes without their own
  `pv.{id}.sens_pv_production_active` activation (release checked on the inverter sum) and
  points to the signal list. Removed: "Schnee auf den Modulen" button, multiselect, end
  date/time, end buttons.
- Correction to § 2: planning slots are quarter-hours (`hourly_slots_inclusive` steps 15 min);
  the reduced energy in the log uses 0.25 h per slot.

### 11.1 Review fixes (2026-11-29, round 4)

- Measured outdoor temperature: `pv_snow._read_measured_outdoor_c` resolves the plant binding
  with the loaded house profile (`load_default_house_profiles_doc`); with `house_doc=None` it
  always resolved to "" and every sample came from Open-Meteo. "Measured" = the EHAL push inbox
  (`read_optional_temp_c` → `fetch_loxone_generic_value`), i.e. Loxone push and the HA push
  carrier; HA without push and OpenEMS have no read path for this field, so they use
  Open-Meteo. Unmapped → Open-Meteo silently by design (documented); mapped without value,
  read error or house profile not loadable → WARNING, Open-Meteo for that quarter-hour. The read
  never raises into the daemon check.
- `frost_day.date` is parsed in `_validate`: a broken date is a load error (panel reset path)
  instead of an exception in every daemon cycle.
- `fmt_moment(..., is_end=True)`: only end times show midnight as "<day before> 24:00".
- The panel hint about planes without their own PV signal reads components.json itself and
  shows nothing when the file cannot be read.

## 12. Panel layout and visibility (2026-12-10)

Backlog **Snow switch: checkboxes side by side, shown only when relevant**. Maintainer decision
2026-12-10: the backlog's "winter season or (snowfall and no PV today)" is replaced by one rule.

- **Visibility:** with no plane marked, the panel renders only when
  `pv_snow.frost_today_or_tomorrow` is true: the Open-Meteo forecast (`fetch_day_forecasts`,
  whole local days, `PANEL_FROST_DAYS = 2`) has an hour below 0 °C today or tomorrow. Reason:
  snow without frost hardly stays on the modules, and the switch itself ends on the first
  frost-free day, so a snowfall fetch and a "no PV today" measurement are not needed. A marked
  plane keeps the panel visible in any case (it must stay endable by hand). A forecast that
  fails or lacks a day shows the panel with the caption "Temperaturprognose nicht verfügbar
  (…)" — the switch stays usable. Hidden panel = no checkboxes; the line naming today's last
  end (`_render_recent`) still shows (review of d146dbc9: a frost-free-day end otherwise hid it).
- **Layout:** one `st.columns` row per up to `_COLUMNS_PER_ROW = 3` planes, columns =
  `min(planes, 3)` so two planes get half the width each (labels were cut in three columns);
  the status caption sits in the plane's column below its checkbox.
- Tests: `tests/test_pv_snow_switch.py` (`test_panel_*side_by_side*`, `*two_planes*`,
  `*hidden_without_frost*`, `*frost_tomorrow*`, `*frost_earlier_today*`,
  `*stays_visible_while_a_plane_is_marked*`, `*hint_when_forecast_fails*`,
  `test_frost_today_or_tomorrow_rejects_incomplete_forecast`).
