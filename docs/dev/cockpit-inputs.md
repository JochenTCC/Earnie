# Cockpit inputs — reconciliation with the smarthome (rule D4)

Status: design, nothing implemented (2026-12-12).
Backlog: epic **Cockpit** in `backlog/Backlog.md` (Version 2.9), phase **Cockpit P3**.

## 1. Problem

The new Cockpit page lets a household change the everyday charging and absence wishes that
today only the smarthome UI (Loxone, Home Assistant, OpenEMS) can set. Earnie reads these values
through EHAL `get_*` / `sens_*` bindings. With the Cockpit there are **two writers for the same
signal**. Decision D4: both may write, **the most recent write wins**, and the Cockpit always shows
where the active value comes from.

This note fixes what "most recent" means when one side (the smarthome) never reports a write time,
the file format, and the tests.

## 2. Signals (checked against `main`, 2026-12-12)

| Input | EHAL field (qualified ID) | Unit / type | Read today | Without binding today |
|---|---|---|---|---|
| E1 ready-by time | `ev.<EV>.get_evcs_ready_by_time` | string or number (Loxone AlarmClock SpecialState10 as Unix time, Tna text backup such as `Morgen, 06:00`, legacy `HHMM`) | `optimizer/charging_schedule.py::_loxone_ready_raw` → `parse_loxone_ready_by_time` (next deadline within 24 h); used only if later than the car's availability (`resolve_charging_deadline`) | house profile `charging_schedule.<weekday\|weekend>.ready_by_hour` (`deadline_from_ready_hour`) |
| E2 charge limit | `ev.<EV>.get_evcs_limit_soc` | % | `settings/ehal_marker_resolve.py::resolve_get_evcs_limit_soc`; bound but unreadable → `ValueError` | house profile `charging_schedule.target_soc_percent` |
| E3 charge-now floor | `ev.<EV>.get_evcs_soc_min_immediate` | %; ≤ 0 or absent = inactive; clamped to E2 | `resolve_get_evcs_soc_min_immediate`; unreadable → inactive | inactive (no house profile value) |
| E4 absent / holiday | `sens_absent_mode` (plant) | 0/1, digital kind (Loxone reports edges only; the last explicit value stays valid) | `integrations/ehal_live_ops.py::read_absent_mode`, combined in `optimizer/absent_mode.py::resolve_absent_status` | house profile `absent_mode` |

Notes:

- E1–E3 are **vehicle** fields (`ev.<EV>.*`, `ehal/qualified_ids.py::EV_KINDS`), so there is one
  entry per EV, not one per plant. The file is keyed by qualified ID.
- E4 is effective today as **house profile `absent_mode` OR live `sens_absent_mode`**
  (`effective_absent_mode`). The reconciliation replaces the live term; see open question Q3 for
  the house profile term.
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
      "cockpit": null,
      "smarthome": {"value": false, "read_at": "2026-12-14T18:45:00+01:00", "changed_at": null}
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
    a time of day; E2 / E3 a percent; E4 a boolean.
  - `set_at`: time of the `on_change` in the UI.
  - `expires_at`: required for E1–E3, may be `null` for E4 (Q4). A missing key is a load error,
    never a silent "forever" (same rule as `until` in `pv_snow_state.json`).
- `smarthome`: what the daemon last read from the binding, or `null` (never read, or unbound).
  - `value`: the **normalized** value (§ 5.2), not the raw wire value.
  - `read_at`: tick of the last successful read.
  - `changed_at`: tick in which the last smarthome write was detected; `null` if none was ever
    detected since the entry was created.

All timestamps are timezone-aware; naive timestamps are a load error.

**Writers.** The UI writes only `cockpit` sub-entries (in the widget `on_change`, rule
`streamlit-ui-state.mdc`); the daemon writes only `smarthome` sub-entries and drops expired
`cockpit` entries. Both write atomically (`runtime_store/migration/io_util.write_json_atomic`:
temp file + replace) and merge their own part onto a **fresh read** right before saving, so a
Cockpit click between the daemon's read and its save is not lost (pattern of
`pv_snow_state.merge_daemon_result`).

**Missing file** = no entries (first start); this is the normal start state, not an error.

## 5. The rule "last writer wins"

### 5.1 Resolution

For one signal at time `now`:

1. If a `cockpit` entry exists, `now < expires_at` (or `expires_at` is `null` for E4), and
   `set_at > smarthome.changed_at` (or `changed_at` is `null`) → the Cockpit value, origin
   `cockpit`.
2. Else, if the field is bound → the **current** smarthome value of this tick, origin `smarthome`.
   Bound but unreadable keeps today's behaviour of each field (§ 2: E2 raises, E3 inactive, E1 the
   house profile ready-by hour, E4 off); the reconciliation does not add a new default for it.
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
  - E1 **roll-over**: if the stored deadline has already passed when the new one is read, the
    change is the alarm clock moving on to its next occurrence, not a user action. The new value is
    stored with `changed_at` unchanged.
  - E2 / E3: rounded to whole percent (unit conversion in the HA path can return `79.9999`).
  - E4: boolean.
- A **failed read** (`None`) is no reading: it neither counts as a write nor overwrites
  `smarthome.value`.
- **First read** of a field (no `smarthome` sub-entry yet): stored with `changed_at: null`; it is
  not a write. A Cockpit entry made before that read therefore still wins.

### 5.3 Daemon restart

`smarthome.value` is in the file, so the first tick after a restart compares against the value
read before the stop. An unchanged value is no write. A value that **did** change while Earnie was
down counts as a write, stamped with the first tick after the start: that is the earliest moment
Earnie can know it, and the user did change it in the smarthome after the last Cockpit write that
Earnie saw.

An in-memory "last read" would turn every restart into a write for every bound field and silently
drop all Cockpit exceptions; this is why it lives in the file.

### 5.4 Simultaneous changes

A Cockpit write and a smarthome change within the same tick interval cannot be ordered exactly:
the smarthome change happened at some point between two reads. The rule takes the detection tick
as the smarthome time, so if `set_at ≤ changed_at` the **smarthome wins**, ties included. The
Cockpit then shows „aus Loxone, 18:45“ next to a value the user has just changed; the origin label
makes this explainable. Q2 asks whether the Cockpit should instead win within one tick interval.

### 5.5 Expiry

Cockpit values are exceptions ("only tomorrow"), not a new default; they must not stick.

| Input | `expires_at` |
|---|---|
| E1 | the deadline itself |
| E2 | the deadline of the charging cycle the change belongs to (the active E1 deadline when it was set) |
| E3 | the same deadline as E2 (Q5: also on unplug?) |
| E4 | the return date if one was entered, else `null` (Q4) |

An expired entry is never applied, even before the daemon has removed it (§ 5.1 checks `now`). The
daemon drops expired entries on its next tick and logs one line per drop. After the expiry the
current smarthome value (or the house profile default) applies again, with its origin shown.

"Every week" changes go to the house profile (weekly calendar, **Cockpit P4**) and never expire.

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
| invalid JSON, unknown `schema_version`, unknown field kind, naive timestamp, missing `expires_at` on E1–E3 | load error: the daemon logs it and leaves the file untouched; the Cockpit shows the error at the inputs and offers to reset the file (Q6 for the daemon side) |
| Cockpit write while the file is broken | refused with the error shown; the UI does not overwrite a file it cannot read |
| field unbound and no house profile value (E3) | inactive, origin `house_profile` |

## 8. Installations without a smarthome UI

Where the smarthome backend runs headless (nobody edits its values), the Cockpit is the only
source in practice. Recommended setup: leave E1–E4 **unbound** there, so the rule reduces to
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

Open (Q1); not needed for the Cockpit prototypes.

## 10. Where it goes in the code (proposal)

- `runtime_store/cockpit_inputs.py`: load / validate / save / merge, the file of § 4.
- `optimizer/cockpit_inputs_resolve.py`: the pure rule of § 5 —
  `observe(state, readings, now) -> state` (detect writes, drop expired entries) and
  `resolve(state, signal, current_reading, default, now) -> ResolvedInput(value, origin, since, expires_at)`.
  No Streamlit, no I/O.
- Daemon: reads the four kinds once per tick, calls `observe`, saves, and installs the resolved
  values as an overlay that `resolve_get_evcs_limit_soc`, `resolve_get_evcs_soc_min_immediate`,
  `resolve_charging_deadline` and `resolve_absent_status` consult. Outside the daemon (UI,
  Szenarien-Explorer, tests) no overlay is installed and nothing is observed, the same split as
  `runtime_store/ev_assignments.py`. The UI reads the file only to show values and origins.

## 11. Tests

Unit tests of the pure rule (`tests/test_cockpit_inputs_resolve.py`), no Streamlit, fixed clocks:

- **Restart:** state with `smarthome.value = v`, new reading `v` after a restart → no write,
  Cockpit entry stays active. Reading `w ≠ v` after a restart → write at the first tick, Cockpit
  entry older than that tick loses.
- **Order:** Cockpit then smarthome change → smarthome; smarthome change then Cockpit → Cockpit.
- **Same tick:** Cockpit `set_at` between two reads and a change detected at the second read →
  smarthome (§ 5.4); equal timestamps → smarthome.
- **Expiry:** an entry is applied up to `expires_at` and not at `expires_at`; after expiry the
  current smarthome value, or the house profile default when unbound, with the matching origin;
  `observe` drops it.
- **Read failures:** `None` readings neither write nor overwrite `smarthome.value`; an active
  Cockpit entry survives them.
- **First read:** stored with `changed_at: null`; an earlier Cockpit entry keeps winning.
- **E1 normalization:** `Morgen, 06:00` → `Heute, 06:00` across midnight is no write; Unix value ↔
  text backup with the same deadline is no write; roll-over after a passed deadline is no write;
  a changed future deadline is a write.
- **E2 / E3 rounding:** `79.9999` vs `80` is no write.
- **Unbound:** origin `house_profile`, value from the house profile, E3 inactive.
- **File:** round trip; each load error of § 7; merge keeps a UI write made between the daemon's
  read and its save.

Daemon and UI: one integration test that runs two ticks with a Cockpit write in between and checks
the planned deadline; AppTest of the Cockpit input with origin label (skill `streamlit-apptest`).

## 12. Open questions

- **Q1** Write-back into the smarthome (§ 9): needed before installs where users keep both UIs?
- **Q2** Simultaneous changes (§ 5.4): smarthome wins (proposal) or Cockpit wins within one tick
  interval?
- **Q3** E4 and the house profile switch `absent_mode`: today it is ORed with the live value. With
  the switch moving into the Cockpit (house profile layout, now part of this epic), does the house
  profile switch go away, so that the Cockpit can also switch absence off?
- **Q4** E4 without a return date: no expiry (proposal), or a required end date?
- **Q5** E3 "charge now": expire at the deadline only (proposal) or also on unplug?
- **Q6** Broken file on the daemon side: apply smarthome / house profile values with a visible
  error (proposal, like the PV snow switch), or stop planning until the file is fixed?
