# Hold the virtual reserve through the inverter's minimum SoC (`set_ess_min_soc`)

Status: approved by the maintainer 2026-11-29 with the recommendations of Q1–Q5; implemented
2026-11-29 (not committed, live check open). Backlog: epic **Reserve**, item **Reserve P5**
(`backlog/Backlog.md`). Background design: `virtual-reserve-price-aware.md` (P1–P4).
§ "As built" at the end lists where the implementation differs from the draft.

## Problem

Observed on a Huawei hybrid inverter with battery, controlled through Loxone:

- While Earnie holds the virtual reserve with Entladesperre (Huawei command 1, P = 0), the
  inverter stays awake and draws some tens of watts from the battery.
- At the device's own minimum SoC ("discharging cutoff SOC") the inverter sleeps and draws
  less, from the grid. Holding the reserve there is cheaper than any hold above it.
- Register 47082 (U16, gain 10, RW) accepts writes and keeps the value across an inverter
  reset, so it is stored in flash/EEPROM with unknown endurance: only a few writes per day
  (default cap 6).
- `set_ess_mode` and `set_ess_target_soc` change many times per day. Moving the existing
  per-cycle writes to this register is not an option; the new field needs its own write path
  that writes only on a real change.

Decision (maintainer, 2026-11-29): a new optional EHAL ESS field. Once it is mapped for a
battery, Earnie holds the virtual reserve floor through it instead of Entladesperre / the
Automatik discharge cap. Not mapped: behaviour unchanged.

## Scope

Moves to the new channel: holding the reserve floor (the hold at the floor, the Automatik
discharge cap `reserve_floor_discharge_cap_kw`).

Stays on the existing channels: price-driven Entladesperre above the floor, forced charge
(also the reserve refill), forced discharge, `set_ess_target_soc`, export limit. The MILP keeps
deciding when the reserve is refilled (P2/P3).

## 1. Field

`ess.{id}.set_ess_min_soc`, setpoint, % (0–100), one decimal. Entity-scoped only (no flat plant
key), like the other ESS kinds.

| Where | Change |
|---|---|
| `ehal/ess_fields.py` | add to `ESS_FIELD_KINDS` (→ mapping rows of every battery) |
| `ehal/field_catalog.py` | add to `SETPOINT_FIELDS` (→ HA and static-hub map lists) |
| `ehal/profiles.py` | label "Setpoint Min-SoC (%)", group `ess`, in the ESS profile list next to `set_ess_target_soc` |
| `ehal/models.py` | `EhalSetpoint.set_ess_min_soc: NotRequired[float]` |
| `share/ehal/roles/ess.json` | optional setpoint; notes: "written only on change, daily cap"; `loxone` block `%`, factor 1, clamp 0–100 |
| `share/ehal/setpoint.schema.json` | property 0–100 (and in the `anyOf` list if the target-SoC entry is there) |
| `integrations/ehal_debug_fields.py` | same lists as `set_ess_target_soc` |
| `integrations/loxone_ehal_mapping.py` | config key `ess_min_soc_name`; name hints `min soc`, `min-soc`, `entladeschluss`, `cutoff soc` |
| `share/loxone/recipes/ess.json` | recipe row like `set_ess_target_soc` |
| `integrations/ha_adapter_write.py` | `_write_optional_setpoint(..., "set_ess_min_soc", supported=<kind mapped>)` |
| `integrations/openems_adapter.py` | add to `_OPENEMS_UNCONFIGURED_ESS_FIELDS` (no channel; the field can never be "mapped" on OpenEMS, so the old mechanism always applies there) |
| HA carrier package (`ha_carrier_yaml.fail_safe_signals`) | exclude `set_ess_min_soc` from the fail-safe signals (see § 6) |

Unit conversion: Loxone via the role's `loxone` block (`field_registry`), HA via `ha_units`
(`%` only). No conversion code in the new modules (`ehal-unit-conversion.mdc`). The register's
gain 10 belongs to the Loxone Modbus actuator / HA `modbus` number, not to Earnie.

No pack JSON change: the binding lives in the existing ESS binding map; nothing to migrate.

**"Mapped"** means: the battery's binding resolves for `set_ess_min_soc` (Loxone:
`resolve_primary_ess_binding`; HA: the kind is in the adapter's entities), the backend is not
OpenEMS, and the battery's control is `full` or `limits_only` (not `read_only`). One helper
`ess_min_soc_channel_active(battery_params) -> bool` answers this for all callers.

## 2. Value

Per battery that maps the field. Reserves sit on the primary house battery only
(`apply_virtual_reserve_floor`), so a secondary battery's value is its configured `min_soc`.

    device_min_soc = min_soc + Σ_r contribution_r / capacity · 100

with the configured (house config) `min_soc` and per virtual reserve `r`:

| Reserve state | `contribution_r` (kWh) |
|---|---|
| `standby` (full) | `target_kwh` |
| `discharging` (appliance running, `trigger_active`) | 0 — only this reserve's share is released |
| `empty` / `charging` after a run (refill pending) | `hold_kwh_r`, latched at the stop (§ 3) |
| `empty` / `charging` without a latch (new reserve, first start) | 0 |

Rounded **up** to 0.1 % (never below the reserve), clamped to `[min_soc, max_soc − 0.1]`.

Rule against the read-back loop: with the channel active, `get_ess_soc_min` must not raise the
effective `min_soc` (`settings/ess_limits_resolve.py` takes `max(HK, live)` today). If it reads
the same register, Earnie would read its own floor back as base and add the reserves again on
every cycle. With the channel active the live value is used only as read-back (§ 5).

## 3. Release per consumer run

Example: battery 15 kWh, `min_soc` 5 %, reserves A 0.6 kWh and B 0.5 kWh (full floor
12.4 %):

1. **Start of A** (trigger latched by the wait loop, P1, or the cycle): A goes to
   `discharging`, contribution 0 → `5 + 0.5/15·100` = 8.4 %. Write 1. B keeps its share.
2. **Stop of A** (`set_trigger(active=False)`): latch
   `hold_kwh_A = clamp(floor(SoC reading) % · cap − (min_soc · cap + Σ_{others} contribution), 0, target_A)`
   and write the resulting value, i.e. "Min-SoC = current SoC, at most the full floor".
   Write 2. House loads can no longer take what is left.
3. **Refill done** (A back to `standby`, `stored_kwh ≥ target`): contribution = target →
   full floor 12.4 %. Write 3. The SoC is at or above the floor at that point, so the write
   cannot make the inverter charge from the grid by itself.

Two or three writes per run. Starts and stops seen in the same cycle are one write (the value
is computed once per cycle from all reserve states).

**Open check** (from the brief): does the Huawei charge from the grid on its own when
SoC < Min-SoC (47087 charge-from-grid = 1)? If it does **not**, step 2 can write the full
floor right away (the inverter holds where it is and sleeps, Earnie refills): 2 writes per
run. If it does, step 2 as above is needed. Proposal: implement the 3-step variant first (safe
either way) and drop step 2 by a code change once the check is done; no config switch.

The refill itself is unchanged: P2/P3 plan the forced charge before the next slot where the
reserve pays.

## 4. Writes: only on change, daily cap

New module `integrations/ehal_live_ess_min_soc.py` (one writer for Loxone and HA), state in
`runtime_store/ess_min_soc_state.py` → `runtime/ess_min_soc_state.json` (atomic write like
`powerstation_reserves.json`, no pack file).

State per battery id: `last_written_pct`, `last_written_at`, `day` (local plant date),
`writes_today`, `writes` (list of `{at, pct, reason}` of the day), `hold_kwh` per reserve
(latch of § 3), `cap_warned`.

Write decision each cycle (before the MILP solve, so the plan sees the result):

- `target` = § 2. `last` = `last_written_pct` (`None` before the first write).
- **Step change** (a reserve changed state: start, stop, refill done): write when
  `|target − last| ≥ 0.1`.
- **Drift** (same states, e.g. capacity, `min_soc` or `target_kwh` edited, learned target):
  write only when `|target − last| ≥ 0.5` (`MIN_SOC_DRIFT_PCT`). Smaller drift is ignored and
  logged once at debug level.
- **Cap**: `writes_today < cap`, cap from `plant.ess_min_soc_max_writes_per_day` …
  — see open question Q4; default 6. Counter reset at local midnight. Every publish attempt
  counts (a failed publish may still have reached the register).
- Success → state updated. Failure → trace row with the error, state unchanged, retried next
  cycle (counts again).

Visible: one Live trace row per write (`ehal_writes`, reason in the message: "Reserve A
freigegeben", "Reserve A gehalten", "Reserve voll", "Start", "Drift"), log line
`set_ess_min_soc ess.<id>: 12.4 % → 8.4 % (start powerstation A), write 3/6 today`. The Live
page shows "Min-SoC-Schreibvorgänge heute: n / cap" next to the battery's ESS rows (read from
the state file).

### When the cap is reached (proposal)

- No write. Log **warning** once per battery and day (`cap_warned`):
  `set_ess_min_soc: Tageslimit 6/6 erreicht — Gerät hält 12.4 %, Ziel 8.4 %; nächste
  Schreibung ab 00:00`. Trace row "Übersprungen: Tageslimit" on each cycle with a pending
  change.
- The plan uses the value the device holds (`last_written_pct`), not the target — it stays
  consistent with the device.
- **Release direction** (target < held, an appliance starts): nothing can lower the device
  floor; the appliance runs from the grid / PV for the energy below the held value. Warning as
  above. No fallback.
- **Raise direction** (target > held: refill done, or a stop latch): the energy between held
  and target is held by the old mechanism for the rest of the day — the Automatik discharge cap
  and Entladesperre at the floor (§ 5) with the floor = target. Logged as warning
  `Reserve über dem Geräte-Min-SoC per Entladesperre gehalten (Tageslimit)`. This is the only
  place where the old mechanism comes back with the channel active, and it says so.
- Next day: the first cycle writes the pending target (one write).

## 5. How the plan learns the device holds the floor

New battery param key `_device_min_soc` (set by `prepare_battery_params_for_reserves` when the
channel is active; value = what the device holds after this cycle's write decision).

- **MILP lower bound** (`milp_horizon._apply_reserve_price_floor`): per slot
  `bound[t] = max(bound_P2/P3[t], min(device_kwh, e_init))`. The inverter does not discharge
  below `device_min_soc`, so the plan must not either; `min(…, e_init)` keeps a start below the
  device value (after a stop latch, reading truncation) from forcing a charge in slot 0. The
  P2 floor still decides when missing reserve energy is refilled.
  Consequence: while a reserve is full, its energy is locked also in cheap phases (P2 would
  let the plan use it there). Accepted trade-off: tracking the P2 floor per price phase on the
  device would cost 2–4 writes per day on its own.
- **Automatik discharge cap** (`reserve_floor_discharge_cap_kw`): `None` when the channel is
  active and the cap is not reached (the device enforces the floor; the import-cap cap stays).
- **Hold at the floor → Automatik**: in the write stage (`main.py`, after
  `derive_control_from_milp_plan`), a slot with `MODE_ENTLADESPERRE` and
  `SoC reading ≤ device_min_soc + SOC_READING_RESOLUTION_PCT` is sent as Automatik (mode 0,
  target SoC 99). That is the change that lets the inverter sleep. Above that band
  Entladesperre stays (price-driven hold). One function
  `optimizer/ess_min_soc.py::hold_mode_with_device_floor(...)`, logged when it converts.
- **Forced discharge**: unchanged; its target SoC buffer is additionally clamped at
  `device_min_soc` (the device stops there anyway; the clamp keeps the trace honest).
- **Simulation / baseline / SE**: unchanged. The floor is the same; only the device-side
  mechanism differs. The idle drain below the floor is not modelled today either.
- **Read-back**: when `get_ess_soc_min` is mapped, the cycle compares it with
  `last_written_pct`. A difference > 0.1 % makes the plan use the read-back at once
  (Entladesperre / discharge cap hold the rest). The warning
  (`Gerät meldet Min-SoC X %, geschrieben Y %`) comes only when the difference is still there
  `READ_BACK_CONFIRM_S` (20 min) after the write: a Huawei behind Loxone took a new value
  11 min after the write (NAS log 2026-12-02), and a Loxone actuator that writes on change only
  can lose a write (2026-12-01 21:45, the device kept the old value). This catches a register
  that rejects the value (e.g. a device range limit) or a hub that does not forward it. Earnie
  does not resend; a resend after a lasting difference belongs to the hub (Loxone docs). Without read-back there
  is no verification; the user docs say so.

## 6. Startup and fail-safe

- **Startup** (`push_safe_setpoints_on_startup`, Loxone and HA, not in silent mode, not with
  `EARNIE_SKIP_SAFE_SETPOINTS_ON_START`): compute the target (§ 2, from the persisted reserve
  states) and write it once — unless the read-back (if mapped) or, without read-back, the
  persisted `last_written_pct` already equals it (see Q3). Counts against the cap.
  A reserve whose state differs from the persisted `reserve_states` is not decided at
  startup: the startup reads the stored reserve states without the cycle's trigger sync from
  telemetry, and during an appliance run the slot advance books a released reserve empty. The
  first cycle decides (2026-11-30: a restart during a run wrote a hold and a release).
- The safe ESS push itself (Automatik) is safe with the channel: the device holds the floor.
- **Fail-safe** (HA watchdog, Earnie unreachable): writes nothing to `set_ess_min_soc`. The last
  value stays in the device, which keeps the reserve — the safe state. A watchdog write would
  repeat and cost flash cycles. The field is excluded from `fail_safe_signals`.
- **Silent mode / shadow**: no write, no counter change; the plan uses the old mechanism
  (the device's value is not Earnie's then).
- **Mapping removed**: old mechanism from the next cycle; the device keeps its last value —
  the user docs say to set the cutoff back in the vendor app.

## 7. Hub requirements (user docs)

- Loxone: the Modbus actuator for 47082 must write **on change only** (Earnie's counter counts
  Earnie's changes, not the hub's writes). Value in % with one decimal; the actuator applies
  gain 10. Optional: map `get_ess_soc_min` to the same register for the read-back.
- HA: a `number` entity on the register (Modbus integration), `%`. Earnie calls
  `number.set_value` only on a change.
- Device range: Huawei limits the cutoff SoC (often 0–20 % for on-grid); a floor above the range
  is rejected by the device and only the read-back shows it.

## Tests

- Field registration: catalog / profiles / role / schema lists contain the kind; OpenEMS
  reports it unconfigured; HA writes it only when mapped.
- Value: start/stop/refill sequence for one and two reserves (each keeps its share), rounding
  up, clamp, secondary battery = `min_soc`.
- Writes: no write without change; drift < 0.5 % not written, ≥ 0.5 % written; step change
  ≥ 0.1 % written; simultaneous starts one write; counter persists across a restart and resets
  at local midnight; cap reached → warning once, trace row, held value used, raise direction
  falls back loudly, release direction does not.
- Read-back loop: with the channel active, `get_ess_soc_min` does not raise `min_soc`.
- Plan: bound `max(P2, min(device, e_init))`; Automatik cap `None`; Entladesperre at the floor
  becomes Automatik, above the band it stays; not mapped → all of today's paths unchanged
  (existing tests).
- Startup: writes once when different, skips when equal; silent mode writes nothing.

## Open questions for the maintainer

- **Q1** Device floor = full floor also in cheap phases (§ 5, P2 gating only for refill
  timing). Recommended; the alternative (follow the P2 floor per price phase) costs 2–4 extra
  writes per day.
- **Q2** 3-step release first, 2-step after the grid-charge check (§ 3)?
- **Q3** Startup: skip the write when the read-back / persisted value equals the target
  (recommended: Earnie restarts on every deploy) — or always write once as in the brief?
- **Q4** Cap configuration: `plant.ess_min_soc_max_writes_per_day` in `house_config.json`
  (optional, missing = 6, no migration step) — or a constant only?
- **Q5** Cap behaviour (§ 4): raise direction falls back to Entladesperre / Automatik cap with a
  warning, release direction only warns. OK?

Answers (maintainer, 2026-11-29): all five as recommended.

## As built (2026-11-29)

- **Modules:** `optimizer/ess_min_soc.py` (value, latch, write decision, plan helpers),
  `integrations/ehal_live_ess_min_soc.py` (channel, cap, persistence, Loxone publish, HA result,
  startup, Live status line), `runtime_store/ess_min_soc_state.py`. `main.py::_plan_device_min_soc`
  decides before the solve; the HA value goes out inside the ESS setpoint document
  (`write_ess_setpoints_from_control(min_soc_pct=…)`), the Loxone value through the status.json
  ledger (`_publish_setpoint_traced`).
- **Primary house battery only.** A mapping on another battery is not written and logged once as a
  warning (§ 2 said "secondary = its `min_soc`"; not needed while reserves sit on the primary).
- **Latch:** a reserve in `empty` / `charging` without a latch is latched from the reading the
  first time it is seen (also after a restart or for a new reserve), capped at its target.
- **Cap visibility:** no "Übersprungen" trace row per blocked cycle. Warning once per day (later
  cycles at info level), and the Live-Schreiben section shows "Geräte-Min-SoC … ; Schreibvorgänge
  heute n / cap". A blocked state change stays pending (reserve states are taken over only after a
  successful write), so it is written as a state change the next day.
- **Device covers the floor** (`device_holds_floor`): compared with the P2 floor of slot 0 before
  the P3 band. In the P3 hold zone above the floor the MILP bound is held from the floor, not
  from the start energy, so the plan may use the energy above the device floor (2026-11-30,
  `reserve_price_floor.banded_floor_kwh`); a hold at the floor goes out as Automatik.
- **Decided 2026-11-30 (review):** the forced-discharge target SoC buffer is **not** clamped at
  the device minimum SoC. The inverter stops when its whole-percent reading reaches the target, so
  a target at the device value (e.g. 12.3 %) stopped the discharge up to one step early; the device
  stops at its own minimum anyway (a clamp built in `d6b18a5c` was taken out again). The hold cost (P2)
  and the band (P3) count no idle drain when the device floor covers the reserve floor
  (`battery.idle_drain_hold_kwh(..., held_soc=)`). The HA unit check adds `set_ess_min_soc` as `percent`
  (`ha_units.FIELD_QUANTITY`).
- **Decision failure** (e.g. invalid `plant.ess_min_soc_max_writes_per_day`): logged as an error,
  the cycle holds the reserve with the old mechanism, the device keeps its value.
- **HA:** the generated package re-asserts a setpoint only on a drift (> 1 % of the value + 0.01);
  an entity that rounds to whole percent would be re-written on every tick, so the user docs ask
  for a step of 0.1.

## Review fixes (2026-11-29)

- **Shadow / silent:** the channel is off (`channel_binding`), so the plan keeps the old reserve
  hold, nothing is published and nothing is counted. Before, shadow mode marked the plan and
  counted the blocked Loxone publishes as failed writes.
- **What the plan relies on** (`MinSocDecision.held_pct`): the device value (read-back if it
  contradicts the written value, else the last written value); in a write cycle the lower of the
  old and the new value, because the write goes out after the solve and may fail. A raise
  counts from the next cycle; nothing written yet → old mechanism. A refused value (read-back)
  is planned with what the device reports, the rest of the reserve is held the old way, warning
  once, no rewrite.
- **HA package:** the setpoint automation of `set_ess_min_soc` triggers only on a new published
  value — no `time_pattern` re-assert, no HA-start trigger.
- **Write stage:** `publish_loxone` / `finish_from_ha_records` never raise; a state file that
  cannot be saved switches the channel off until the restart (a lost count could repeat writes).
- **`get_ess_soc_min`** is ignored as a limit only while the channel is active for that battery
  (not silent / shadow / `read_only` / OpenEMS / secondary battery).
