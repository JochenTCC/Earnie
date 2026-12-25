# Signal thread — thread design of the daemon

Status: implemented 2026-12-10 (`runtime_store/signal_thread.py`, wiring in `main.py`).
Backlog: *Signal thread — sample live inputs without the cycle gap* (Version 2.8.1).

## Problem

`power_interval_sampler.tick()` ran only as `on_poll` of the wait loop in `main.py`. Each
cycle (inputs, MILP, setpoints) takes about 2 minutes, so every quarter hour had a gap of
about 2 minutes without samples. The grid import counter interpolation and the grid
exemption from the counter-vs-mean check were built around that gap, and a load that ran
only inside the gap made a correct PV or flex counter look wrong (review finding 1 of
`7324359c`: 11 kW wallbox for the 2 minutes of the gap → counter 1.47 kW, mean 0 kW).

## Threads

| Thread | Runs | Since |
|---|---|---|
| **main** | setup gates, cycle (`main()`), early-start hold, prefetch, wait loop with reserve release on appliance start, EV assignment poll, usage ping, out-of-band triggers (`Earnie_Request_Optimize`, reserve release wake) | unchanged |
| **signal** (`earnie-signal`) | daemon heartbeat every 60 s; every `SAMPLE_INTERVAL_SEC` (30 s) the repeat of the OpenEMS setpoints (`_refresh_openems_setpoints`, since 2026-12-18), then the sampler tick; after a tick that stored a sample: shadow feed flush (`maybe_flush_after_sampler`), idle-drain learner (`_observe_idle_drain`) | 2026-12-10 |
| HTTP (existing) | EHAL/Loxone push endpoint → `ehal_push_inbox.record_push` | unchanged |
| usage ping (existing) | `spawn_maybe_send_ping` sends in a short-lived thread | unchanged |
| inbox flush timer (existing) | `ehal_push_inbox` writes the inbox file | unchanged |

### Decision: the cycle and the other wait-loop tasks stay in the main thread

Reserve release, EV assignment poll and the out-of-band triggers act on state the cycle
also writes (`powerstation_reserves.json`, the EV ↔ wallbox assignment, setpoints). Run
in parallel with a cycle they would need locks on that state and a rule against
overlapping runs. They matter only between cycles, and a trigger that arrives during a
cycle is picked up by the wait that follows it, as before. So they keep the strict order
of wait loop and cycle; nothing is gained by threads of their own.

The signal thread carries only tasks that must not stop while a cycle runs (the samples, the
repeat of setpoints OpenEMS would drop after 60 s: it only sends again what the cycle wrote)
or that only follow a sample (feed flush, idle-drain learner), plus the heartbeat.

## Lifecycle

- Created and started right before the daemon's main loop, after the startup checks, so
  the first heartbeat still means "main loop reached" for `main_daemon.start()`.
- Daemon thread (`daemon=True`): it ends with the process.
- **Sampling gate:** sampling starts off. The main loop turns it on once the setup gates
  pass (`resume_sampling`) and off while a gate holds the daemon (`pause_sampling`, which
  waits for a sampler run in progress). As before, no samples while Loxone credentials or
  the live scenario are missing, and no read while a gate reloads the config. The
  heartbeat runs regardless.
- Each loop iteration of the main thread calls `ensure_running()`: a thread that ended
  (only possible through a `BaseException`) is logged as error and started again.
- A task error is caught and logged with traceback once; repeats go to debug until the
  task works again. The thread never ends on an `Exception`.
- Scheduling on the monotonic clock; the tick is called with `force=True` (the thread
  keeps the interval, the wall-clock gate in `tick` would drop a tick on jitter). After a
  slow read the next tick comes one interval later, no burst of catch-up samples.

### Heartbeat

`daemon_heartbeat.json` is now written by the signal thread. It says that the daemon
process and its signal thread live. A cycle that hangs no longer lets it go stale; before,
a cycle longer than `STALE_AFTER_SEC` (180 s) did.

### State files

The sampler and the idle-drain learner keep their state in memory
(`runtime_store/deferred_state.py`) and write it every 5 minutes, at each slot close, with the
first counters of a new slot and with every learned change. A power cut loses at most 5 minutes
of samples; Streamlit sees the state up to 5 minutes late.

## Shared state

| State | Writers | Protection |
|---|---|---|
| `power_interval_sampler_state.json` | signal (`tick`), main (`note_decision_sample`, `finalize_closed_interval`) | `power_interval_sampler._state_lock` (RLock) around every load-change-save; read-only loads (`latest_sample`, counter warnings) also take it (Windows: `os.replace` fails while another handle reads the file). |
| live reads in `tick` | — | outside the lock: a slow read (OpenEMS REST) never holds up the cycle. `tick` loads the state again after the reads, so a slot the cycle closed meanwhile stays closed. A sample read before that close but stored after it lies before the open slot and goes with the next close. `_append_sample` inserts in time order: the cycle's decision sample can be stored between a tick's read and its save, and slot start/end values (SoC, import window) and `latest_sample` need the order. `finalize_closed_interval` keeps its end counter read under the lock (inbox memory, no network). |
| push inbox (`ehal_push_inbox`) | HTTP thread | its `_lock` (already there for the HTTP thread); reads copy the rows under the lock, `_last_known` is updated under it. |
| EHAL adapter cache (`ehal_live_adapters`) | first caller | `_factory_lock` around compare-and-replace, so both threads get the same instance (the cycle reads write results back from its adapter). |
| held OpenEMS setpoints (`integrations/openems_setpoint_hold.py`) | main (writes), signal (repeat, release in Silent mode) | the hold's `lock`, kept for a whole write or repeat including HTTP, so a repeat never sends a value the cycle just replaced. Without an answer the repeat stops at the first error, so a cycle waits for one HTTP timeout at most. |
| shadow feed (`shadow/feed.py`) | signal (sampler flush), main (cycle flush), HTTP (records) | its `_lock` (already there). |
| `idle_drain_learner.json` | signal only | none needed; the UI only reads it. |
| `ess_min_soc_state.json` | main (min-SoC writes) | read by the signal thread (`held_device_min_soc_pct` for the idle-drain learner); `ess_min_soc_state._lock` around load and save, so no save replaces the file while the thread has it open (Windows). |
| `daemon_heartbeat.json` | signal only | none needed. |

OpenEMS reads use a plain `requests.get` per call (no shared session); the adapter's
mutable fields are set by writes, which only the main thread makes.

## Recorder separation

The cycle recorder captures push reads through a `ContextVar`
(`runtime_store/push_read_replay.py`); planning anchor, cycle timer and the live cycle scope
are `ContextVar`s as well. The signal thread runs its loop in a new empty
`contextvars.Context` (explicit, because free-threaded builds copy the parent's context
into a new thread), so none of its reads land in a cycle's capture and it never plans on
a cycle's anchor. Pinned by `tests/test_signal_thread.py`.

## Counter checks after the change (finding 1)

- **False mismatch of PV and flex counters:** gone with the gap. A load that runs while a
  cycle runs is now in the mean as in the counter. Restarts still leave gaps: on 2026-12-11
  Prod restarted four times from 18:54:44, the heat pump started at 18:54:47, and the slot
  18:45 had samples only up to 18:54 and two near its end (mean 0.17 kW against a correct
  counter of 0.92 kW). `mean_judges_counter` therefore also needs `max_sample_gap_sec`
  (longest stretch without a sample, slot edges included) of at most
  `COUNTER_MISMATCH_MAX_SAMPLE_GAP_SEC` (90 s, three sample intervals).
- **Boundary interpolation of the grid import counter:** still needed. The counter knots
  come from the 30-s samples and from the counter's own reports; an HA integration that
  reports every few minutes leaves gaps of that length around a slot boundary.
  `MAX_BOUNDARY_GAP_SEC` (5 min) stays.
- **Slot energy of the PV, grid and flex counters (2026-12-11):** the end reading used to be
  the close read, which the cycle takes up to a few minutes after the boundary (19:01:29
  for the slot 18:45 after a cold start), divided by 0.25 h; the minutes after the boundary
  counted twice. `power_sampler_counters` now keeps the last reading (`energy_last`) and
  interpolates every counter on the boundary between it and the next tick or close
  (`energy_boundaries`); that value ends one slot and opens the next. Across more than
  `MAX_BOUNDARY_GAP_SEC` the raw readings stay; coarse counters keep their raw reading so
  the coarse check still sees them.
- **Grid exemption from the counter-vs-mean check:** removed 2026-12-10; the grid is judged
  like PV. Field data from the maintainer's house: `scripts/evaluate_grid_counter_mean.py`
  rebuilt gapless 30-s samples from the Prod push feed (grid power pushed every 5 s, import
  counter every 1 s; 2026-11-12 to 2026-12-10, 2748 quarter hours). Spread between counter
  and sample mean: p50 0.011 kW, p90 0.056 kW, p99 0.120 kW, max 0.286 kW, mean bias
  0.000 kW; no slot trips `counter_mean_mismatch` (needs > 0.5 kW). The Shadow's raw sample
  log of the same weeks, still with the cycle gap, gave max 0.537 kW and no trip either.
  Winter data: hardly any export; a site with much export and battery control around 0 kW
  can rerun the script on its raw log (`--samples-dir`) or its Prod feed (`--feed-dir`). A
  grid mismatch also keeps the import for the capacity charge on the mean: the check cannot
  tell whether the import or the export register is wrong. An import counter without an
  export counter (Loxone allows that) is judged against the mean of the positive samples,
  not the net mean, so export does not look like a mismatch. Such a counter sets the net
  grid only while the samples' export mean (`grid_export_kw`) stays at most
  `IMPORT_ONLY_MAX_EXPORT_KW` (0.05 kW, so sample noise around 0 kW keeps it); before, it
  replaced the net grid also while exporting, and Chart 1 lost the export.

## Tests

`tests/test_signal_thread.py`: samples while the main thread is busy; ticks and decision
samples of two threads lose nothing; a slot closed during a tick's live read stays closed;
reads of the thread stay out of the cycle's capture and anchor; concurrent push reads and
pushes; one cached adapter for both threads; heartbeat while sampling is paused; pause
waits for a running sample; task errors logged once; restart of an ended thread; the wait
poll no longer samples or beats.
