# Cockpit inputs — reconciliation with the smarthome (rule D4)

Status: implemented in **Cockpit P3** (2026-12-12); § 10 names the modules as built.
Backlog: epic **Cockpit** in `backlog/Backlog.md` (Version 2.9), phase **Cockpit P3**.

## 1. Problem

The new Cockpit page lets a household change the everyday charging and absence wishes that
today only the smarthome UI (Loxone, Home Assistant, OpenEMS) can set. Earnie reads these values
through EHAL `get_*` / `sens_*` bindings. With the Cockpit there are **two writers for the same
signal**. Decision D4: both may write, **the most recent write wins**, and the Cockpit always shows
where the active value comes from. This holds for E1–E3; absence (E4) stays an OR of both sides
(§ 5.6).

This note fixes what "most recent" means when one side (the smarthome) never reports a write time,
the file format, and the tests.

## 2. Signals (checked against `main`, 2026-12-12)

| Input | EHAL field (qualified ID) | Unit / type | Read today | Without binding today |
|---|---|---|---|---|
| E1 ready-by time | `ev.<EV>.get_evcs_ready_by_time` | string or number (Loxone AlarmClock SpecialState10 as Unix time, Tna text backup such as `Morgen, 06:00`, legacy `HHMM`) | `optimizer/charging_schedule.py::_loxone_ready_raw` → `parse_loxone_ready_by_time` (next deadline within 24 h); used only if later than the car's availability (`resolve_charging_deadline`) | house profile `charging_schedule.<weekday\|weekend>.ready_by_hour` of the departure day (`charging_deadline_after`) |
| E2 charge limit | `ev.<EV>.get_evcs_limit_soc` | % | `settings/ehal_marker_resolve.py::resolve_get_evcs_limit_soc`; bound but unreadable → `ValueError` | house profile `charging_schedule.target_soc_percent` |
| E3 charge-now floor | `ev.<EV>.get_evcs_soc_min_immediate` | %; ≤ 0 or absent = inactive; clamped to E2 | `resolve_get_evcs_soc_min_immediate`; unreadable → inactive | inactive (no house profile value) |
| E4 absent / holiday | `sens_absent_mode` (plant) | 0/1, digital kind (Loxone reports edges only; the last explicit value stays valid) | `integrations/ehal_live_ops.py::read_absent_mode`, combined in `optimizer/absent_mode.py::resolve_absent_status` | house profile `absent_mode` |

Notes:

- The switch „Jetzt laden“ shows on only if E3 reaches E2 (or was set in the Cockpit); a lower
  smarthome floor is a permanent minimum, shown as its own line. Switching off removes the Cockpit
  entry; it writes 0 only if the smarthome's own floor reaches E2.
- E1–E3 are **vehicle** fields (`ev.<EV>.*`, `ehal/qualified_ids.py::EV_KINDS`), so there is one
  entry per EV, not one per plant. The file is keyed by qualified ID.
- E4 is effective today as **house profile `absent_mode` OR live `sens_absent_mode`**
  (`effective_absent_mode`). Decided (Q3): the OR stays. A Cockpit absence period takes the place
  of the house profile term, the live term is unchanged. E4 is therefore **not** reconciled by
  „last writer wins“: the Cockpit can switch absence on for a period but cannot cancel an absence
  the smarthome reports (§ 5.6).
- No input E5–E13 is in scope here. E5 (EV ↔ wallbox pick) and E6 (PV snow) already have their own
  runtime files (`runtime/ev_assignment_picks.json`, `runtime/pv_snow_state.json`) with one writer.
- The **weekly calendar** (house profile `weekday` / `weekend`) is not part of this file: it edits
  the default in the house profile (phase **Cockpit P4**). The Cockpit keeps "only tomorrow"
  (this file) and "every week" (house profile) visibly apart.

## 3. Sources and origin

Every resolved input carries its origin. The origin is part of the result, not a log detail:

| Origin | Meaning | Example label in the Cockpit (German UI) |
|---|---|---|
| `cockpit` | set in the Cockpit, not expired, newer than the last smarthome write | „im Cockpit geändert, 18:42 · gilt bis morgen 07:00“ |
| `smarthome` | current value of the bound `get_*` / `sens_*` field | „aus Loxone, 07:10“ / „aus Loxone (aktueller Wert)“ |
| `house_profile` | no binding for this field: the house profile default | „Standard: Fertig um 7:00“ |

## 4. File `runtime/cockpit_inputs.json`

Runtime state, not a pack file: it survives a daemon / container restart and is not part of
config migration (same as `pv_snow_state.json`).

```json
{
  "schema_version": 1,
  "signals": {
    "ev.e_golf.get_evcs_ready_by_time": {
      "cockpit": {
        "value": "2026-12-15T06:30:00+01:00",
        "set_at": "2026-12-14T18:42:07+01:00",
        "expires_at": "2026-12-15T06:30:00+01:00"
      },
      "smarthome": {
        "value": "2026-12-15T07:00:00+01:00",
        "read_at": "2026-12-14T18:45:00+01:00",
        "changed_at": "2026-12-14T07:10:00+01:00"
      }
    },
    "sens_absent_mode": {
      "cockpit": {
        "value": true,
        "set_at": "2026-12-14T19:02:11+01:00",
        "expires_at": "2026-12-21T00:00:00+01:00"
      },
      "smarthome": null
    }
  }
}
```

Fields:

- `schema_version`: integer. An unknown version is a load error.
- `signals`: qualified ID → entry. Only the four field kinds of § 2 are allowed; an unknown kind is
  a load error.
- `cockpit`: the last Cockpit write, or `null`.
  - `value`: the value as Earnie uses it: E1 an **absolute deadline** (ISO 8601 with offset), never
    a time of day; E2 / E3 a percent; E4 always `true` (an absence period; ending it early
    deletes the entry).
  - `set_at`: time of the `on_change` in the UI.
  - `expires_at`: required for E1–E4; for E4 the return date, which the Cockpit requires (Q4).
    A missing key or `null` is a load error,
    never a silent "forever" (same rule as `until` in `pv_snow_state.json`).
- `smarthome`: what the daemon last read from the binding, or `null` (never read, or unbound).
  Always `null` for E4: the daemon does not observe E4 for writes (§ 5.6).
  - `value`: the **normalized** value (§ 5.2), not the raw wire value.
  - `read_at`: tick of the last successful read.
  - `changed_at`: tick in which the last smarthome write was detected; `null` if none was ever
    detected since the entry was created.

All timestamps are timezone-aware; naive timestamps are a load error.

**Writers.** The UI writes only `cockpit` sub-entries (in the widget `on_change`, rule
`streamlit-ui-state.mdc`); the daemon writes only `smarthome` sub-entries, drops expired
`cockpit` entries and moves `expires_at` of E2 / E3 (§ 5.5). Both write atomically (`runtime_store/migration/io_util.write_json_atomic`:
temp file + replace) and merge their own part onto a **fresh read** right before saving, so a
Cockpit click between the daemon's read and its save is not lost (pattern of
`pv_snow_state.merge_daemon_result`).

**Missing file** = no entries (first start); this is the normal start state, not an error.

## 5. The rule "last writer wins"

### 5.1 Resolution

For one signal E1–E3 at time `now` (E4: § 5.6):

1. If a `cockpit` entry exists, `now < expires_at`, and
   `set_at > smarthome.changed_at` (or `changed_at` is `null`) → the Cockpit value, origin
   `cockpit`.
2. Else, if the field is bound → the **current** smarthome value of this tick, origin `smarthome`.
   Bound but unreadable keeps today's behaviour of each field (§ 2: E2 raises, E3 inactive, E1 the
   house profile ready-by hour); the reconciliation does not add a new default for it.
3. Else (unbound) → the house profile default of § 2, origin `house_profile`.

While a valid Cockpit entry is active, a failed smarthome read changes nothing: no write can be
detected, the Cockpit value stays.

### 5.2 What counts as a smarthome write

The smarthome reports no write time; the daemon only reads the fields each tick. A **smarthome
write** is a change of the normalized read value against `smarthome.value` stored in the file.
Its time (`changed_at`) is the tick in which the change was detected.

- **Normalization before the comparison**, so that a different spelling of the same value is no
  write:
  - E1: the parsed absolute deadline (`parse_loxone_ready_by_time` with the read time as
    reference). Without this, the Tna text `Morgen, 06:00` turning into `Heute, 06:00` at
    midnight, or a switch between the Unix value and the text backup, would look like a write and
    override a Cockpit exception set in the evening.
    The cycle for 00:00 reads the text before midnight but plans for the new day; the push inbox
    then resolves it against its receive time (since 2026-12-23).
  - E1 **roll-over**: the alarm clock moving on to its next occurrence after the stored deadline
    passed is not a user action; the new value is stored with `changed_at` unchanged. A change is
    a roll-over when (review fixes 2026-12-12):
    - the stored deadline has passed and the new value lies on a later day, and
    - the previous read was before the deadline plus one hour (`ROLL_OVER_GRACE`), which covers
      sources that move their alarm on a few ticks late.
    Any other change is a write: a value that stayed on a passed deadline for more than an hour
    and is changed later, or a change to another time on the same day, also within the hour.
    The days are compared in the planning time zone, so a DST night does not shift them.
    Accepted limit: a smarthome alarm with two entries a day (e.g. 06:00 and 13:00) that moves
    from the first to the second counts as a write, because the value alone cannot tell it from
    a hand change; an EV ready-by time normally has one entry a day.
  - E2 / E3: rounded to whole percent (unit conversion in the HA path can return `79.9999`).
- A **failed read** (`None`) is no reading: it neither counts as a write nor overwrites
  `smarthome.value`.
- **No alarm set** (E1; since 2026-12-24): an empty push, `0` or `-` is a reading of its own, not a
  failed read. The entry gets `smarthome.no_alarm_since`; until the next alarm the house profile's
  time applies as in the plan (origin `house_profile`, „kein Wecker im Smarthome“), also for the end
  of E2 / E3. It is no write: a Cockpit value stays in force. `smarthome.value` keeps the last alarm
  (or `null` if none was ever read), so the next alarm is compared with it as before.
  With `null` the next alarm is always a write: it was set after a read that found none.
  An alarm switched off before its deadline did not run, so the next one is no roll-over. Neither
  is one that comes more than `ROLL_OVER_GRACE` after `no_alarm_since`: it was set by hand.
  Accepted limits:
  - The daemon knows the switch-off only from its next tick. If that tick is at or after the
    deadline, the alarm counts as run and one for a later day, set within the hour, as a
    roll-over; a Cockpit time in force then stays until its own deadline.
  - An alarm clock that reports no alarm on free days counts as a write when its next alarm
    appears, and replaces a Cockpit time set before.
  - If Earnie is down or cannot read the alarm for more than an hour right after a tick that found
    none, an alarm that moved on by itself in that time counts as a write, too: only the time of
    the next read is known.
- **First read** of a field (no `smarthome` sub-entry yet): stored with `changed_at: null`; it is
  not a write. A Cockpit entry made before that read therefore still wins.

### 5.3 Daemon restart

`smarthome.value` is in the file, so the first tick after a restart compares against the value
read before the stop. An unchanged value is no write. A value that **did** change while Earnie was
down counts as a write, stamped with the first tick after the start: that is the earliest moment
Earnie can know it, and the user did change it in the smarthome after the last Cockpit write that
Earnie saw.

Accepted limit (E1): if the stored deadline passed while Earnie was down, the last read was before
it plus `ROLL_OVER_GRACE`, and the new value lies on a later day, the change counts as a roll-over (§ 5.2), also when it
was set by hand during the stop; the value alone cannot tell the two apart. A still active Cockpit
exception then keeps winning until its deadline.

An in-memory "last read" would turn every restart into a write for every bound field and silently
drop all Cockpit exceptions; this is why it lives in the file.

### 5.4 Simultaneous changes

A Cockpit write and a smarthome change within the same tick interval cannot be ordered exactly:
the smarthome change happened at some point between two reads. The rule takes the detection tick
as the smarthome time, so if `set_at ≤ changed_at` the **smarthome wins**, ties included. The
Cockpit then shows „aus Loxone, 18:45“ next to a value the user has just changed; the origin label
makes this explainable. Decided (Q2, 2026-12-12): the smarthome wins; the Cockpit gets no grace
interval.

### 5.5 Expiry

Cockpit values are exceptions ("only tomorrow"), not a new default; they must not stick.

| Input | `expires_at` |
|---|---|
| E1 | the deadline itself |
| E2 | the ready-by time in force (E1: Cockpit, smarthome or house profile); it moves with E1 as long as the entry has not expired |
| E3 | the same deadline as E2; unplugging the car does not end it (Q5) |
| E4 | the return date; the Cockpit does not accept an absence without one (Q4) |

E2 and E3 follow E1 (`follow_ready_by`, since 2026-12-21; before, they kept the deadline that was
active when they were set): the UI moves their end together with a Cockpit change of „Fertig um“,
the daemon on each tick for a change in the smarthome or in the weekly plan. The daemon drops
expired entries first, so an alarm that moves on to the next day at its deadline does not extend
them. While E1 is bound but was never read, or lies in the past, they keep their end; without an alarm (§ 5.2) they follow the house profile.

An expired entry is never applied, even before the daemon has removed it (§ 5.1 checks `now`). The
daemon drops expired entries on its next tick and logs one line per drop. After the expiry the
current smarthome value (or the house profile default) applies again, with its origin shown.

"Every week" changes go to the house profile (weekly calendar, **Cockpit P4**) and never expire.

### 5.6 Absence (E4)

Absence is an OR, not a reconciliation (Q3):

- **effective absent** = an active Cockpit absence period (`now < expires_at`) **OR** the live
  `sens_absent_mode` (bound and readable; unbound or unreadable keeps today's behaviour of
  `read_absent_mode`).
- The Cockpit period replaces the house profile switch `absent_mode` (house profile layout,
  stage 2). The config migration removes the switch; after it the install is „present“. A pack
  that had the switch on loses that state, and the user switches absence on again in the Cockpit
  (Q7).
- Origin shown: `cockpit` while a period is active (with its return date), else `smarthome` while
  the live value is on. If both are on, the Cockpit says so („Abwesend bis 21.12. · auch in
  Loxone gesetzt“): ending the Cockpit period then does not end the absence.
- The daemon stores no `smarthome` sub-entry for E4 and detects no E4 writes.

## 6. Why the default is an explicit rule, not a silent fallback

`no-implicit-fallbacks.mdc` forbids inventing a value to hide a gap. Steps 2 and 3 of § 5.1 are not
that:

- They are the **existing, documented** resolution order of each field (§ 2: Loxone / HA value
  before the house profile); the Cockpit adds a source in front, it does not add a default.
- The resolution returns the origin together with the value, and the Cockpit **always shows** it
  („Standard: Fertig um 7:00“). A result without origin is a programming error and raises.
- A bound but unreadable field is not turned into the house profile default; it keeps today's
  behaviour (§ 5.1 step 2). Only an **unbound** field uses the house profile, which is the
  configured intent of that install.
- A broken file is a load error, not "no entries" (§ 7).

## 7. Errors

| Case | Behaviour |
|---|---|
| file missing | no entries (first start) |
| invalid JSON, unknown `schema_version`, unknown field kind, naive timestamp, missing or `null` `expires_at` | load error: the daemon logs it, leaves the file untouched and plans **without any Cockpit entry** (smarthome and house profile values, same as the PV snow switch, Q6); the Cockpit shows the error at the inputs and offers to reset the file |
| Cockpit write while the file is broken | refused with the error shown; the UI does not overwrite a file it cannot read |
| field unbound and no house profile value (E3) | inactive, origin `house_profile` |

## 8. Installations without a smarthome UI

Where the smarthome backend runs headless (nobody edits its values), the Cockpit is the only
source in practice. Recommended setup: leave E1–E3 **unbound** there, so the rule reduces to
Cockpit vs house profile and no backend-internal value change can count as a user write. If they
are bound anyway, the rule still holds; a value the backend changes by itself would then override
the Cockpit like a user write.

## 9. Known weakness: the smarthome UI shows the old value

After a Cockpit change the smarthome UI keeps showing its own, now inactive value; a user who
looks there sees something else than Earnie applies. Writing the value back would remove this, but:

- EHAL has no `set_*` counterpart for these four fields today (`docs/referenz/ehal.md`), and not
  every binding can be written (a Loxone AlarmClock, an HA `input_datetime` behind an automation).
- A write-back must store the written value as `smarthome.value` in the same step, or the next
  read would detect it as a smarthome write.

Decided (Q1, 2026-12-12): no write-back in **Cockpit P3**. It becomes a backlog item of its own
after the prototypes if users turn out to keep using both UIs.

## 10. Where it goes in the code (proposal)

- `runtime_store/cockpit_inputs.py`: load / validate / save / merge, the file of § 4.
- `optimizer/cockpit_inputs_resolve.py`: the pure rule of § 5 —
  `observe(state, readings, now) -> state` (detect writes, drop expired entries) and
  `resolve(state, signal, current_reading, default, now) -> ResolvedInput(value, origin, since, expires_at)`.
  No Streamlit, no I/O.
- As built: `runtime_store/cockpit_inputs.py` (file, Cockpit writes, overlay), `optimizer/cockpit_inputs_resolve.py` (`observe`, `winning_cockpit_value`, `overrides`, `describe`), `integrations/cockpit_inputs_live.py` (daemon tick, called at the start of `live_cycle.inputs.read_cycle_inputs`), `ui/cockpit_inputs_panel.py` (Cockpit page). The E1 override enters as a Unix time through `charging_schedule._loxone_ready_raw`, so every path that parses the raw ready-by value sees it; E2 / E3 in `resolve_get_evcs_limit_soc` / `resolve_get_evcs_soc_min_immediate` (an E3 Cockpit value of 0 switches charge-now off). Absence: `optimizer.absent_mode.cockpit_absence` (overlay in the daemon, file outside), migration step `dm6.house_absent_switch_removal`.
- Daemon: reads the E1–E3 kinds once per tick, calls `observe`, saves, and installs the resolved
  values as an overlay that `resolve_get_evcs_limit_soc`, `resolve_get_evcs_soc_min_immediate`,
  `resolve_charging_deadline` and `resolve_absent_status` consult. Outside the daemon (UI,
  Szenarien-Explorer, tests) no overlay is installed and nothing is observed, the same split as
  `runtime_store/ev_assignments.py`. The UI reads the file only to show values and origins.

**Weekly plan (P4)** is not an input of this rule: it is permanent and lives in the house profile. `house_config/ev_week_plan.py` changes one day type (`weekday` / `weekend`: on / off, `ready_by_hour`) of one EV of the active profile and saves through `save_house_profiles_document` (same normalization as the house configurator; Shadow Mode refuses). The data model has two day types, not seven: decided 2026-12-12, seven single days would need a migration and stay out of scope. `daily_rest_soc` is not in the Cockpit (decided 2026-12-20): it is the expected charge on arrival (energy = charge limit minus `daily_rest_soc`), an assumption for a car that is away or whose SoC is unknown, and not a target; until then the panel showed it wrongly as „Tagesziel (%)“. It stays in the house configurator as „Rest-SOC“, like the arrival hour; the Cockpit shows both below each row. A day type switched off and on again gets its last plan back from the browser session (the house profile keeps no plan that is off); a new session starts from the defaults. `ui/cockpit_week_plan_panel.py` shows the two rows below the exceptions of each EV; the house configurator re-seeds from the file stamp, the daemon reloads the config each cycle.

## 11. Tests

Unit tests of the pure rule (`tests/test_cockpit_inputs.py`), no Streamlit, fixed clocks:

- **Restart:** state with `smarthome.value = v`, new reading `v` after a restart → no write,
  Cockpit entry stays active. Reading `w ≠ v` after a restart → write at the first tick, Cockpit
  entry older than that tick loses.
- **Order:** Cockpit then smarthome change → smarthome; smarthome change then Cockpit → Cockpit.
- **Same tick:** Cockpit `set_at` between two reads and a change detected at the second read →
  smarthome (§ 5.4); equal timestamps → smarthome.
- **Expiry:** an entry is applied up to `expires_at` and not at `expires_at`; after expiry the
  current smarthome value, or the house profile default when unbound, with the matching origin;
  `observe` drops it.
- **Moved ready-by time:** E2 / E3 set for 07:00, E1 moved later or earlier (Cockpit, smarthome,
  weekly plan) → they end with the new time, and do not follow the roll-over to the next day.
- **Read failures:** `None` readings neither write nor overwrite `smarthome.value`; an active
  Cockpit entry survives them.
- **First read:** stored with `changed_at: null`; an earlier Cockpit entry keeps winning.
- **E1 normalization:** `Morgen, 06:00` → `Heute, 06:00` across midnight is no write; Unix value ↔
  text backup with the same deadline is no write; roll-over after a passed deadline is no write;
  a changed future deadline is a write.
- **E2 / E3 rounding:** `79.9999` vs `80` is no write.
- **Unbound:** origin `house_profile`, value from the house profile, E3 inactive.
- **E3 unplug:** unplugging before the deadline keeps the Cockpit floor active.
- **E4:** period OR live value; the Cockpit period cannot switch off a live absence; the period
  ends at its return date; an E4 entry without return date is a load error.
- **File:** round trip; each load error of § 7; merge keeps a UI write made between the daemon's
  read and its save; with a broken file the daemon plans with smarthome / house profile values and
  reports the error.

Daemon and UI: one integration test that runs two ticks with a Cockpit write in between and checks
the planned deadline; AppTest of the Cockpit input with origin label (skill `streamlit-apptest`).

## 12. Decisions and open questions

Decided by the maintainer on 2026-12-12:

- **Q1** Write-back into the smarthome (§ 9): not in **Cockpit P3**; a later item if needed.
- **Q2** Simultaneous changes (§ 5.4): the smarthome wins.
- **Q3** Absence (§ 5.6): the OR with the live value stays; the Cockpit replaces the house profile
  switch and cannot cancel a smarthome absence.
- **Q4** Absence needs a return date in the Cockpit; no open-ended period.
- **Q5** E3 „charge now“ ends at the deadline only, not on unplug.
- **Q6** Broken file: the daemon plans without Cockpit entries and reports the error (§ 7).
- **Q7** House profile switch `absent_mode` on at migration time: no special handling. The
  migration removes the switch, the install is „present“ afterwards, and the user switches absence
  on again in the Cockpit if needed. The per-consumer `absent_mode_enabled` (which consumers take
  part in an absence) is configuration and stays in the house profile.
