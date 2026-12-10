# Review runtime_store rest (2026-11-28, level high, read-only)

Read-only package review by a side session. All findings are fixed or decided (2026-11-30): `backlog/Backlog-Erledigt.md` → **Findings of the 2026-11-28 rest reviews done**.

Files read in full: runtime_store/usage_ping.py, registry_entitlement.py, history_timeline.py,
cycle_duration_stats.py, history_chart_rows.py, recorder_replay.py.
Context read: main.py (main(), daemon loop 1440-1660), server_endpoints.post_json,
usage_points.refresh_points, addon_options._apply_usage_ping_option, optimizer/schedule.py,
optimizer/slot_duration.py (grid, fixed_offset_local), data/planning_window.align_to_planning_timezone,
optimization_history (completed_at), recorder_replay_env (_activate_env/_restore_env),
cbc_solver env helpers, scripts/run_regression._run_one_case_payload, tests/conftest.py autouse fixtures.

1. HIGH cycle_duration_stats.py:302 (load_records) + main.py:1540, and :290/:312/:317 (_prune_if_due)
   One unparseable line in runtime/cycle_stats.jsonl (truncated write on container kill / power loss,
   next append glues onto it) -> json.loads raises. main.py:1540 calls load_records() unguarded after
   every cycle -> loop `except Exception` -> sleep 60 -> next cycle -> same crash: daemon runs a cycle
   every ~60 s + duration forever, early start never scheduled. Once the oldest record is > 8 days old,
   _prune_if_due also raises (ValueError/KeyError, only OSError caught in append_record) from the
   `finally` of cycle_stats_session -> masks the cycle's own exception / turns a good cycle into an error.
   Fix: load_records skips bad lines with a WARNING (count + line no.) or append_record/prune catch
   ValueError/KeyError and log; decide with maintainer (no-implicit-fallbacks).

2. MEDIUM history_chart_rows.py:90 (_index_entries_by_slot) + :75-79 (_coerce_slot_start)
   Autumn DST night: by_slot keys are ZoneInfo datetimes (completed_at naive local, aligned with fold=0),
   chart grid keys are fixed-offset (quarter_hour_grid). PEP 495: ambiguous ZoneInfo times never equal
   a different-tz datetime, and both passes of 02:xx collide in the dict. Verified by running the real
   functions (Europe/Vienna, 2026-10-25): all 8 slots 02:00-02:45 (+02 and +01) come back None ->
   shown as missing, cost/kWh sums drop that hour. Fix: key by fixed_offset_local(slot, zone) like the
   grid; needs offset-aware completed_at (run_state.py:123 writes naive datetime.now()) or an
   order-based fold for the repeated hour. index_closed_intervals_by_start probably same (not verified).

3. MEDIUM usage_ping.py:302-324 (maybe_send_ping) lost update
   Daemon thread loads state (consent on), POSTs (up to 5 s), then save_state(old dict). User opts out
   in the UI (other process, page_tariffs.py:165) during the POST -> save restores consent "on" and the
   install_id; pings continue daily. _state_lock is per-process only. Same read-modify-write in
   usage_points.refresh_points (out of scope). Fix: after send, re-load and merge only
   last_attempt_at/last_sent_date when consent still "on" and install_id unchanged (ideally under a
   file lock).

4. LOW registry_entitlement.py:38/64 BUNDLED_PUBKEY_REL is CWD-relative. Docker WORKDIR /app ok;
   started from another CWD (desktop / scripts) -> "Ed25519 public key not found" -> invalid_sig in the
   truth banner. Fix: resolve against Path(__file__).resolve().parents[1].

5. NIT recorder_replay.py:136-146 / recorder_replay_env.py:205-213 EARNIE_OFFLINE, EARNIE_CBC_STRICT,
   EARNIE_MILP_SOLVER not restored, config not reinit after _restore_env (CONFIG points to deleted temp
   dir). Current callers (run_regression workers, R0 study, tests w/ conftest reset) set these anyway ->
   no wrong result found. Fix: record/restore them in _activate_env, reinit config in finally.

6. NIT history_chart_rows.py:347 single battery: missing soc_percent -> 0.0 % (multi-battery path
   gives NaN gap). Unverified whether soc_percent can be absent in live logs.
