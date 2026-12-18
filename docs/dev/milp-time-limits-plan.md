# MILP time limits on different hardware — measurement and proposal

Status: implemented 2026-12-18 for the Live cycle's plan (§ Implementation). Scenario runs, the
savings forecast and the regression keep their solver rules.

## Before 2026-12-18

Every device used the same limits: 5 s to prove the optimum, then the plan is taken if its gap to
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

**Raspberry Pi 4 (2026-12-18).** Same 24 MILPs, no throttling: geometric mean 5.3 against the PC
(2.2 – 11.6), 411 s until proven optimal (longest 107 s). It takes the same search path as the Pi 5
in 24 of 24 and needs 2.45 times as long. Calculated with the implemented rules: 203 s in total
(longest 60 s); one of 24 ends at the hard limit while the 60 s cap of an unmeasured device applies,
none with a cap of 85 s. A synthetic large house (192 slots) took 20 s on the Pi 4 and 8.5 s on the
Pi 5, both ended at a gap of 0.7 %.

## What stopping at 1 % costs

26 recorded MILPs, objective in cent, against the proven optimum (PC):

| Stop rule from the start of the solve | Total time | Mean loss per plan | Largest loss |
|---|---|---|---|
| Solver default (0.01 %) | 68 s | 0.01 ct | 0.13 ct |
| 0.1 % | 57 s | 0.08 ct | 1.30 ct |
| 0.5 % | 37 s | 0.14 ct | 1.36 ct |
| 1 % | 28 s | 0.47 ct | 4.51 ct |
| **Implemented: optimum up to 1 s, then 1 %, from 5 s on 10 %** | 36 s | – | 1.30 ct |

A stop at 1 % from the first moment, as first proposed, also hits models that reach the optimum in
0.1 s: money lost for no gain. So 1 % only counts after 1 s.

## Implementation

1. **Solver index per device** (`optimizer/solver_index.py`, `optimizer/solver_benchmark_set.py`):
   eight synthetic MILPs (0.5–1.6 s each on the reference device), index = geometric mean of the
   solve times against the reference (PC with Windows = 1.0). Two rounds, the faster solve counts.
   The daemon measures it in the idle time after a cycle, once per platform
   (`cycle_duration_stats.platform_info`) and version of the set; stored in
   `runtime/solver_index.json`. Until then 1.0 applies.
2. **One run** (`optimizer/live_solve.py`): HiGHS solves once and is ended by its interrupt callback.
   Up to 1 s × index only the proven optimum ends it, then a gap of 1 %, from 5 s × index on the
   gap of the former second stage (`gapRel`, 10 %); at 20 s × index the best solution found is the
   plan. A device faster than the reference keeps the reference times.
3. **Cap by the time budget** (`live_cycle/solve_limits.py`): the hard limit is at most the longest
   start lead (90 s) minus the 95 % value of the other phases (30 s until 8 cycles are measured),
   and at least 5 s. Not the current lead: it follows the measured cycles, so a solve cut off there
   would shorten the next lead again. Several solves of one cycle share the limit. Warning once
   when the cap is active.
4. **Display:** page Optimierer-Dienst, section Rechenleistung: index, plans that ended at the hard
   limit in the last 24 h, warning above 5 %. `cycle_stats.jsonl` has `milp_sec` and
   `milp_limit_hit`.

The two stages remain for CBC, for an explicit `EARNIE_CBC_STRICT_TIME_LIMIT_SEC`, for scenario runs
(changing them would change results between versions) and for the savings forecast (only shown).

## Open points

- Index of the synthetic set (2026-12-18): Pi 5 2.47, Pi 4 5.75, so 8 – 14 % above the factors from
  the recorded MILPs. The NAS is still to be compared.
- Three devices only. One cheap x86 box (Intel N100 class) is missing.
- The recorded MILPs come from regression cases, with a bias to difficult ones; a battery-only house
  needs 0.1 s on the Pi.
- The index is measured once. A device that is slowed down later (heat, other processes) shows up in
  the share of plans at the limit, not in the index.
