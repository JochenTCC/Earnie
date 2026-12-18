# MILP time limits on different hardware — measurement and proposal

Status: proposal, 2026-12-18, nothing implemented. Code today: `optimizer/cbc_solver.py`
(`solve_with_strict_fallback`), start lead: `optimizer/start_scheduler.py`.

## Today

Every device uses the same limits: 5 s to prove the optimum, then the plan is taken if its gap to
the best bound is at most 10 %; otherwise a new solve from scratch with a 10 % gap and at most 15 s.
The same 5 s buy less work on a slower device, so plans depend on the hardware.

## Measurement

24 MILPs recorded from the regression cases, solved on every device with the same files, HiGHS
1.15.1, one thread, no limit. PC = Intel Core Ultra 9 275HX, Pi = Raspberry Pi 5 (no throttling),
NAS = AMD Ryzen Embedded V1500B, measured at low priority beside its normal load (load average
about 1.5 on 8 threads), so its values are slightly pessimistic.

| Solve time against the PC with Windows | Geometric mean | Range |
|---|---|---|
| PC, Linux container | 0.7 | 0.5 – 0.9 |
| Pi | 2.2 | 0.9 – 4.7 |
| NAS | 2.9 | 1.9 – 3.8 |

- Generic CPU benchmarks do not predict the solver speed: a plain Python loop gives 4.4 (Pi) and 11
  (NAS) against the PC. They even rank the NAS far behind the Pi, while the solver is only 1.3 times
  slower there.
- The operating system counts: the same PC is about 30 % faster in a Linux container.
- All x86 systems take exactly the same search path (same nodes and iterations in 24 of 24); the Pi
  (ARM) takes another one in 19 of 24. A single MILP is therefore no yardstick between ARM and x86;
  only the mean over a set is.
- The optimum value is the same everywhere (difference at most 0.005 %).
- Most of the time goes into the proof, not into the plan. The plan is within 1 % of the final value
  after 1 s in 23 (PC), 18 (Pi) and 16 (NAS) of 24, after 10 s in 24, 23 and 23.
- A bound within 1 % is reached after 5 s in 22 (PC), 20 (Pi) and 20 (NAS) of 24.

| Rule, total time for the 24 MILPs (longest) | PC | Pi | NAS |
|---|---|---|---|
| Until proven optimal | 68 s (19 s) | 166 s (44 s) | 209 s (58 s) |
| Today: 5 s, then new solve up to 15 s | 47 s (16 s) | 79 s (20 s), limit reached twice | 79 s (20 s), limit reached once |
| Today's limits scaled by the index | 47 s (16 s) | 126 s (41 s) | 152 s (46 s) |
| One run: stop at 1 %, at 5 s × index accept 10 %, hard limit 20 s × index | 29 s (11 s) | 78 s (30 s) | 86 s (31 s) |

The rules are calculated from the recorded solver progress, not run.

## Proposal

1. **Solver index per device.** A small set of synthetic MILPs (about 6, 0.5–2 s each on the
   reference device) shipped with Earnie; index = geometric mean of the solve times relative to the
   reference (PC with Windows = 1.0, Pi 5 about 2.2, NAS about 2.9). Runs in the idle time after the
   first start and when the platform or the HiGHS version changes
   (`cycle_duration_stats.platform_info`). Shown under Info. It makes devices comparable and scales
   the limits.
2. **Stop on quality first.** End the solve at a proven gap of 1 %. On every device this ends most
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
- Three devices only. One cheap x86 box (Intel N100 class) should be measured before the index is
  fixed.
- The set has 24 MILPs from regression cases, with a bias to difficult ones; a battery-only house
  needs 0.1 s on the Pi.
- Memory limits and a second heavy process on the same device were not measured.
