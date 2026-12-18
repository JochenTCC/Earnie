# MILP time limits on different hardware — measurement and proposal

Status: proposal, 2026-12-18, nothing implemented. Code today: `optimizer/cbc_solver.py`
(`solve_with_strict_fallback`), start lead: `optimizer/start_scheduler.py`.

## Today

Every device uses the same limits: 5 s to prove the optimum, then the plan is taken if its gap to
the best bound is at most 10 %; otherwise a new solve from scratch with a 10 % gap and at most 15 s.
The same 5 s buy less work on a slower device, so plans depend on the hardware.

## Measurement

24 MILPs recorded from the regression cases, solved on both devices with the same files, HiGHS
1.15.1, one thread, no limit. PC = Intel Core Ultra 9 275HX, Pi = Raspberry Pi 5 (no throttling).

| Quantity, Pi / PC | Geometric mean | Range |
|---|---|---|
| Solve time | 2.2 | 0.9 – 4.7 |
| Time per simplex iteration | 2.1 | 1.4 – 3.2 |
| Plain Python loop | 4.4 | – |
| numpy linear solve | 0.6 | – |

- Generic CPU benchmarks do not predict the solver speed (0.6 and 4.4 against 2.2).
- One MILP is not enough either: in 19 of 24 the devices take different search paths (other node and
  iteration counts) although solver and file are equal. Only the mean over a set is stable.
- The optimum value is the same on both (difference at most 0.005 %).
- Most of the time goes into the proof, not into the plan. The plan is within 1 % of the final value
  after 1 s in 18 (Pi) and 23 (PC) of 24, after 10 s in 23 and 24.
- A bound within 1 % is reached after 5 s in 20 (Pi) and 21 (PC) of 24.

| Rule, total time for the 24 MILPs (longest) | PC | Pi |
|---|---|---|
| Until proven optimal | 68 s (19 s) | 166 s (44 s) |
| Today: 5 s, then new solve up to 15 s | 47 s (16 s) | 79 s (20 s), limit reached twice |
| Today's limits scaled by 2.2 | 47 s (16 s) | 127 s (42 s) |
| One run: stop at 1 %, at 5 s × index accept 10 %, hard limit 20 s × index | 29 s (11 s) | 78 s (31 s) |

## Proposal

1. **Solver index per device.** A small set of synthetic MILPs (about 6, 0.5–2 s each on the
   reference device) shipped with Earnie; index = geometric mean of the solve times relative to the
   reference (PC = 1.0, Pi 5 about 2.2). Runs in the idle time after the first start and when the
   platform or the HiGHS version changes (`cycle_duration_stats.platform_info`). Shown under Info.
   It makes devices comparable and scales the limits.
2. **Stop on quality first.** End the solve at a proven gap of 1 %. On both devices this ends most
   solves before any time limit, so the plan no longer depends on the speed there.
3. **One run instead of two.** Keep the solution found so far and continue, instead of starting again
   with a 10 % gap. Accept 10 % from 5 s × index on; hard limit 20 s × index.
4. **Cap by the time budget.** The hard limit never exceeds what is left before the tick: start lead
   (at most 90 s) minus the measured 95 % time of the other phases (`cycle_stats.jsonl`). If the
   index asks for more than the budget, the device is too slow for this house: warn once.
5. **Show it.** Share of cycles that ended on a limit, per day. Above about 5 % the model or the device
   needs attention.

## Open points

- 1 % is relative to the objective, which contains constant parts; check in euro per day before
  fixing the number, and rerun the regression baselines.
- Two devices only. The NAS and one cheap x86 box should be measured before the index is fixed.
- The set has 24 MILPs from regression cases, with a bias to difficult ones; a battery-only house
  needs 0.1 s on the Pi.
- Memory limits and a second heavy process on the same device were not measured.
