# Split design: `main.py` `_main_cycle`

Status: **implemented 2026-12-10** (`d7317576`..`eecb3268`, pushed to `main`); design
reviewed by the maintainer the same day (decisions in §8). What the implementation did
differently from this design is in §9. Line numbers in §1–§7 refer to the code before the
split (`5eb075a0`).
Backlog: done, `backlog/Backlog-Erledigt.md` → **Split of the daemon cycle `main.py`
`_main_cycle`**.
Related: `.cursor/skills/quality-gate/SKILL.md` (limits; the `_main_cycle` exception is gone),
`docs/dev/signal-thread.md` (what runs in the cycle), `docs/workflow/regression-suite.md`
§14–§16 (recorder, replay), `.cursor/rules/no-implicit-fallbacks.mdc`.

## 1. Starting point

- `_main_cycle` (`main.py:440`–`1476`, about 1 040 lines) is one optimization cycle: inputs,
  MILP planning, setpoint writes, persistence. It is called only by `main()`
  (`main.py:75`), which opens `planning_anchor`, `cycle_stats_session`, the `CycleTimer`
  and `live_cycle_scope()` around it. `main()` is called by the daemon loop
  (`main.py:1635`) and by the tests.
- Cognitive complexity **193** (`python:S3776`; local check
  `python -m scripts.check_cognitive_complexity main.py`). It is the only function over the
  gate value 25 and the documented exception in the quality-gate skill.
- Measured split (scratch copy, not in the repo): each phase of §2 cut out as its own
  function gives the complexities in the table of §2. They add up to **192**, so the
  complexity is almost entirely the sum of independent blocks; the step estimates of §6
  rest on these numbers. Only four blocks are over 15 on their own (SoC plausibility 18,
  thermal log 17, control derivation 18, setpoint dispatch 29); §4.3 splits them further,
  measured the same way.
- `main.py` is excluded from Sonar coverage (`sonar.coverage.exclusions`), but analysed for
  smells. `runtime_store/**` and `data/**` are excluded from Sonar analysis entirely, so
  moving the cycle there would hide the metric instead of fixing it (not an option).

## 2. Phases of the cycle today

In execution order. "Timer" is the `CycleTimer` phase name (`timing.phase(...)`); phases
with the same name add up. "Abort" is how the phase can end the cycle today.

| # | Lines | Phase | Timer | Reads | Writes / side effects | Abort | CC |
|---|---|---|---|---|---|---|---|
| P0 | 443–480 | Setup: reload config, trigger flags, closed interval, banner | — | config pack, sampler state | `config.reload_config()`; regular run: `_finalize_previous_interval()` → sampler finalize, global `_last_closed_interval`, capacity peak store, import cap report store (`_record_month_peak`); banner + shadow/silent warning logs | config exceptions propagate | 10 |
| P1 | 482–486 | Profile month check | — | profile files | may rebuild the month profile | `return False` on `ConsumptionProfileUnavailableError` (error log) | 1 |
| P2 | 488–500 | SoC read | `ehal_read` | `read_ess_soc`, `read_ess_soc_by_id` | — | `return False` when SoC is `None` (network backend: warning with retry seconds; Loxone: error) | 4 |
| P3 | 502–512 | Planning window | — | `is_sunrise_planning_horizon()` (result unused), `compute_live_planning_window` | window log | — | 0 |
| P4 | 514–553 | Prices + planning matrix | `prices_matrix` | day-ahead prices, PV forecast, profiles | `set_horizon_slots`; PV API status warnings | `return False` on no prices; `return False` on `PvForecastUnavailableError` / `ConsumptionProfileUnavailableError` | 6 |
| P5 | 555–596 | Live snapshot into matrix row 0 | `ehal_read` | `read_live_power_kw`, flex live kW | replaces `optimization_matrix` (accepted snapshot) or logs the reject reason | — | 10 |
| P6 | 598–600 | Snow check | — | `pv_snow.run_daemon_check` | snow log dict | — | 0 |
| P7 | 602–655 | SoC plausibility | — | history JSONL, closed interval | corrects `current_soc`; correction / chain-discard logs; `OSError` on history → warning, check skipped | — | 18 |
| P8 | 657–745 | Consumers, targets, thermal | — | `planning_now()`, targets, absent mode, thermal observability | **`ev_assignment_live.tick()`** (assignment state); thermal logs per consumer | — | 9 + 17 |
| P9 | 746–760 | Recorder begin | — | config hash, start state files | `cycle_recorder.begin_cycle` → token, **opens forecast and push-read capture** (`ContextVar`); failure → warning, token `None` | — | 2 |
| P10 | 761–888 | Prepare | `prepare` | adapter telemetry, ESS live limits, reserves, standby packs | `prepare_optimization_matrix` (replaces matrix, targets), `delivery_plausibility` filled in place, `_plan_device_min_soc`, standby load relief (replaces matrix); recorder `record_ess_limits` / `record_active_reserves` / `record_export_limits` / `record_import_caps`; nominal power + standby logs | exceptions propagate (no local catch except telemetry read and limit enrich → warnings) | 18 |
| P11 | 889–911 | Solve | `milp_live` | — | `begin_solve_log`, `milp_optimizer`, `take_solve_log`, `cycle_duration_stats.mark_ready()` | exceptions propagate | 1 |
| P12 | 912–915 | Hold (early start only) | `hold` | clock | `_hold_until_tick(tick)` (module global, patched by tests); then `_finalize_previous_interval()` → `closed_interval` | — | 1 |
| P13 | 916 | PV delta | — | `pv_tuner` (peek for out-of-band, update otherwise) | PV counter state (regular) | — | 0 |
| P14a | 919–997 | Control derivation | `writes` | plan | `attach_targets_to_observability` (mutates `thermal_observability`), `battery_plan_kw` (from the **unconverted** mode), `advance_virtual_reserves_from_plan` (reserve state), `hold_mode_with_device_floor` (rebinds `mode`, `target_power`, `target_soc`), Automatik discharge caps; logs | — | 18 |
| P14b | 998–1019 | Powerstation setpoints | `writes` | reserves, standby plans | clamps `standby_charges` in place; **`write_cycle_powerstation_setpoints`** (before the silent check, as today) | — | 6 |
| P14c | 1021–1027 | "Berechnete Werte" log | `writes` | — | info log | — | 0 |
| P14d | 1029–1128 | Setpoint dispatch | `writes` | backend kind | silent/shadow → logs only; network backend → ESS, EVCS, unassigned wallboxes, inverter AC limits, HA flex enables, `finish_from_ha_records`, `clear_write_error`; Loxone → Huawei Modbus, min-SoC publish, flex states, inverter AC limits, unassigned wallboxes | exceptions propagate | 29 |
| P14e | 1130–1134 | Reserve fill basis | `writes` | — | `update_reserve_fill_basis` | — | 0 |
| P14f | 1136–1161 | Live flex measurement | `writes` | live power (re-read when P5 had none), measured flex | logs | — | 4 |
| P14g | 1163–1188 | Sent snapshot | `writes` | — | `loxone_sent`, `sent_flex_kw` | — | 4 |
| P14h | 1190–1198 | Delivery registration | `writes` | — | `register_consumer_delivery` (`book_planned = not out_of_band`); `mark_writes_done()` | — | 0 |
| P15 | 1200–1244 | Savings forecast | `savings` | — | savings solve; failure → warning | — | 6 |
| P16 | 1246–1475 | Persist | `persist` | — | cons_data (regular only), consumption snapshot, run payload, `note_decision_sample`, `save_run_state`, usage ping success note, display snapshot (3 branches), history append, savings ledger — **all inside one `try` / `except Exception` → "Durchlauf konnte nicht vollständig gespeichert werden"** (also catches the `KeyError` for a missing `k_act`); then import cap report and `finish_cycle` (own soft-fail) | — | 28 |
|  | 1476 | `return True` |  |  |  |  |  |

Abort paths: the cycle returns `False` only in P1, P2, P4 (two places), all **before**
`begin_cycle`. Every other failure either is caught locally (warning, cycle continues) or
propagates out of `main()` (after `timing.finish()` in its `finally`) to the daemon loop,
which logs it with traceback and retries after 60 s (`main.py:1723`).

### Variables that change between phases

The split must hand the **current** version of each to later phases:

| Variable | Rebound / mutated in | Later readers |
|---|---|---|
| `optimization_matrix` | P5 (live snapshot), P10 (`prepare_optimization_matrix`), P10 (standby relief) | solve, control, writes, savings (prepared matrix incl. relief), payload, display snapshot |
| `targets` | P8 (filter by live ids), P10 (prepare) | recorder begin (P8 version), consumer remaining, savings (P10 version) |
| `current_soc` | P7 (sanitized); `reported_soc` keeps the raw value | everything after P7; payload has both |
| `mode`, `target_power`, `target_soc` | P14a (`hold_mode_with_device_floor`) | caps (`mode == 0`), all writes, sent snapshot, payload, `finish_cycle` — the converted values; `battery_plan_kw` uses the unconverted ones |
| `closed_interval` | P0 (regular), P12 (early), `None` out-of-band | savings baseline SoC, payload, savings ledger |
| `live_power` | P14f re-reads when P5 got `None` | `total_kw`, consumption snapshot |
| `thermal_observability` | P14a mutates items in place | payload |
| `delivery_plausibility` | filled in place by `get_consumer_remaining_kwh` (P10) | payload |
| `standby_sources`, `standby_charges` | P14b (clamp in place, rebinding by `cycle_standby_source_selects`) | powerstation write, sent snapshot |
| `active_reserves` | P14a (`advance_virtual_reserves_from_plan`) | P14e |

## 3. Invariants

The split is a pure refactor. Each of these stays as it is, and §5 says how it is checked:

1. **Evaluation order.** Every call with a side effect or a log stays in today's order,
   including the reads before the recorder begins (`ev_assignment_live.tick()`, absent
   status, thermal observability) and the order of the backend writes in P14d.
2. **Log lines.** Same logger (`main`), level, format string, arguments and order. The
   cycle's own log text is part of the dump workflow and of tests using `caplog`.
3. **Setpoint writes.** Same functions, arguments and order, including the powerstation
   write before the silent check (P14b) and the fresh `apply_effective_ess_limits(
   config.get_battery_params(), …)` for the Loxone write and the sent snapshot (not the
   plan's `battery_params`).
4. **Recorder captures.** `begin_cycle` stays between the thermal log and `prepare`
   (§14 of the regression spec: the replay entry point). The forecast and push-read
   captures are `ContextVar`s set inside `begin_cycle`; they survive ordinary function
   calls, so every phase must run as a plain call in the same thread and context — no
   `copy_context().run`, executor or thread for any phase. Moving a read across
   `begin_cycle` changes the recorded `push_reads` / `outdoor_forecast` and with it the L3
   replay of new recordings. `record_*` calls stay inside P10 in today's order;
   `finish_cycle` gets the converted mode and the same flags.
5. **Errors and aborts.** The four `return False` points keep their messages and levels.
   No `try` is added, removed, widened or narrowed — in particular the P16 `try` keeps
   exactly today's body (a failure in `note_decision_sample` still skips the run state
   save, the display snapshot, history and ledger, but not the cap report and
   `finish_cycle`). No new fallback (`no-implicit-fallbacks.mdc`).
6. **Timing.** Each `timing.phase(...)` bracket keeps exactly today's statements; code
   outside a bracket stays outside. `cycle_duration_stats.mark_ready()` right after
   `take_solve_log()` and before the hold; `mark_writes_done()` right after the delivery
   registration. The lead estimate (`decide_lead`) reads these records.
7. **Globals and seams.** `_last_closed_interval` stays a `main.py` global written only by
   `_finalize_previous_interval()`. The module-level names tests patch or call on `main`
   (§4.4) keep working.
8. **Lazy imports.** Today most cycle dependencies are imported inside the function at
   call time (`from optimizer.powerstation_live import …`). Tests and the EarlyStart runner
   replace module attributes (`psl.write_cycle_powerstation_setpoints = recorder(...)`)
   after `main` is imported. A helper must keep the import inside the function or access
   `module.attr` at call time; hoisting such an import to module level would silently
   bypass the patch.

Allowed to change: the stack frames in the traceback of an unexpected exception (deeper by
one or two helpers), and the `file:line` keys of the EarlyStart clock-read diagnostics.

## 4. Target structure

### 4.1 Where the code goes

Decided 2026-12-10: Stage A first, then Stage B into `live_cycle/`.

**Stage A (first):** helpers in `main.py`, `_main_cycle` stays the
orchestrator. No test, packaging or import change; every monkeypatch point keeps working
because helpers look up `main` globals at call time. `main.py` grows by roughly 150 lines
(dataclasses, signatures, docstrings) to about 1 880. `main.py` is not in the file LOC
table of the quality gate (it is neither a core package nor UI), but it is already large.

**Stage B (after Stage A):** move the phase helpers into the new top-level
package `live_cycle/` (`context.py`, `inputs.py`, `prepare.py`, `control.py`,
`writes.py`, `persist.py`, each ≤ 300 LOC). `_main_cycle`, `main()`,
`_finalize_previous_interval`, `_hold_until_tick` and the global stay in `main.py`, which
keeps the facade. Costs: the package must be added to `pyproject.toml`
(`packages.find.include`) and `docker/Dockerfile` (explicit `COPY`), the container tests
(`tests/test_build_container.py`, `tests/test_stripped_release_image.py`) checked, and
the few seams bound on `main` re-pointed (§4.4). The code enters Sonar's coverage scope
(`main.py` is excluded), so the new-code coverage condition will show the cycle's real
coverage. Not `runtime_store/` or `data/` (Sonar-excluded), not `optimizer/` (planning
library used by backtesting and SE; the cycle writes setpoints).

### 4.2 State between phases

Decided: a small frozen run context plus one result dataclass per phase, returned by
the phase and passed on explicitly by the orchestrator. The data flow stays visible in
`_main_cycle`, signatures stay under Sonar's parameter limit (`S107`, 13), and each phase
can be unit-tested with a constructed input. A single mutable "cycle context" object
would be shorter but hides which phase reads which value — the variables of §2 that change
between phases are exactly where a refactor slips.

| Dataclass | Fields | Built by |
|---|---|---|
| `CycleRun` (frozen) | `run_trigger`, `timing`, `tick`, `out_of_band`, `early_start` | P0 |
| `CycleInputs` | `reported_soc`, `soc_by_id`, `planning_window`, `optimization_matrix` (after P5), `pv_forecast_sources`, `pv_forecast_primary`, `pv_forecast_kw_for_log`, `sunrise_soc_min_index`, `live_power`, `flex_kw_for_matrix`, `pv_snow_log` | P1–P6 |
| `ConsumerSetup` | `current_hour`, `targets`, `live_consumers`, `absent_status`, `thermal_observability` | P8 |
| `PreparedPlan` | `optimization_matrix` (prepared, relieved), `targets`, `charging_contexts`, `filter_contexts`, `consumer_remaining`, `delivery_plausibility`, `telemetry`, `battery_params`, `active_reserves`, `min_soc_cycle`, `standby_packs`, `standby_plans`, `export_ctx`, `import_ctx` | P10 |
| `SolveResult` | `mode`, `target_power`, `target_soc`, `consumer_powers`, `consumer_pv_follow`, `milp_plan`, `urgent_obs`, `solve_log` | P11 |
| `ControlDecision` | converted `mode` / `target_power` / `target_soc`, `plant_curtail_kw`, `heat_storage_targets`, `heat_forced_charge`, `export_cap`, `primary_battery`, `battery_plan_kw`, `automatik_discharge_cap` | P14a |
| `PowerstationSetpoints` | `phys_charge`, `standby_sources`, `writes` | P14b |
| `SetpointWrites` | `ehal_writes`, `loxone_writes` | P14d |
| `LiveMeasurement` | `live_power`, `total_kw`, `flex_kw`, `flex_chart_kw`, `measured_ids` | P14f |
| `SavingsForecast` | `horizon_schedule`, `savings_info`, `savings_snapshot` | P15 |

`closed_interval` and `current_soc` stay plain locals of the orchestrator (one value each,
set at a known point). Dataclasses are plain containers: no defaults that could stand in
for a missing value, no methods with logic.

Abort signalling (decided): phases that can abort return `None` (`_read_cycle_inputs(...)
-> CycleInputs | None`), the orchestrator turns it into `return False`. Not a private
exception caught in `_main_cycle`: that would be a second control path next to the
propagating exceptions of §3.5.

### 4.3 Functions and expected complexity

Measured complexity of each block cut out of today's code (scratch copy); the orchestrator
lines in brackets are what stays in `_main_cycle`.

| Phase | Helper(s) | CC |
|---|---|---|
| P0 | `_begin_cycle_run` → `_closed_interval_for_run` (3), `_log_cycle_banner` (7) | ≤ 7 |
| P1–P5 | `_read_cycle_inputs` (sequence + 4 abort returns, ≈ 5) → `_read_soc` (4), `_log_planning_window` (0), `_build_planning_matrix` (≈ 4) + `_log_pv_forecast_status` (≈ 3), `_apply_live_snapshot` (10) | ≤ 10 |
| P6–P7 | `_plausible_soc` → `_load_soc_history` (2), `_consecutive_reported` (≈ 5), `_log_soc_check` (≈ 8) | ≤ 8 |
| P8 | `_resolve_consumers` (9), `_log_thermal_observability` (2) → `_log_thermal_item` (9) | ≤ 9 |
| P9 | `_begin_recording` | 2 |
| P10 | `_prepare_plan_inputs` (sequence) → `_prepare_consumer_contexts` (≈ 2), `_log_live_nominal_power` (≈ 6), `_read_export_telemetry` (≈ 3), `_effective_battery_params` (≈ 4), `_apply_reserves_and_standby` (≈ 3), `_resolve_grid_caps` (0) | ≤ 6 |
| P11 | `_solve` (incl. solve log and `mark_ready`) | 1 |
| P12 | `_hold_and_close_interval` (calls `_hold_until_tick`, `_finalize_previous_interval`) | 0 [+1 `if early_start`] |
| P14a | `_derive_control` → `_heat_storage_plan` (8), `_battery_plan_kw` (2), `_apply_device_floor` (1), `_automatik_discharge_cap` (7) | ≤ 8 |
| P14b | `_write_powerstation_setpoints` | 6 |
| P14d | `_dispatch_setpoints` (≈ 3) → `_log_silent_setpoints` (2), `_write_network_setpoints` (9), `_write_loxone_setpoints` (4) | ≤ 9 |
| P14f–h | `_measure_live_flex` (4), `_sent_snapshot` (4), delivery call in the orchestrator (0) | ≤ 4 |
| P15 | `_forecast_savings` | 6 |
| P16 | `_persist_cycle` (≈ 3) → `_record_cons_data` (5), `_consumption_snapshot` (3), `_save_cycle_outputs` (the P16 `try`, ≈ 2) → `_run_payload` (5, split in two dict builders to stay ≤ 60 LOC), `_save_run_state` (5), `_save_display_snapshot` (5), `_finish_recording` (4) | ≤ 5 |

Every helper ≤ 15 (new code on the PR: SonarCloud flags anything above). `_main_cycle`
ends at about 3–5 and about 50 LOC:

```text
_main_cycle(run_trigger, timing, tick):
    run = _begin_cycle_run(run_trigger, timing, tick)        # P0, closed_interval for regular runs
    inputs = _read_cycle_inputs(run)                         # P1–P6, None = abort
    if inputs is None: return False
    current_soc = _plausible_soc(inputs, plausibility_interval, closed_interval)   # P7
    consumers = _resolve_consumers(inputs)                   # P8 incl. thermal log
    token = _begin_recording(inputs, current_soc, consumers) # P9
    with timing.phase("prepare"): prepared = _prepare_plan_inputs(...)              # P10
    solved = _solve(timing, prepared, consumers, inputs, current_soc)               # P11
    if run.early_start: closed_interval = _hold_and_close_interval(run)             # P12
    pv_delta = _read_pv_delta(run.out_of_band)                                       # P13
    with timing.phase("writes"):                                                     # P14
        control = _derive_control(...); ps = _write_powerstation_setpoints(...)
        <"Berechnete Werte" log>; writes = _dispatch_setpoints(...)
        update_reserve_fill_basis(...); measured = _measure_live_flex(...)
        sent = _sent_snapshot(...); delivery = optimizer.register_consumer_delivery(...)
    cycle_duration_stats.mark_writes_done()
    savings = _forecast_savings(...)                         # P15, own timer phase
    with timing.phase("persist"): _persist_cycle(...)        # P16
    return True
```

### 4.4 Seams tests use on `main`

Collected from `tests/` (all `setattr(main_module, …)`, `main_module.<attr>` uses and the
EarlyStart runner):

| Kind | Names | Stage A | Stage B |
|---|---|---|---|
| Module attributes reached through `main` (`main_module.ehal_live.read_ess_soc`, `main_module.optimizer.milp_optimizer`, `main_module.config.*`, `profile_manager`, `consumer_targets`, `pv_tuner`, `cons_data_store`, `run_state`, `optimization_history`, `live_optimization_debug`, `cycle_recorder`, `cycle_duration_stats`, `power_interval_sampler`, `savings_ledger_daemon`) | ~50 patch sites | unchanged | unchanged, as long as the new modules call `module.attr` at call time (invariant 8); `config` is the same module object (`import config` after `load_config_or_exit()` ran in `main`) |
| Names bound on `main` and patched there | `fetch_live_day_ahead_prices`, `collect_thermal_observability` (`tests/main_run_harness.py`), `_hold_until_tick` (`test_main_early_start.py`, `early_start_runner.py`), `wait_until_next_run` (daemon loop, not the cycle) | unchanged | price fetch: the new module calls `tared_live_market.fetch_live_day_ahead_prices` (the harness already patches that module too); thermal: patch `optimizer.thermal_targets.collect_thermal_observability` in the harness (one line); hold stays in `main.py` |
| `main` helpers tests call | `_finalize_previous_interval`, `_record_month_peak`, `_save_import_cap_report`, `_plan_device_min_soc`, `_prefetch_for_next_cycle`, `_wait_after_aborted_cycle`, `_hold_until_tick`, signal-thread helpers, `serialize_planning_window` (runner), `TRIGGER_QUARTER_HOUR` | unchanged | moved helpers re-exported from `main` (facade), or kept there |
| Global | `_last_closed_interval` | unchanged | stays in `main.py` |

## 5. Proof of no behaviour change

The existing tests already drive the whole cycle: 13 test modules call `main.main()`
(`test_main_loxone_writes`, `test_flex_enable_publish_ha`, `test_main_aborted_cycle`,
`test_main_charging_trigger`, `test_main_early_start`, `test_chart1_control_plan`,
`test_import_cap_battery_control`, `test_live_import_cap`, `test_reserve_review_fixes`,
`test_savings_ledger_plan_battery`, plus the harnesses), and
`test_early_start_equivalence` runs real cycles (real MILP, backtesting fixture, frozen
clock) in subprocesses through `tests/early_start_runner.py`, which already captures
writes, MILP call arguments, planning window, run state, history and cycle events.

The golden-master regression (`scripts.run_regression`) does **not** run `_main_cycle`; it
replays recorder entries (`recorder_replay`). It protects the split only indirectly, via
the recorder format the cycle produces. The direct proof is therefore a capture of the
cycle itself:

**Step 0 — cycle capture.** Extend the EarlyStart runner so one capture holds, per run:
all log records (logger, level, rendered message, in order; minus the `CycleTimer`
summary and other duration-dependent lines), the setpoint write calls (already there),
the recorder line written by `finish_cycle` (recorder on in the runner's runtime; minus
the timestamp/duration fields), run state and history payloads, cycle event names and
the set of timer phase names (no durations), `_last_closed_interval`. Scenarios: regular
quarter hour, early start for a tick, out-of-band (`Earnie_Request_Optimize`). A small
tool compares two captures with the existing `strip_volatile` / `diff`.

Per step (decided): make the capture on the clean tree **before** editing (baseline, kept outside
the repo, e.g. the scratchpad or `runtime/`), edit, capture again, compare — identical.
A per-step local baseline needs no committed golden that every later intended change of
the cycle would have to re-record, and no worktree (the baseline is taken on the same
checkout before the edit).

Per step also:

- `python -m scripts.check_cognitive_complexity main.py` → `_main_cycle` at the value of
  §6, no new helper over 15.
- Targeted tests: the 13 modules above plus `test_early_start_equivalence` and
  `test_signal_thread` (one queued `run_pytest` call with the file list).
- Before the one push at the end: full suite and `scripts.run_regression` (also the
  pre-push hook) — recorder entries must stay replayable. Steps 3 and 7 (recorder order)
  run `scripts.run_regression` already before their commit.

## 6. Step plan

Commits, review, push (decided 2026-12-10): one commit per step on `main`; one bundled
code review over all step commits (`git log @{u}..HEAD`, Sonnet review session that gets
the code, not this design's conclusions) and one push at the end, after Stage B and the
closing step. Review findings are fixed with a test or dropped before the push (repo
rules); the push report names the reviewed commits.

Stage A. Each step touches `main.py` only (Step 0: test files only), so the "≤ 3 files per
step" rule holds. Expected `_main_cycle` complexity from the measured block values of §2.

| Step | Content | Files | `_main_cycle` after |
|---|---|---|---|
| 0 | Cycle capture (§5): runner capture of logs, recorder line, timer phase names, out-of-band scenario; compare tool; determinism test (same scenario twice → equal capture) | `tests/early_start_runner.py`, `tests/main_cycle_capture.py` (new), `tests/test_main_cycle_capture.py` (new) | 193 |
| 1 | `CycleRun`, `CycleInputs`; P0 (`_begin_cycle_run`, `_log_cycle_banner`), P1–P6 (`_read_cycle_inputs` with its helpers, abort via `None`) | `main.py` | ≈ 163 |
| 2 | `ConsumerSetup`; P7 (`_plausible_soc` + helpers), P8 (`_resolve_consumers`, thermal log helpers) | `main.py` | ≈ 119 |
| 3 | `PreparedPlan`; P9 (`_begin_recording`), P10 (`_prepare_plan_inputs` + helpers). Recorder order step: run `scripts.run_regression` in this step | `main.py` | ≈ 99 |
| 4 | `SolveResult`, `ControlDecision`; P11 (`_solve`), P12 (`_hold_and_close_interval`), P14a (`_derive_control` + helpers) | `main.py` | ≈ 80 |
| 5 | `PowerstationSetpoints`, `SetpointWrites`; P14b, P14d (`_dispatch_setpoints`, `_write_network_setpoints`, `_write_loxone_setpoints`, `_log_silent_setpoints`) | `main.py` | ≈ 45 |
| 6 | `LiveMeasurement`; P14f–P14h (`_measure_live_flex`, `_sent_snapshot`) | `main.py` | ≈ 37 |
| 7 | `SavingsForecast`; P15 (`_forecast_savings`), P16 (`_persist_cycle` + helpers). Recorder finish step: run `scripts.run_regression` | `main.py` | ≈ 3–5 |
Steps 1–7 are independent extractions; if the work has to stop early, steps 5 and 4
(dispatch 29, control 18) give the most per step and can go first. The gate value 25 is
reached only after step 7.

Stage B (decided), each ≤ 3 files. Moves only: the helpers keep their bodies from Stage A;
what changes is the module, the import of `config` and the patch targets of §4.4.

| Step | Content | Files |
|---|---|---|
| B1 | Package skeleton + packaging | `live_cycle/__init__.py`, `pyproject.toml`, `docker/Dockerfile` |
| B2 | Dataclasses of §4.2 | `live_cycle/context.py`, `main.py` |
| B3 | Input phases P0–P9 (`fetch_live_day_ahead_prices` via `tared_live_market`, thermal patch target re-pointed) | `live_cycle/inputs.py`, `main.py`, `tests/main_run_harness.py` |
| B4 | Prepare, solve, control (P10–P14a) | `live_cycle/prepare.py`, `live_cycle/control.py`, `main.py` |
| B5 | Writes and measurement (P14b–P14h) | `live_cycle/writes.py`, `main.py` |
| B6 | Savings and persist (P15–P16) | `live_cycle/persist.py`, `main.py` |

Same proof per step as in §5; B1 additionally the container build tests
(`tests/test_build_container.py`, `tests/test_stripped_release_image.py`).

Closing step:

| Step | Content | Files |
|---|---|---|
| C | Close the exception: quality-gate skill (remove the `_main_cycle` exception), backlog sub-item done; this design moves to `docs/dev/done/` in a later docs commit | `.cursor/skills/quality-gate/SKILL.md`, `backlog/Backlog.md`, `backlog/Backlog-Erledigt.md` |

Then the bundled review, full suite, `scripts.run_regression` and the push.

## 7. Risks

1. **Monkeypatch bypass.** A hoisted import (invariant 8) or a Stage B helper that binds a
   name the tests patch on `main` makes a test pass against the real function or silently
   miss a capture. The cycle capture of Step 0 shows it as a diff (missing writes; a real
   network call is refused with `OSError` by the runner's network block).
2. **Wrong version of a rebound variable** (§2 table), e.g. savings on the unprepared
   matrix, payload with the unconverted mode, Loxone write with the plan's battery params.
   Most of these change numbers in run state or writes → visible in the capture; the
   per-phase dataclasses make the version explicit.
3. **Exception scope drift.** Moving a statement into or out of the P16 `try`, or into a
   helper that catches, changes what a failure skips. Not visible in a green capture
   (no failure happens there). Mitigation: review the `try` bodies line by line in steps
   3 and 7; existing tests cover the run-state save failure and the display snapshot
   branches (`test_chart1_control_plan`, `test_main_loxone_writes`).
4. **Recorder capture window.** A phase run in another context or a read moved across
   `begin_cycle` changes `push_reads` / `outdoor_forecast` of new recordings; old
   recordings still replay, so `run_regression` stays green while L3 replays of new
   cycles would differ. The capture's recorder line shows it.
5. **Timer brackets.** A statement moved across a `timing.phase` boundary changes no
   output except phase seconds and the lead estimate over time; the capture only has
   phase names. Mitigation: review; keep `with timing.phase(...)` in the orchestrator
   where possible so the brackets stay visible in one place.
6. **Parallel sessions.** Every step rewrites large parts of `main.py`; another session
   editing `main.py` at the same time means conflicts. Do the steps one after another,
   with no other `main.py` work in flight.
7. **Capture determinism.** The runner's runs are deterministic for plans and writes
   today (EarlyStart equivalence); log lines with timing or wall-clock values must be
   filtered. Step 0's determinism test settles this before any code moves.

## 8. Decisions and open points

Decided by the maintainer on 2026-12-10:

| Question | Decision |
|---|---|
| Stage B | Yes: Stage A first, then the move into `live_cycle/` (§4.1, §6) |
| State between phases | Frozen run context plus one result dataclass per phase (§4.2) |
| Abort signalling | `None` returns, `return False` in the orchestrator (§4.2) |
| Proof per step | Cycle capture with a local baseline taken before each step's edit, no committed golden (§5) |
| Commits, review, push | One commit per step, one bundled review over all step commits, one push at the end (§6) |

Still open (no proposal was made; none blocks Stage A):

1. **Keep the cycle capture after the split?** Keep the Step 0 tool and its determinism
   test as a guard for later cycle refactors, or remove it in the closing step. Can be
   decided at step C.
2. **Oddities kept verbatim.** The split changes none of them; each needs a decision of
   its own, outside this refactor:
   - `config.is_sunrise_planning_horizon()` at `main.py:502` — result unused (only a
     side effect or validation?).
   - `getattr(config, "get_battery_params_list", None)` with a `callable` check at
     `main.py:813` — a soft path in the sense of `no-implicit-fallbacks.mdc`, although
     `config` always has the function.
   - `apply_effective_ess_limits(config.get_battery_params(), telemetry=…)` evaluated
     twice for the Loxone path (`main.py:1101`, `1172`) — same result, could be one value.

## 9. Implementation (2026-12-10)

All steps of §6 done, one commit each, plus one extra commit in B1; nothing in §3 changed.
Proof per step as in §5: the cycle capture was identical against a local baseline, the
full suite green before each commit, `scripts.run_regression` 18/18 after steps 3, 7 and B6
and in the pre-push hook. One bundled review (Sonnet) over all step commits found no
behaviour change.

| Step | Commit |
|---|---|
| 0 cycle capture | `d7317576` |
| 1–7 Stage A | `5ed17bae`, `73f13146`, `4ff7a6ec`, `a971e61d`, `c3568ead`, `85706e8b`, `dccfa0ad` |
| B1 package, packaging | `adf32d94`; guards `9c87dc4d` |
| B2–B6 Stage B | `11d45571`, `8a3663d5`, `65852d45`, `1bd58199`, `4fa87805` |
| C backlog, skill | `eecb3268` |

`_main_cycle` cognitive complexity per step: 193 → 163 → 119 → 99 → 80 → 45 → 37 → 2 (§6
estimated 3–5). Largest cycle helper 11 (`save_import_cap_report`, moved unchanged), largest
new helper 10 (`_apply_live_snapshot`).

Differences from the design:

- **`CycleOutputs`** (not in §4.2): the orchestrator values persistence needs (`current_soc`,
  `closed_interval`, `pv_delta`, `recorder_token`) plus the sent snapshot and the delivery
  registration of P14g–h. Without it the P16 helpers would take more than 13 parameters
  (`S107`).
- **`CycleInputs.reported_soc`** holds the SoC as `read_ess_soc` returned it, not converted:
  the MILP got the raw value before the split, the plausibility check converts it.
- **Kept in `main.py`** besides §4.1: `_closed_interval_for_run` and `_hold_and_close_interval`
  (both use `_finalize_previous_interval` / `_last_closed_interval`), `_read_pv_delta` (P13).
- **Extra commit in B1** (`9c87dc4d`): the Loxone-I/O guard, the stripped-image import check
  and the opendata host guard scan `live_cycle/` (they list product folders explicitly); B1
  would otherwise have touched six files.
- **Names:** helpers `main` calls are public in `live_cycle` (`read_cycle_inputs`,
  `prepare_plan_inputs`, `solve_cycle`, `derive_control`, `dispatch_setpoints`,
  `persist_cycle`, …); the rest stay private to their module. `main` re-exports
  `_plan_device_min_soc` and `_save_import_cap_report` and keeps the modules tests patch
  through it (facade block with a comment). `ABORTED_CYCLE_RETRY_SEC` moved to
  `live_cycle.inputs`, `main` imports it.
- **Module size:** `inputs.py` 418 and `persist.py` 477 code lines, over the 300 of §4.1
  (hard limit 600); kept as they are (maintainer decision 2026-12-10).

Still open from §8: the cycle capture stays for now; the three oddities each need a decision
of their own.
