# Plan: cognitive complexity gate value 25 → 15

Draft 2026-12-10, decided 2026-12-11 (§ 4), done 2026-12-11 (§ 5). Backlog item **Lower the gate value towards 15** (under **SonarCloud code smells — the daemon
cycle and the gate value**, `backlog/Backlog.md`). Metric, scope and the transition rule are in the skill
`quality-gate` § 4; this document plans how to get from the transition to the target.

**Done when:** `python -m scripts.check_cognitive_complexity` (default `--max 15`) exits 0 on `main`, the
transition rule ("gate value 25, then 20, then 15") is gone from the skill `quality-gate`, and SonarCloud shows
no open `python:S3776` issue in the analysed scope.

## 1. Starting point (measured 2026-12-10, `main`)

`python -m scripts.check_cognitive_complexity`: **261 functions over 15 in 169 files** (the backlog note says 262;
one fell under 15 since).

| Package | 26–30 | 21–25 | 16–20 | Total |
|---|---:|---:|---:|---:|
| `ui` | 7 | 7 | 40 | 54 |
| `integrations` | 8 | 12 | 31 | 51 |
| `house_config` | 5 | 13 | 26 | 44 |
| `optimizer` | 3 | 8 | 32 | 43 |
| `runtime_store` | 4 | 8 | 24 | 36 |
| `data` | 2 | 1 | 12 | 15 |
| `house_sim` | 1 | 5 | 5 | 11 |
| `ehal` | – | 1 | 3 | 4 |
| `opendata`, `settings`, `simulation` | 1 | 1 | 1 | 3 |
| **Total** | **31** | **56** | **174** | **261** |

Notes:

- The gate value 25 is **not met yet**: the 31 functions at 26–30 are the open in-gate work of the next quality
  gate.
- Three `house_sim` pairs are the same code twice (`house_sim/core/*` and its copy under
  `house_sim/ha_integration/custom_components/earnie_house_sim/_core/`, kept equal by
  `scripts/sync_house_sim_integration.py`): splitting the core and syncing fixes both.
- The check takes about 0.5 s on the whole scope (`complexipy`, dev extra).

## 2. Why the current plan is too slow

The backlog plan is "20, then 15, one step per quality gate; between gates split a function over the gate value
when it is touched anyway". Two weaknesses:

1. **Three MINOR versions.** Quality gates run once per MINOR. 25 → 20 → 15 means three gates (2.9.r, 2.10.r,
   2.11.r), and the largest band (174 functions at 16–20) all lands in the last one.
2. **"Split when touched" does not reach the quiet code.** Of the 169 files, 54 changed 10 or more times since
   2026-09-10, but 37 changed at most twice. Those functions stay over 15 until a gate forces them.
3. **Nothing stops new debt.** SonarCloud flags a new function over 15 on the PR, but its quality gate is
   informational, and commits directly on `main` get no PR. Between gates the count can grow again; nothing
   local fails.

## 3. Proposal

### 3.1 Ratchet guard first (one small commit)

*Removed again in § 3.6 after wave 3 (§ 5); kept here as the plan that was followed.*

A test that keeps the count from growing, run by the normal suite (pre-commit and the CI SonarCloud workflow,
both have the dev extra):

- `scripts/check_cognitive_complexity.py` gets a baseline file
  `scripts/cognitive_complexity_baseline.json`: `{"<path>::<qualified name>": <complexity>}` for every function
  over 15 today (261 entries).
- `tests/test_cognitive_complexity_ratchet.py` fails when
  - a function over 15 is **not** in the baseline (new function, or an existing one that grew past 15),
  - a baseline function is **higher** than its baseline value,
  - a baseline entry is **stale** (function now ≤ 15, renamed or gone): the message names the entry to delete,
    so the baseline only shrinks and stays exact.
- `--update-baseline` rewrites the file from the current measurement but **refuses** to add an entry or raise a
  value. A move of a function to another file (mega-file split) shows as "new + stale"; the move is allowed by
  `--update-baseline --allow-moves`, which matches by qualified name and value, so it still cannot grow.
- No separate gate value constant: the baseline cannot grow, so its highest entry is the effective gate value
  (30 on 2026-12-10, 25 after wave 1). `--max 25` stays the quality-gate check until wave 1 is done.
- No suppression comments, as today.
- **Implemented 2026-12-11:** `scripts/check_cognitive_complexity.py` (`--ratchet`, `--update-baseline`,
  `--allow-moves`), baseline `scripts/cognitive_complexity_baseline.json` (261 entries),
  `tests/test_cognitive_complexity_ratchet.py`. Keys are `<path>::<name>` as `complexipy` names the function
  (`Class::method`); two functions over 15 with the same key in one file fail loudly. Like the other complexipy
  test it skips where Windows Smart App Control blocks the native extension; CI runs it in the SonarCloud workflow (full suite with the dev extra).

Effect: from the guard on, every touched function that grows is caught at commit time, and "split when
touched" becomes "may not get worse when touched". The remaining work is a closed list.

### 3.2 Split each function once, straight to ≤ 15

The ladder 25 → 20 → 15 decides the **order**, not the target. A function at 28 that is split only to 25 is
opened again at 20 and at 15. As with the 15 splits over 30 (`6c26b7e8`, each ended ≤ 15), every split goes
straight to ≤ 15. The gate value then drops as a side effect of finishing a wave.

### 3.3 Three waves, file by file

A file is opened once: when a wave touches a file, all its functions over 15 are split, also those of lower
bands. Grouped by the highest function per file:

| Wave | Files (highest function) | Functions split | Gate value after the wave |
|---|---|---:|---:|
| 1 | 27 files with a function at 26–30 | 66 | 25 (met), most of 21–25 gone too |
| 2 | 41 files with a highest function at 21–25 | 69 | 20 |
| 3 | 101 files with a highest function at 16–20 | 126 | 15 |

Wave 1 file list: appendix A. Waves 2 and 3: `python -m scripts.check_cognitive_complexity` at the start of the
wave, grouped by file (the list changes as code moves; do not freeze it here).

Within a wave, work package by package in steps of **≤ 3 files** (skill `quality-gate` § 4), one commit per step.
Packages have no overlapping files, so a wave can run in parallel side sessions, one per package (skill
`parallel-sessions`: children run targeted tests, the parent runs the joint suite and the regression once).

**Timing:** the waves run as `[qual]` chores during development, not only at the quality gate. Reference point:
the 15 splits over 30 took one session. Estimate: wave 1 one to two sessions, wave 2 two, wave 3 four to six
(simpler functions, many need one extraction). With parallel sessions per package the elapsed time is shorter.
The gate value constant (`GATE_MAX`, and the transition line in the skill) is lowered in the commit that ends a
wave, not at the next quality gate.

### 3.4 Proof of no behaviour change, per step

Pure refactor; the same rules as the earlier splits:

- **Tests before the split.** Run the module's tests with coverage
  (`-m scripts.run_pytest tests/<module tests> --cov=<package>.<module> --cov-branch --cov-report=term-missing`).
  If the branches of the function are not covered, first add a characterization test (inputs → current output)
  in its own commit, then split. Untested `ui/` and `integrations/` helpers are the likely cases; the coverage
  baseline of 2026-11-23 covers only the core packages.
- **Migrations** (`house_config/migrate_*`, `needs_*_migration`, `house_config/ehal_bindings.py`,
  `runtime_store/migration/`): old and new code compared on the migration fixture packs, output identical (as in
  `6c26b7e8`).
- **Optimizer** (`optimizer/`): golden-master regression (`python -m scripts.run_regression`) green after the
  package's last step; MILP results unchanged.
- **UI**: Streamlit widget keys, session-state keys and persisted JSON shapes unchanged (rule
  `streamlit-ui-state.mdc`); payload builders (`_battery_save_payload`, `build_scenario_settings`) compared
  on recorded inputs.
- **house_sim**: split the core, run `python -m scripts.sync_house_sim_integration` (checked by
  `tests/test_house_sim_s4_packaging.py`), never edit the copy.
- A bug found while splitting is **not** fixed silently inside the refactor commit: its own commit with a
  failing-then-passing test (hard rule "every bug gets a test").
- Parameter counts (`S107`, backlog sub-item): bundle into a parameter object when the function is split
  anyway; not a goal of the waves.

### 3.5 Split patterns

Most functions over 15 fall into a few shapes; the fix is usually local:

| Shape | Examples | Usual fix |
|---|---|---|
| Migration detectors `needs_*_migration` | `needs_pool_filter_migration` 29, `needs_inverter_migration` 28 | one predicate per legacy shape, `any(...)` over them |
| Tree walkers over nested dicts | `_walk_efm_nodes` 28, `_strip_consumer_marker_nests` 27 | visitor per node kind, guard clauses instead of nested `if` |
| Save payload / settings builders | `_battery_save_payload` 29, `build_scenario_settings` 29 | one helper per section of the payload, merged at the end |
| Validators | `pv_snow_state._validate` 30 | table of (field, check, message), loop over it |
| Cycle hooks | `savings_ledger_daemon._on_cycle` 30 | phase helpers as in the `_main_cycle` split |

No new framework, no base classes for this; prefer guard clauses and named helpers in the same module.

### 3.6 After wave 3

- Remove the transition paragraph from the skill `quality-gate` § 4; the rule is then only "≤ 15, no exceptions".
- Delete the baseline file, `--ratchet` and `--update-baseline`; the ratchet test reduces to "nothing over 15".
- Check SonarCloud's `S3776` list: `complexipy` matched Sonar on 250 of 252 functions, the rest were +1. A
  function at 15 locally may show 16 on Sonar; split those few as well.
- Close the backlog item with the measured numbers ([Erledigt](../../backlog/Backlog-Erledigt.md)).

## 4. Decisions (maintainer, 2026-12-11: all as proposed)

- **D1 Ratchet guard** (§ 3.1) in the normal suite, before wave 1: **yes.**
- **D2 Split straight to ≤ 15** (§ 3.2) instead of only to the next gate value: **yes.**
- **D3 Waves between gates** as `[qual]` chores, gate value lowered at the end of each wave, instead of "one step
  per quality gate" (replaces that part of the decision of 2026-12-10 in the skill): **yes; wave 1 at the latest
  in 2.9.r.**
- **D4 File by file** (§ 3.3): lower-band functions of a file go with the file's wave: **yes.**
- **D5 Parallel side sessions** per package: **yes for wave 3, wave 2 optional.**

Order of work: ratchet guard → wave 1 → wave 2 → wave 3 → § 3.6.

## 5. Progress

- **2026-12-11, ratchet guard** (`99bda60f`, `9e2658ac`).
- **2026-12-11, wave 1:** 66 functions in 27 files split to ≤ 15, five parallel groups by package; baseline 261 → 195,
  nothing over 25. The splits pushed four files over 600 code lines; each was split into sibling modules with
  re-exports (backlog item). Wave 2 on 2026-12-11: 41 files, 69 functions (46 of them at 21–25).
- **2026-12-11, wave 2:** 69 functions in 39 files (plus the two generated `house_sim` `_core` copies) split to ≤ 15,
  six parallel groups; baseline 195 → 126, nothing over 20. Three files that were already over 600 code lines
  before the wave were split into sibling modules with re-exports (backlog item). Wave 3: 126 functions at 16–20.
- **2026-12-11, wave 3:** 126 functions in 101 files split to ≤ 15 in a parallel session (eight groups by package);
  five files over 600 code lines split into sibling modules with re-exports. Nothing over 15 left.
- **2026-12-11, § 3.6 done:** baseline file and the `--ratchet` / `--update-baseline` / `--allow-moves` options
  removed; `tests/test_cognitive_complexity_gate.py` replaces the ratchet test and fails on any function over 15;
  the transition paragraph in the skill `quality-gate` § 4 is gone. Open: the SonarCloud `S3776` check after the
  push (backlog).

## Appendix A. Wave 1 (27 files, 66 functions)

| File | Functions over 15 (complexity) |
|---|---|
| `data/modeled_temperatures.py` | `_location_and_timezone` 27, `build_modeled_temperature_series` 18 |
| `data/pv_snow.py` | `build_groups` 26, `evaluate_release` 19, `sample_frost` 19 |
| `house_config/ehal_bindings.py` | `_strip_consumer_marker_nests` 27, `_promote_ambient_to_plant` 26, `_migrate_house_bindings_in_memory` 22, `ensure_migrated` 19, `needs_ehal_bindings_migration` 17, `_migrate_consumer_io` 16 |
| `house_config/inverter.py` | `needs_inverter_migration` 28, `normalize_inverter` 17 |
| `house_config/migrate_consumer_flex_bindings.py` | `rekey_consumer_flex_bindings` 28 |
| `house_config/migrate_pool_filter.py` | `needs_pool_filter_migration` 29, `promote_pool_filter_in_profile` 19, `_strip_nests` 17 |
| `house_sim/ha_integration/custom_components/earnie_house_sim/__init__.py` | `_register_services` 26 |
| `integrations/ehal_debug_mapping.py` | `_append_battery_write_io` 26, `expected_live_write_fields` 24, `_consumer_is_ev` 23, `build_loxone_setpoint_io_index` 20, `canonicalize_live_display_field` 20, `_all_live_consumers` 19, `_canonicalize_live_union_field` 17 |
| `integrations/ehal_write_test_bounds.py` | `clamp_probe_value` 26, `limit_power_bound_kw` 22 |
| `integrations/loxone_efm_meters.py` | `_walk_efm_nodes` 28, `apply_plant_power_suggestions` 28, `propose_consumer_imports` 28, `_append_rest_subcontrols` 17, `_append_orphan_meters` 16 |
| `integrations/loxone_greenfield_import.py` | `apply_typed_matches` 29, `merge_efm` 26 |
| `integrations/pv_attribution.py` | `collect_scoped_pv_live_from_bindings` 28, `inv_pv_coverage_complete` 19 |
| `opendata/http.py` | `Session.get_json` 27 |
| `optimizer/powerstation_live.py` | `release_virtual_reserves_on_appliance_start` 27, `sync_triggers_from_telemetry` 21, `update_reserve_fill_basis` 18 |
| `optimizer/reserve_price_floor.py` | `reserve_price_floor` 30 |
| `optimizer/sim_reference_flex.py` | `build_rule_based_flex_kw_per_hour` 27, `_move_to_cheapest_block` 21, `build_shaped_flex_kw_per_slot` 17 |
| `runtime_store/cycle_recorder.py` | `collect_recorder_dump_payload` 26 |
| `runtime_store/ehal_push_inbox.py` | `resolve_push_read` 28, `record_push` 21, `derive_state` 16 |
| `runtime_store/pv_snow_state.py` | `_validate` 30 |
| `runtime_store/savings_ledger_daemon.py` | `_on_cycle` 30 |
| `ui/backtesting_deviation_calendar.py` | `build_deviation_calendar_index` 30, `_render_month` 16 |
| `ui/chart_consumer_stack.py` | `_appliance_horizon_energy_kwh` 28, `_active_consumer_bar_columns` 20, `_known_energy_from_df` 16 |
| `ui/house_config_battery_io.py` | `_merge_existing_battery_fields` 27, `_apply_battery_inverter_ownership` 22, `_battery_spec_from_raw` 21, `sync_powerstation_attached_from_consumers` 18, `_strip_attached_from_other_powerstations` 17, `upsert_battery` 16 |
| `ui/loxone_debug_rows.py` | `build_read_rows` 27 |
| `ui/planning_battery_fields.py` | `_manual_consumer_options` 28 |
| `ui/planning_battery_form.py` | `_battery_save_payload` 29, `render_battery_planning_tab` 23 |
| `ui/scenario_form_helpers.py` | `build_scenario_settings` 29 |
