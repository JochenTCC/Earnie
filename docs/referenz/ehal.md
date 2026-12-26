# EHAL — Earnie Hardware Access Layer (schema_version 4)

**Status:** current, `schema_version` 4.

- SoC exists only as `ess.{id}.sens_ess_soc` (no plant-flat `sens_ess_soc`).
- Bindings are entity-scoped.
- The role `inverter` is optional and entity-scoped.

| Topic | Link |
| ----- | ---- |
| Canonical field names | [docs/ui/ehal-com.md](../ui/ehal-com.md) §B / §C |
| Schemas | [share/ehal/](../../share/ehal) |
| Python | [ehal/](../../ehal) |
| Lab mapping (OpenEMS) | [openems-testing-platform-todo.md](../dev/openems-testing-platform-todo.md) |
| Lab setup (Compose, Earnie ↔ OpenEMS) | [openems-lab-setup.md](../dev/openems-lab-setup.md) |
| Lab setup (Compose, Earnie ↔ HA + evcc) | [ha-lab-setup.md](../dev/ha-lab-setup.md) |

## Purpose and naming

**EHAL** (Earnie Hardware Access Layer) is the only southbound contract between Earnie Core (48h optimizer / Live) and hardware hubs. Wire format is normalized JSON: **Telemetry**, **Setpoints**, and **Capability-Flags**.

Do **not** call this layer “SAM” (Businessplan “SAM” = market size only).

Earnie Core remains the sole strategic optimizer. Hubs provide I/O and device catalogs only. Adapters **translate**; they do not embed competing surplus/spot strategies into the math core.

## Core contract


| Rule          | Detail                                                                                                                                                                                                                                                                                                                               |
| ------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Consumption   | Optimizer / Live consume **only** EHAL types from `ehal` / these schemas                                                                                                                                                                                                                                                             |
| Hub isolation | No OpenEMS, Home Assistant, evcc, or Loxone types in the math core                                                                                                                                                                                                                                                                   |
| Adapter duty  | Map hub channels/entities → EHAL; normalize signs and units inside the adapter                                                                                                                                                                                                                                                       |
| Transport     | Network only (REST / WebSocket / JSON). No linking or copying hub source into Earnie repos (Separate Works; keeps OpenEMS copyleft out of Earnie: Edge EPL-2.0, UI AGPL-3.0)                                                                                                                                                                                                |
| Loxone today  | Default `ehal.backend=loxone` uses [integrations/loxone_adapter.py](../../integrations/loxone_adapter.py) for plant telemetry/setpoints. Entity-scoped keys on `plant` / `consumers[]` / `batteries[].ehal_bindings` / `inverters[].ehal_bindings` are **activation flags** (empty Merker values); wire I/O is VO push + `status.json` under qualified IDs. ESS reads/writes use `ess.{id}.*` on batteries (no `LOXONE_*` loud-name config slots, no plant-flat ESS alias merge). Structure/greenfield presence uses LoxAPP3 (no Merker HTTP in production Python). Mapping UI: EHAL-Com. |
| HA today      | `ehal.backend=ha`; **push-only** (same HTTP contract as Loxone). HA pushes activated reads to `GET /ehal/telemetry/<qualified-id>/<value>` (token); setpoints on `GET /ehal/status.json` (alias `/ehal/loxone/status.json`). Listener: `system.ehal_http_port` (default **8541**; legacy `system.ehal_loxone_http_port` migrated by `dm4.ehal_http_port`). Entity-scoped `ehal_bindings` are **activation flags** (empty values — Earnie stores no HA `entity_id`). Carrier YAML from EHAL-Com (`ENTITY_*` placeholders + periodic push). There is no `ehal.ha.transport` and no REST pull (a leftover key is removed by migration `dm4.ha_pull_removal`). Optional `sign` / `boolean_invert` under `ehal.ha`; no HA URL / token needed (Earnie never calls the HA API; `EHAL_HA_*` entries in `config/.env` are ignored). |
| Inverter today | Role `inverter`: bindings `inv.{id}.*` on `inverters[].ehal_bindings`. When an inverter has attached PV systems, `sens_inv_power_pv` is required; plant AC PV is derived as Σ inv · η_inv (not a telemetry document field). |




## Qualified EHAL IDs

Exchange / display form of every signal on the push/exchange wire and in `status.json` keys (Loxone VO; HA **push** uses the same qualified IDs). Implemented in `ehal/qualified_ids.py` (builders + `parse_qualified_id`).

| Form | Example | Notes |
| ---- | ------- | ----- |
| Plant bare | `sens_temperature_outside` | House-wide fields without a device Kennung; plant AC PV is derived from `inv.{id}.*`; optional per-PV-system power uses `pv.{id}.*` |
| Grid meter | `grid.meter.sens_grid_power_active` | First Kennung `meter`. Plant **storage** keeps bare kind keys |
| Battery | `ess.<Kennung>.sens_ess_soc` | Entity-scoped binding key |
| Consumer by type | `consumer.<slug>.set_enable`, `heatpump.<slug>.*`, `pool.<slug>.*` (incl. `pool_filter`) | Storage and exchange; `flex.<slug>.*` is accepted on parse / dual-read, migration step `dm4.consumer_flex_bindings` rekeys stored ones |
| EV split | `evcs.<slug>.set_evcs_max_current`, `ev.<slug>.sens_evcs_soc_act` | Namespace chosen by field kind. Charger fields carry the **wallbox's** Kennung (`evcs.<Wallbox>.*`), vehicle fields the EV's (`ev.<EV>.*`); a wallbox has a fixed EV or is open to dynamic EVs. After `dm6.wallboxes` a migrated wallbox has its EV's Kennung, so the IDs are unchanged. There is no vehicle ID field: home wallboxes report none (IEC 61851 has no vehicle ID; RFID identifies a user, not a car), so the dynamic assignment never relies on one and uses `ev.<EV>.sens_ev_connected` (plug match), `ev.<EV>.sens_ev_charge_power` (test charge) or the user's pick on the Monitor page |
| Inverter | `inv.<Kennung>.*` | Entity-scoped on `inverters[].ehal_bindings` |
| Heartbeat (read) | `heartbeat_smarthome` | Link proof Hub→Earnie; not a field kind |
| Heartbeat (write) | `heartbeat_earnie` | Earnie→Hub Unix watchdog in `status.json`; not a field kind |
| Request optimize | `request_optimize` | Daemon HTTP wake receipt (`POST /ehal/loxone/request_optimize`); not a field kind |

`parse_qualified_id(id)` → `ParsedQualifiedId(namespace, kennung, kind, raw)` or `None`. Plant bare, heartbeats, and `request_optimize` have `namespace` / `kennung` = `None`. Round-trip: builders → parse → `format_qualified_id` restores the exchange string.

## Schema version and envelope

Every Telemetry, Setpoint, and Capabilities document uses the same envelope fields:


| Field            | Type              | Required | Meaning                                                                                                  |
| ---------------- | ----------------- | -------- | -------------------------------------------------------------------------------------------------------- |
| `schema_version` | integer           | yes      | Wire version; **current =** `4` |
| `ts`             | string (ISO-8601) | yes      | Sample / write time with timezone (`Z` or offset). Prefer UTC.                                           |
| `adapter_id`     | string            | yes      | Stable adapter instance id (e.g. `openems-lab`, `earnie-hems`)                                           |


**Frozen choice:** `ts` is **ISO-8601 with timezone**, not epoch milliseconds.

## Units and sign convention (frozen)

EHAL base units (adapters normalize hub-native units into these):


| Quantity / domain                                                                                                                                  | Unit   | Sign / range                                                                          |
| -------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ------------------------------------------------------------------------------------- |
| Active power telemetry (`sens_grid_power_active`, `sens_pv_production_active`, `sens_evcs_active_power`, `sens_ess_power`, `sens_inv_power_ac`, `sens_inv_power_pv`, `sens_power_consumers`, consumer `sens_power_act`, `sens_ev_charge_power`) | **W**  | See below                                                                             |
| ESS charge/discharge **limits**, `set_grid_export_power_limit` / `get_grid_export_power_limit`, `get_ess_max_charge_power` / `get_ess_max_discharge_power`, `get_inv_max_ac_power` / `get_inv_max_pv_power`, `set_inv_ac_power_limit` | **W**  | Non-negative **magnitudes** (true caps); direction is in the field name, not the sign |
| `set_ess_active_power`                                                                                                                             | **W**  | Signed; `+` = discharge, `−` = charge (omit on Automatik)                             |
| Energy counters / capacity (`sens_pv_energy`, `sens_grid_energy_import` / `_export`, `sens_ess_energy_charge` / `_discharge`, `sens_energy_total`, `sens_evcs_bat_capacity`) | **kWh** | Cumulative or capacity ≥ `0`; HA may convert Wh → kWh at the boundary                 |
| `sens_ess_soc` / EV SoC fields                                                                                                                     | **%**  | `0`…`100`                                                                             |
| `set_evcs_max_current` / `get_evcs_nominal_current`                                                                                                | **A**  | Non-negative                                                                          |
| Temperature (`sens_temperature_outside`, pool water/setpoint/tolerance, heat-storage `sens_temperature_heat_storage` / `_low`)                     | **°C** | Celsius only (no °F on the wire); adapters must convert hub °F if ever present        |
| Heat feedback, level 3 (`sens_temperature_heat_storage_top`, `sens_temperature_source`, `sens_temperature_dhw`, `sens_temperature_room`, `get_temperature_heat_storage_setpoint` / `_max`, `get_temperature_dhw_min`, `get_temperature_room_setpoint`) | **°C** | As above |
| `get_temperature_heat_storage_tolerance`                                                                                                           | **K**  | Band below the setpoint; `≥ 0`                                                        |
| `sens_heat_power`                                                                                                                                  | **W**  | Thermal power, `≥ 0`; Loxone kW via the role's `loxone` block                         |
| `sens_operating_mode` / `sens_sg_ready_state`                                                                                                      | —      | Enum `0`…`6` (off, space heating, hot water, defrost, locked, cooling, fault) / SG-Ready state `1`…`4` |
| `set_sg_ready_state` (level 1, HeatControl P2; `heatpump.<id>.set_sg_ready_state`)                                                                 | —      | SG-Ready state; Earnie sends `3` (charge to setpoint + `heat_storage.boost_k`) where the plan runs the generator, `4` for a planned run on a negative buy price or curtailed PV surplus (only with COP points), else `2`; `1` is not sent. Backend falls back to `2` when `status.json` is stale |
| `set_temperature_heat_storage_target` (level 2, HeatControl P3; `heatpump.<id>.set_temperature_heat_storage_target`)                               | **°C** | Store charge target, read by the controller as its store setpoint: the planned end temperature of the present run at the charge sensor minus the band's tolerance (the controller ends a charge at setpoint + tolerance); end between setpoint and setpoint + boost (capped by `get_temperature_heat_storage_max`); a run that started on a target is held until the store reaches it; `0` = no target. Backend falls back to `0` when `status.json` is stale |
| `set_temperature_room_offset` (level 2, HeatControl P6; `heatpump.<id>.set_temperature_room_offset`)                                               | **K**  | Room offset, may be negative: the planned room temperature one hour ahead minus `target_temp_c`, inside the house's comfort band; the backend adds it to the room setpoints of the participating rooms. With `sens_temperature_room` it forms the EHAL function `building_store`. `0` = no shift. Backend falls back to `0` when `status.json` is stale |
| Duration (`get_filter_remaining_hours`, `get_filter_native_duration_hours`, …)                                                                     | **h**  | Hours; non-negative                                                                   |
| Modes / flags (`set_ess_mode`, `set_evcs_mode`, `sens_absent_mode`, `sens_evcs_connected`, …)                                                       | —      | Dimensionless (enums or `0`/`1`); no physical unit                                    |


**Export limit "unconstrained":** sticky backends always receive a number on `set_grid_export_power_limit`. When no cap applies, Earnie writes the plant's physical export maximum = Σ over **grid-tied** inverters of `min(max_ac_power_kw, PV kWp of its PV systems capped by max_pv_input_kw + max discharge of its force-dischargeable batteries)`; an inverter without `max_ac_power_kw` contributes the uncapped sum. `island` inverters contribute nothing. Fallback when all unknown: `1 000 000` W. ESS bindings use entity-scoped `ess.{slug}.*` on `batteries[].ehal_bindings`; inverter bindings use `inv.{id}.*` on `inverters[].ehal_bindings`.

**Grid** (`sens_grid_power_active`)**:** `+` = grid **import** (Bezug), `−` = **export** (Einspeisung). Adapters normalize hub-native signs before emit.

**PV (plant AC, internal):** production ≥ `0` (W). Interval energy = ∫ power × Δt (no cumulative counter on the wire). Bare plant `sens_pv_production_active` is **not** on the telemetry document. Plant AC PV is always derived as Σ (grid-tied `inv.{id}.sens_inv_power_pv` · η_inv). Optional entity-scoped `pv.{pv_system_id}.sens_pv_production_active` may fill a missing inv value when every attached string is mapped. Island inverters are excluded. Incomplete maps fail loud (OpenEMS: falls back to `_sum/ProductionActivePower`). Curtailment uses forecast shares.

**EVCS** (`sens_evcs_active_power`)**:** charge power ≥ `0` (W) when charging; `0` when idle.

**ESS** (`sens_ess_power`; required per grid-tied house battery as `ess.{id}.sens_ess_power`, optional otherwise)**:** OpenEMS-aligned — `+` = **discharge**, `−` = **charge**. Adapters whose source uses the opposite convention (e.g. Victron: `+` = charge) must invert at the boundary. Loxone battery Merker already use `+` = discharge (no inversion).

**Reference power balance (normative):** all power signs are chosen so that every flow *into the house* is positive. Ignoring inverter losses:

```text
P_cons = P_PV + P_Grid + P_Bat
         (sens_power_consumers = plant_AC_PV + sens_grid_power_active + sens_ess_power)
```

`P_PV` is derived plant AC PV (Σ inv · η_inv), not a telemetry document field. Per-inverter values define `P_PV`; they never replace the balance identity.

| Term | Field / source | `+` | `−` |
|------|-------|-----|-----|
| `P_PV` | derived from `inv.*.sens_inv_power_pv` (· η_inv) | production | — (≥ 0) |
| `P_Grid` | `sens_grid_power_active` | import (Bezug) | export (Einspeisung) |
| `P_Bat` | `sens_ess_power` | discharge | charge |
| `P_cons` | `sens_power_consumers` | house load | — (≥ 0) |

Every adapter, derived value (`sens_power_consumers` when not mapped), and Live dict follows this convention; hub-native signs are normalized at the adapter boundary. Example: Huawei registers 37113 (grid, `+` = export) and 37765 (battery, `+` = charge) must both be negated.

**Hub unit conversion (registry):** static hub ↔ EHAL conversion lives in optional `loxone` / `openems` blocks on fields in `share/ehal/roles/*.json` (schema `device_roles.schema.json`). `factor` / `sign` always mean hub → EHAL; `ehal/field_registry.py` exposes `apply_loxone_read` / `apply_loxone_write` (and OpenEMS equivalents). Writes clamp in EHAL space then invert; `omit_if` / `read_required` are read-only. The per-field `required` in `ehal_fields[]` is mapping completeness. HA keeps runtime unit factors in `integrations/ha_units.py` (entity `unit_of_measurement`).

**House load** (`sens_power_consumers`, optional)**:** a mapped hub channel / binding is preferred; otherwise the value is derived from the grid/PV/ESS balance.

## Telemetry-API (schema_version 4)


| Field                         | Required | Unit   | Notes                                                                                                      |
| ----------------------------- | -------- | ------ | ---------------------------------------------------------------------------------------------------------- |
| `sens_grid_power_active`      | yes      | W      | PCC active power; sign as above                                                                            |
| `pv.{id}.sens_pv_production_active` | no | W | ≥ 0; optional per-PV-system DC power. Entity-scoped binding / push key only; **not** a property of the telemetry document |
| `ess.{id}.sens_ess_soc`       | Live yes | %      | Home battery SoC; **not** on the plant telemetry document (entity-scoped binding / push only)              |
| `sens_ess_power`              | no*      | W      | *Required as `ess.{id}.sens_ess_power` for every grid-tied house battery (plant value is derived from it); sign as above |
| `sens_evcs_active_power`      | no       | W      | ≥ 0 when present                                                                                           |
| `sens_power_consumers`        | no       | W      | House load; mapped binding or derive                                                                       |
| `sens_evcs_connected`         | no       | bool   | EV plugged in                                                                                              |
| `sens_evcs_soc_act`           | no       | %      | Vehicle SoC                                                                                                |
| `ev.{id}.sens_ev_connected`   | no       | bool   | The car itself reports it is plugged in (vehicle integration); plug match of the dynamic wallbox assignment. Binding / push key only |
| `ev.{id}.sens_ev_charge_power` | no      | W      | ≥ 0; charge power reported by the car; test charge of the dynamic wallbox assignment. Binding / push key only |
| `get_evcs_nominal_current`    | no       | A      | Nominal / max current                                                                                      |
| `sens_evcs_bat_capacity`      | no       | kWh    | EV battery capacity                                                                                        |
| `get_evcs_ready_by_time`      | no       | string | Ready-by deadline (Loxone: text of the AlarmClock output (Tna) through the push inbox, or a number) |
| `get_evcs_limit_soc`          | no       | %      | Charge limit SoC                                                                                           |
| `get_evcs_soc_min_immediate`  | no       | %      | ASAP min SoC floor; ≤0 or absent = inactive; clamped to limit SoC                                          |
| `get_grid_export_power_limit` | no       | W      | Optional inbound max export from grid/HEMS (magnitude; negative or ≥ 1 000 000 = no cap)           |
| `get_ess_soc_min`             | no       | %      | Optional discharge cut-off SoC (device config; MILP when `limits_from_live`)                                |
| `get_ess_soc_max`             | no       | %      | Optional charge cut-off SoC (device config; MILP when `limits_from_live`)                                   |
| `get_ess_max_charge_power`    | no       | W      | Optional device max charge power magnitude                                                                 |
| `get_ess_max_discharge_power` | no       | W      | Optional device max discharge power magnitude                                                              |
| `inv.{id}.sens_inv_power_ac`  | no       | W      | Per inverter; `+` = feeds the AC bus                                                                       |
| `inv.{id}.sens_inv_power_pv`  | yes*     | W      | ≥ 0; *required binding when the inverter has attached PV systems; plant AC PV is derived from these values |
| `inv.{id}.get_inv_max_ac_power` | no     | W      | Device AC rating, magnitude                                                                                |
| `inv.{id}.get_inv_max_pv_power` | no     | W      | DC/MPPT limit, magnitude                                                                                   |


### `get_ess_*` limits: device capability only, never an Earnie setpoint

With `limits_from_live`, the planner uses `min(house config, get_ess_max_*)` for charge/discharge power and the tighter of the two SoC limits. These reads must carry a **static device capability** (rating, installed modules, at most BMS derating). They must **never** carry a value that Earnie writes itself: not a `set_ess_*_power_limit` echo, not a Loxone Merker fed from Earnie's own output, and not an HA `number` entity that is also bound as a setpoint. Vendor settings that Earnie or a HEMS writes (Huawei LUNA 47075/47077 "Maximum charging/discharging power") are out for the same reason. Use the read-only capability registers instead (Huawei LUNA **37046** / **37048**).

Earnie checks this for the primary battery: when `get_ess_max_charge_power` / `get_ess_max_discharge_power` equals the limit Earnie wrote in the previous cycle for at least 4 cycles in a row and followed at least one change, it logs a warning and the live monitor shows it (`ess_limit_echo` in the run state). The plan is not changed.

**Lesson learned (2026-11-09, own house):** `get_ess_max_discharge_power` was wired to Earnie's own discharge limit. Entladesperre writes `set_ess_discharge_power_limit = 0`, the next cycle read 0 back, the control MILP got `max_discharge_power_kw = 0` for the whole horizon, and it chose Entladesperre again. The battery stayed locked at 69 % from 16:15 to 18:00 through the evening feed-in peak while the house drew from the grid at around 80 ct/kWh. The chart hid it: the display solve uses the house config limits and kept showing "Zwangsentladen" one slot ahead, while slot 0 showed the sent Entladesperre. Diagnosis hint: if `start_state.ess_limits` in the recorder shows a 0 kW cap and the live-read state is "0 (gehalten)", check the binding before the planner. Rewiring the reads to 37046/37048 released the lock in the next cycle.

Machine schema: [share/ehal/telemetry.schema.json](../../share/ehal/telemetry.schema.json).

## Setpoint-API (schema_version 4)

Setpoints are **math limits / forced power / modes**, not a full inner-loop controller. Realtime enforcement stays in the subsystem (OpenEMS / HA / inverter).

**Design C1:** force lives in `set_ess_active_power`; charge/discharge fields are **true caps**. OpenEMS uses active power + limits and **ignores** `set_ess_mode`.

**Sticky backends (hub/entity holds):** sticky hubs keep the **last written value**. Omitting `set_ess_active_power` on the wire does **not** clear a stale setpoint. Earnie therefore **always writes** `set_ess_mode` **on every ESS cycle**. **Automatik / inverter free =** `set_ess_mode = 0` — Config must treat mode 0 as “ignore Sollleistung / release force,” even if a sticky channel (Loxone example: `Earnie_Batterie_Sollleistung`) still holds an old number. Do **not** infer Automatik from absent/`null` active power alone on sticky paths. **Home Assistant:** with `batteries[].control = full` Earnie also publishes `set_ess_active_power = 0` on Automatik / Entladesperre (when the signal is activated), so a forced value in the sticky HA `number` is released (the `ha_ess_force` Huawei automation stops the forced charge at `|power| < 1`); a device where `0` means "hold at 0 W" needs its own mapping of `set_ess_mode`.


| Field                           | Required in doc | Unit          | Notes                                                                                                                                                                                           |
| ------------------------------- | --------------- | ------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `set_ess_active_power`          | no*             | W             | Forced ESS power (`+` discharge, `−` charge); **omit** on Automatik (OpenEMS: no Equals)                                                                                                        |
| `set_ess_charge_power_limit`    | no*             | W             | Max charge power (magnitude ≥ 0)                                                                                                                                                                |
| `set_ess_discharge_power_limit` | no*             | W             | Max discharge power (magnitude ≥ 0)                                                                                                                                                             |
| `set_ess_mode`                  | no*             | string/number | Sticky-backend control; **0 = Automatik**; battery only (export caps via `set_grid_export_power_limit`); OpenEMS ignores. Required binding (`ess.{id}.set_ess_mode`) on Loxone with `batteries[].control = full` (`ehal/required_signals.py`); HA / OpenEMS: optional. `status.json` carries the plant-flat `set_ess_mode` only when a battery binds it |
| `set_ess_target_soc`            | no              | %             | Optional target SoC (0–100), written every cycle when the battery maps it: Entladesperre = current SoC, forced charge/discharge = planned SoC at slot end moved by a buffer (1 % reporting step + 25 % of the slot's planned SoC change at the target power; down for discharge, up for charge; clamped to `min_soc` / `max_soc`), Automatik = 99. The buffer exists because a Huawei reports whole-percent SoC and would end the forced mode early. For hubs that end a forced mode at the target (Huawei via Loxone). OpenEMS ignores. |
| `set_ess_min_soc`               | no              | %             | Optional device minimum SoC (discharge cutoff, 0–100, one decimal), e.g. Huawei register 47082. When the primary house battery maps it (Loxone, HA; OpenEMS has no channel), it holds the virtual reserve floor instead of Entladesperre and the Automatik discharge cap: `min_soc` + the reserves' share (full reserve = its target, running appliance = 0, after the run = what the SoC reading still holds, until the refill is done), rounded up to 0.1 %. Stored in the device's flash: written only on a change (reserve state change ≥ 0.1 %, other drift ≥ 0.5 %), at most `plant.ess_min_soc_max_writes_per_day` (default 6) attempts per local day, at startup only when it differs from the last written value, never by the HA fail-safe. At the cap: no write, one warning per day, the plan uses the value the device holds. A hold at the device floor is sent as Automatik so the inverter can sleep. With the field mapped, `get_ess_soc_min` is a read-back only, not a limit: a value that differs by > 0.1 % is planned with at once (Entladesperre / discharge cap hold the rest), a warning when it still differs 20 min after the write. State: `runtime/ess_min_soc_state.json`. Design: `docs/dev/ess-min-soc-reserve-hold.md`. |
| `set_ess_source_select`         | no*             | enum 0\|1     | Route locally-attached loads: **0 = grid** pass-through (charge allowed), **1 = battery-only** island. Wire as entity-scoped `ess.{id}.set_ess_source_select` on physical powerstation `standby_backup` only; omit for house ESS / plant. OpenEMS unused. |
| `set_grid_export_power_limit`   | no*             | W             | Max grid export, non-negative magnitude (like ESS limits); `0` = no export; unconstrained = plant maximum (per grid-tied inverter; fallback 1 000 000 W) |
| `inv.{id}.set_inv_ac_power_limit` | no*           | W             | Max AC output of this inverter (magnitude ≥ 0). Curtailment tool: Live writes when plant `p_pv_curtail[t0] > 0` (proportional to inverter PV forecast); otherwise sticky release to rating. OpenEMS: see alignment table. |
| `set_evcs_max_current`          | no*             | A             | EV charge current setpoint / max current                                                                                                                                                        |
| `set_evcs_mode`                 | no*             | enum          | `off` \| `pv` \| `now`                                                                                                                                                                          |


A setpoint document must include **at least one** of these fields (plus envelope). Partial updates are allowed; omitted fields mean “leave unchanged” at the adapter (except Automatik → omit `set_ess_active_power` so Equals is not forced; sticky backends still rely on **mode = 0**).

Machine schema: [share/ehal/setpoint.schema.json](../../share/ehal/setpoint.schema.json).

## Battery controllability (`batteries[].control`)

Installation property in `components.json` (default `full`). Drives MILP constraints, mode derivation, and whether ESS setpoints are written — independent of the live adapter, so simulation / backtesting / scenario comparison stay consistent.


| `control`     | MILP                                                                                   | Modes / writes                            |
| ------------- | -------------------------------------------------------------------------------------- | ----------------------------------------- |
| `full`        | Bidirectional (grid charge + battery export allowed)                                   | Zwangsladen / Zwangsentladen when planned |
| `limits_only` | Charge ≤ PV, discharge ≤ load; no charge while importing, no discharge while exporting | Automatik / Entladesperre only (limits)   |
| `read_only`   | Self-consumption coupling (residual split)                                             | No ESS setpoints                          |


**Capability cross-check:** EHAL-Com / Live warn when `control` asks for more than bound functions allow (`ess_limits` / `ess_active`).

## Inverter topology (`inverters[]`)

An inverter is a first-class device in `components.json` → `inverters[]`. PV systems and batteries point to it via `inverter_id`. Built-in inverters (EcoFlow, Balkonkraftwerk storage) are normal inverters with `owned_by: <battery_id>` — no special case on the wire.

**Entity fields:** `id`, `label`, `type` (`hybrid` | `pv_string` | `battery`), `max_ac_power_kw`, `max_pv_input_kw`, `max_ac_charge_kw`, `efficiency`, `control` (`full` | `limits_only` | `read_only`), `ac_connection` (`grid_tied` | `island`), `owned_by`, `ehal_bindings`.

**References:** `pv_systems[].inverter_id`, `batteries[].inverter_id` (n:1). Scenario selects `pv_system_ids[]` / `battery_ids[]`; inverters in play follow from them.


| `type` | PV | Battery | Limits |
| --- | --- | --- | --- |
| `hybrid` | DC side | DC side | `pv + discharge ≤ max_ac`; PV ≤ `max_pv_input` |
| `pv_string` | yes | — | PV ≤ `max_ac` |
| `battery` | — | AC-coupled | charge/discharge ≤ `max_ac` |


`ac_connection`: **bus participation, not grid connectivity.** `grid_tied` = AC side on the house bus; `island` = AC side feeds only attached loads (not the house AC bus), its PV is not part of the house balance, battery never runs in Automatik. An `island` inverter may still have a grid-fed AC input as a one-way load (typical powerstation); that is not “off the grid”.

Built-in inverters (`owned_by`): lifecycle/UI flag only; created and deleted with the battery. Virtual powerstations have no inverter (carve-out of the house battery).

`control` per inverter gates `set_inv_ac_power_limit` the same way `batteries[].control` gates ESS writes; EHAL-Com warns when `control` asks for more than bound functions allow.

A battery attached to an inverter with `type: pv_string` is **rejected** (schema / topology validation).

## Plant topology (Topology P1–P2)

Decision record: [`docs/dev/done/Plant-Topology-Conclusion.md`](../dev/done/Plant-Topology-Conclusion.md). Earnie balances at exactly one **root balance node** = one tariff boundary. The root meter is `grid.meter.*` on `plant.ehal_bindings`; there are no sub-nodes.

**Model (condensed M1–M9):**

| Id | Rule |
| --- | --- |
| M1 | One root = one tariff boundary; user asserts it (`plant.grid_meter`) |
| M2 | A balance node = one upstream connection + n branches; a meter is a measurement on a connection |
| M3 | Scope and control are modelled, copper is not (documented v1 limits for series/pass-through) |
| M4 | Sub-nodes are attribution only; devices behind them stay in the root MILP (P5) |
| M5 | Read per device, control per actuator; generator side of the root must be covered (P2) |
| M6 | At most one active closed-loop **grid** regulator per node (`regulates_on`, not `control`) |
| M7 | A second billing meter is a second economic node — non-goal in v1 (`single_tariff`) |
| M8 | Island / standby stay as today (`ac_connection: island` = bus participation, not “off-grid”) |
| M9 | No readable root → refuse (assertion) |

**Config (P1):**

- `plant.grid_meter`: `{ "at_house_connection": true, "single_tariff": true }` — both must be `true` on the **live path** (daemon + EHAL-Com). Absent or `false` → refuse. SE / backtesting may omit.
- `batteries[].regulates_on`: `"grid"` \| `"none"`, **required** on `type: house` (no silent default). Powerstations must not carry the field. Meaning: which measurement the device’s **own** controller uses when Earnie does not force it. `control: read_only` does **not** mean “does not regulate.”
- Optional `inverters[].regulates_on` (absent ≡ `none`) for a dynamic feed-in limiter on the root meter.

Migration step `dm4.topology` (`python -m scripts.migrate_config`) sets `regulates_on: grid` on every house battery, seeds `plant.grid_meter` true/true, and prints the operator confirm wording. Loader rejects the old shape (fail-fast, no dual-read).

**Live-path validation only** (not SE / backtesting):

| Rule | Behaviour |
| --- | --- |
| (i) Root loops | Count of **grid-tied** house batteries with `regulates_on: grid` plus inverters with `regulates_on: grid` ≤ 1; else refuse (names P3/P4). Island packs are excluded from the count, and so are devices in `components.json` that the live scenario does not use. |
| (ii) Multi house-ESS | At most one grid-tied house battery in the live plan; second → refuse (no warn-and-exclude). |
| (iii) Single foreign loop | One `read_only` / `limits_only` house battery with `regulates_on: grid` is accepted (self-consumption pin). |

**Config / live balance (P2 — generator-side coverage):**

- Plant `sens_ess_power` := Σ over the grid-tied house batteries **of the Live scenario** of `ess.{id}.sens_ess_power` (Loxone, HA; without a resolved Live scenario: of all in `components.json`). A battery outside the Live scenario is not required; if it reports 50 W or more, one log warning says so, because its power then counts as house load. Missing binding/value for any eligible battery → fail loud. Battery-less plants omit ESS → `0`. The key `ess.{id}.sens_ess_power` is therefore a **required signal** for grid-tied house batteries: activated on Hauskonfigurator save, again when an inverter's `ac_connection` changes, and by the migration step `dm4.required_signal_activation` for existing packs.
- Plant AC PV is always derived as Σ grid-tied inv/pv · η_inv; incomplete `inv.*`/`pv.*` coverage fails loud (OpenEMS: falls back to `_sum/ProductionActivePower`).
- **Plausibility of pushed power (HA push; OpenEMS: plant `sens_ess_power` only, see § OpenEMS light alignment):** `inv.{id}.sens_inv_power_pv`, `pv.{id}.sens_pv_production_active` and `ess.{id}.sens_ess_power` are bounded by the configured hardware — 3 × the larger of the inverter's `max_pv_input_kw` / `max_ac_power_kw` / attached kWp, 3 × the PV system's kWp, 3 × the battery's max charge / discharge power. A value beyond the bound (typically kW pushed as W) fails the telemetry read loud (`Implausible value for …`), never clamped. Without a configured reference nothing is checked; grid power has no configured reference and is not checked.
- Derived load: `plant.balance_tolerance_pct` (default **5**) and `plant.balance_tolerance_w` (default **100**). Raw `PV + grid + ESS` below `−max(w, pct/100 · P_PV)` → telemetry error (not silent `0`); within tolerance → clamp to `0`.
- Live attribution uses required inverter `efficiency` (η_inv); no soft default.

**Accepted topologies:** (a)/(a′) one hybrid (+ read-only PV strings with coverage); (d)/(g)/(h) with documented limits; island / standby. **Rejected on live:** (b′) foreign self-consumption beside another loop, (c)/(c′) multi house-ESS / dual vendor loops, (e) no root assertion, (f) second tariff (`single_tariff: false`). Full table: Conclusion §2.

### HA vendor force: `plant.ha_ess_force`

When there is no `set_ess_active_power` entity (typical `huawei_solar`), configure:

```json
"plant": {
  "ha_ess_force": {
    "driver": "huawei_solar",
    "device_id": "<HA device registry id of the LUNA/battery>",
    "duration_min": 20
  }
}
```

With Elevate permissions enabled in [wlcrs/huawei_solar](https://github.com/wlcrs/huawei_solar), the generated HA YAML package (not the Earnie adapter — push-only) contains automations that react to the `set_ess_active_power` attribute of `sensor.earnie_ehal_status` (`status.json`): `huawei_solar.forcible_discharge` for > 0 W, `forcible_charge` for < 0 W (power W, `duration_min` minutes) and `stop_forcible_charge` for |P| < 1 W (Automatik / Entladesperre). A running force is renewed at least every half `duration_min` (at most 10 minutes apart) and after an HA start; without a published value the automations do nothing and the watchdog ends the force. Changing `ha_ess_force` therefore requires re-downloading the YAML package. Together with both limit entities this makes `ess_active` available so the plant can use `control: full`. HouseSim archetype `huawei_en` golden map stays limits-only; force is covered by adapter / mock-service tests.

### HA fail-safe values: `plant.ha_fail_safe_values`

Optional map of qualified `set_*` IDs to a value, for example `{"ess.house.set_ess_discharge_power_limit": 5000, "evcs.e_auto.set_evcs_mode": 1}`. Signals with a physical unit take a value in EHAL units (W, A); `set_evcs_mode` (0 off / 1 pv / 2 now) and `set_enable` (0 / 1) take their wire number, because no state is safe for every device. The watchdog automation of the generated HA YAML package writes them when `status.json` is unreachable; values with a unit are converted to the entity's `unit_of_measurement` at run time (an incompatible unit skips the value with a warning), the picked modes and flags are written as they are. A signal without a value is left alone. Only the active power may be negative. A value without a usable signal (not activated, neither a unit nor a picked mode or flag, or the active power with `ha_ess_force`) fails the package generation. Changing the values requires re-downloading the YAML package. Modes with one neutral state are set by the watchdog without a value: `set_ess_source_select` = 0 (grid), `set_sg_ready_state` = 2, `set_temperature_heat_storage_target` = 0, `set_temperature_room_offset` = 0, and `set_ess_mode` = the mode Earnie would publish for the battery's fail-safe values (0 Automatik without one; 1 for a negative active power or a discharge limit of 0; 2 for a positive active power). The modes are written before the values; if the value the mode was derived from is skipped for its unit, the mode goes back to 0. `set_ess_min_soc` and `set_ess_target_soc` keep their last value. The package header lists what the watchdog writes and which signals keep their last value.

## Capability-Flags (schema_version 4)


| Field                          | Required | Meaning                                                                   |
| ------------------------------ | -------- | ------------------------------------------------------------------------- |
| `supports_ess_write`           | yes      | ESS setpoints (active power and/or limits) can be written                 |
| `supports_evcs_current`        | yes      | `set_evcs_max_current` can be written                                     |
| `supports_ess_source_select`   | no       | `set_ess_source_select` can be written (standby_backup powerstation)      |
| `supports_inv_power_limit`     | no       | `set_inv_ac_power_limit` can be written (curtailment write loop)   |


`supports_ess_write` and `supports_evcs_current` remain required; `supports_ess_source_select` and `supports_inv_power_limit` may be omitted (treated as false).

Machine schema: [share/ehal/capabilities.schema.json](../../share/ehal/capabilities.schema.json).

## Update interval and stale behavior


| Topic                                      | Freeze                                                                                                           |
| ------------------------------------------ | ---------------------------------------------------------------------------------------------------------------- |
| Minimum telemetry cadence toward Core      | **60 s**                                                                                                         |
| Faster internal polling                    | Allowed inside the adapter                                                                                       |
| Stale samples                              | Core must tolerate unchanged values until the next sample; adapters should still refresh `ts` when re-publishing |
| Missing **optional** telemetry             | Omit field or set `null` per schema (`sens_ess_power`, `sens_evcs_*`, …)                                         |
| Missing primary `ess.{id}.sens_ess_soc` (Live) | Abort the Live run (house SoC is entity-scoped only; no plant-flat alias)                                     |
| Missing required power telemetry           | Do not invent zeros; surface error / skip overlay as documented by the Live path                                 |




## Write failures and degrade

On failed setpoint writes (OEM locks, read-only REST, missing HA write entities):

1. Catch the error; **do not crash** the optimizer.
2. Log with enough context for support (adapter_id, field, hub status/message).
3. **Keep the capability flags** as the configuration defines them: a failed write never flips `supports_ess_write` / `supports_evcs_current` and never disables a charger. Adapters are cached for the daemon's lifetime, so a flip would turn one transient failure (e.g. a POST timeout) into a silent skip until restart.
4. Emit **Write-Error-Telemetry** (see below) on **every** failed cycle so UI can show a user hint.
5. Continue the cycle (a failed field does not block the other fields, e.g. the HA `set_ess_active_power = 0` release) and **retry** every field on the next cycle. A persistent failure (OEM lock, missing binding) therefore shows up as a write error and log warning each cycle, not as a quiet skip.



### Write-Error-Telemetry shape

Envelope fields plus:


| Field           | Type            | Required | Meaning                                     |
| --------------- | --------------- | -------- | ------------------------------------------- |
| `failed_fields` | array of string | yes      | EHAL setpoint field names that failed       |
| `message`       | string          | yes      | Human-readable summary (may be shown in UI) |
| `hub_status`    | string or null  | no       | Hub HTTP/RPC status or code if available    |
| `retryable`     | boolean         | yes      | Hint whether a later write may succeed      |


Machine schema: [share/ehal/write_error.schema.json](../../share/ehal/write_error.schema.json).

<a id="fehlertoleranz-m1-defaults"></a>

## Fault tolerance (M1 defaults)


| Situation                      | Behavior                                                                 |
| ------------------------------ | ------------------------------------------------------------------------ |
| Optional telemetry absent      | Omit / null; Core continues                                              |
| Primary `ess.{id}.sens_ess_soc` absent | Live abort                                                         |
| Setpoint write fails           | Log + Write-Error-Telemetry each cycle; retried next cycle; optimizer continues |
| Capability false from start    | Skip writes for that family; no repeated error spam beyond periodic hint |
| Schema validation fail         | Reject document; adapter must not pass invalid JSON to Core              |


Numeric hub-tolerance thresholds beyond the above are left to adapter implementation notes (OpenEMS / HA sections below).

## OpenEMS light alignment

Fields map to known OpenEMS Edge channels (semantic reference). Channel architecture, Compose, and lab write tests: [openems-lab-setup.md](../dev/openems-lab-setup.md).


| EHAL field                      | OpenEMS (prototype)                                                                                                                         |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| `sens_grid_power_active`        | `_sum/GridActivePower` (OpenEMS: `+` = buy-from-grid, `−` = sell-to-grid; same sign as EHAL, role `openems` block `sign: 1`)                |
| plant AC PV (derived, no field) | `_sum/ProductionActivePower` (already AC; converted with the `openems` block of `sens_pv_production_active` in the pv role, lower bound 0); used only when `inv.*.sens_inv_power_pv` does not cover every grid-tied inverter with PV (`integrations/ehal_live_pv.py`) |
| `ess.{id}.sens_ess_soc`         | `ess0/Soc` / `_sum/EssSoc` (primary; not on plant telemetry doc)                                                                              |
| `sens_ess_power`                | Hybrid inverter: `ess0/DcDischargePower` (battery alone; `ActivePower` there includes the PV). Otherwise (HTTP 404 for that channel) `ess0/ActivePower`, else `_sum/EssActivePower` (OpenEMS sign = EHAL sign, role `openems` block `sign: 1`); bounded by 3 × the summed max charge / discharge power of the grid-tied house batteries, a larger value fails the read (`Implausible value for sens_ess_power`) |
| `sens_evcs_active_power`        | Per charger component `ActivePower` (else `ChargePower`), summed over all chargers; role `openems` block `clamp_min: 0`. When one charger reports no value, the plant total is omitted (warning in the log), never counted as 0 W |
| `set_ess_active_power`          | e.g. `SetActivePowerEquals` (signed W; omit on Automatik)                                                                                   |
| `set_ess_charge_power_limit`    | e.g. `SetActivePowerGreaterOrEquals` (adapter maps magnitude)                                                                               |
| `set_ess_discharge_power_limit` | e.g. `SetActivePowerLessOrEquals`                                                                                                           |
| `set_ess_mode`                  | *(ignored by OpenEMS)*                                                                                                                      |
| `set_ess_target_soc`            | *(no channel; reported as unconfigured — no trace row, one warning per adapter)* |
| `set_ess_min_soc`               | *(no channel; reported as unconfigured — the reserve is held with Entladesperre / discharge cap as without the field)* |
| `set_grid_export_power_limit`   | *(no channel wired; reported as **skipped** — trace row "Übersprungen: kein OpenEMS-Kanal …" via `last_skipped_messages()`, one warning per adapter. The feed-in cap is **not enforced** on OpenEMS plants.)* |
| `get_ess_soc_min` / `get_ess_soc_max` / `get_ess_max_charge_power` / `get_ess_max_discharge_power` | *(optional; omit when no Edge channel — Core uses HK fallback)* |
| `set_evcs_max_current`          | EVCS Max Current                                                                                                                            |
| `sens_absent_mode`              | Optional side-channel: `plant.ehal_bindings.sens_absent_mode` = `componentId/ChannelId` (no fixed Edge default; not in core telemetry wire) |
| `sens_inv_power_ac`             | ESS `ess0/ActivePower` (hybrid) / meter `…/ActivePower` (prototype; verify before freezing) |
| `sens_inv_power_pv`             | `charger0/ActualPower` (DC string on hybrid) / PV-inverter `…/ActivePower` |
| `get_inv_max_ac_power`          | `ess0/MaxApparentPower` |
| `get_inv_max_pv_power`          | *(optional / absent)* |
| `set_inv_ac_power_limit`        | PV-inverter `…/ActivePowerLimit` (where available); else unused |




### Consumer device classes


| Class            | When                                                                                                                                                                                                                                                                                                                                                           |
| ---------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Heatpump         | Not on the core EHAL plant wire; stub role (`share/ehal/roles/heatpump.json`) + Loxone recipe (`share/loxone/recipes/heatpump.json`); VO file `VO_Earnie_Waermepumpe.xml` from the Signalliste export (consumer `waermepumpe`). Live: `thermal_annual` consumer `ehal_bindings` as `heatpump.{Kennung}.*` activation keys plus `sens_temperature_heat_storage` / `sens_temperature_heat_storage_low`. Level 3 feedback (HeatControl P1, list in `ehal/heat_fields.py`): twelve optional read fields on the same consumer, exchanged as `heatpump.{Kennung}.<field>`. Function `heat_storage_band` (`ehal/functions.py`): with `get_temperature_heat_storage_setpoint` and `get_temperature_heat_storage_tolerance` both mapped, Live plans with the backend's band; one of the two alone leaves the configured band in place; both mapped but a value missing in a cycle also plans with the configured band, with a warning and `band_source = config_no_value`. The heat kinds are stored bare on the consumer (the signal list writes the same key; `dm6.consumer_bare_bindings` merges packs with both spellings). The other fields are recorded only |
| Heating rod      | Part of a `thermal_annual` consumer, Kennung `{consumer_id}_heating_rod`. Fields `heatpump.{Kennung}.set_enable`, `.sens_power_act`, `.sens_consumer_active`, stored in `consumers[].heating_rod_ehal_bindings`, deliberately not in `ehal_bindings` (every reader there would take them for the heat source's own). Never required: Live plans the rod only with `set_enable`, a power or run-state read and the store temperature of the consumer. No Earnie-side fail-safe: a set release stays until Earnie writes again, the smart home owns over-temperature and outage behaviour; on HA the user may pick a `set_enable` value for the package's watchdog (`plant.ha_fail_safe_values`) |
| Generic consumer | Flex fields mapped via `consumers[].ehal_bindings` as **`consumer.{Kennung}.*`** (same as Live/VO), incl. **`sens_consumer_active`**. Stored `flex.{slug}.*` keys are rekeyed by migration step `dm4.consumer_flex_bindings`. Stub role + recipe; VO Merker `Earnie_Verbraucher_<Slug>_Aktiv`                                                                                                                                                                                    |




## Device roles and hardware profiles

**Mapping aids / contribution seeds**, not a new Live I/O path.


| Artifact                | Path                                                                                                                 | Purpose                                                                              |
| ----------------------- | -------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| Device-role schema      | [share/ehal/device_roles.schema.json](../../share/ehal/device_roles.schema.json)                                   | Groups EHAL fields by role; optional per-field `loxone` / `openems` conversion blocks |
| Field registry          | [ehal/field_registry.py](../../ehal/field_registry.py)                                                             | Loads hub blocks; `apply_loxone_read` / `apply_loxone_write` (+ OpenEMS apply)       |
| Role instances          | [share/ehal/roles/](../../share/ehal/roles)                                                                       | One JSON per `role_id`                                                               |
| Hardware-profile schema | [share/hardware_profiles/hardware_profile.schema.json](../../share/hardware_profiles/hardware_profile.schema.json) | SunSpec / proprietary Modbus outline → EHAL bindings                                 |
| Outline examples        | [share/hardware_profiles/examples/](../../share/hardware_profiles/examples)                                       | `sunspec_inverter_ess.outline.json`, `huawei_via_loxone.outline.json`                |
| Loxone recipes          | [share/loxone/recipes/](../../share/loxone/recipes)                                                               | JSON Merker / Baustein tips → `ehal_bindings` (no `.loxone` binary)                  |
| Python loader           | [ehal/profiles.py](../../ehal/profiles.py)                                                                         | `list_*` / `load_*` + `role_field_labels` / `group_fields_by_role`              |


**Rules:** Stub roles carry `status: stub`, their fields `kind: stub`. Consumer fields are stored as `consumer|heatpump|pool.{slug}.*` in `consumers[].ehal_bindings`, plant fields in `plant.ehal_bindings`; all ESS including Quellenwahl in `batteries[].ehal_bindings` as `ess.{slug}.*` (`set_ess_source_select` only on physical `standby_backup`). Optional inverter role: `inv.{id}.*` on `inverters[].ehal_bindings` (`share/ehal/roles/inverter.json`; same entity-scoped idea as ESS). Wire includes `set_ess_mode`, EV `sens_*` / `set_evcs_*` / `get_*`, and optional `sens_power_consumers`.

## Out of scope (this freeze)

- MQTT / Matter as first-class hubs
- HA WebSocket state subscription / direct evcc REST adapter (HA is push-only)
- ARP scan / profile upload. Modbus/SunSpec **outline** schemas under `share/hardware_profiles/` — not a runtime Modbus client.
- Live curtailment weights from measured inv PV (curtailment uses forecast shares).



## Implementation notes — OpenEMS

- Adapter: `integrations/openems_adapter.py` (REST only). Live façade: `integrations/ehal_live.py`.
- Compose lab: `docker/compose/openems-lab.yml`. Config snippet: `share/config/ehal.openems.snippet.json`. Step-by-step: [openems-lab-setup.md](../dev/openems-lab-setup.md).
- Cadence: Core expects ≥ 60 s telemetry refresh; adapter may poll faster.
- **Setpoint repeat:** the Edge controller `Controller.Api.Rest.ReadWrite` drops a written value after `apiTimeout` (default 60 s), Earnie plans every 15 min. The signal thread therefore sends the accepted values again every 30 s (`OpenemsAdapter.refresh_setpoints`, hold in `integrations/openems_setpoint_hold.py`; ESS, EVCS and inverter limits). `apiTimeout` must stay above 30 s. The repeat stops when Earnie stops, in Silent mode, while a setup gate holds the daemon, or when no cycle renewed the value for 20 min; OpenEMS then controls on its own. A value the cycle no longer writes (battery now read-only, binding removed) is withdrawn at the end of that cycle, the current of a wallbox as soon as its dynamic car leaves; a running test charge keeps its current. Automatik withdraws a held active power at once with `{"value": null}`, because an old `SetActivePowerEquals` wins over new limits.
- EVCS: EHAL `set_evcs_max_current` (A) → OpenEMS `<component>/<channel>` (W) with the pair's voltage and phases. The address is per wallbox: binding `set_evcs_max_current` = `<component>/SetChargePowerLimit` (e.g. `evcs0/SetChargePowerLimit`); a wallbox without it is not written. Telemetry `sens_evcs_active_power` is the sum of the wallbox components' `ActivePower` (fallback `ChargePower`). Migration step `dm6.wallboxes` moves a plant-wide `ehal.openems.evcs_component` onto the wallbox.
- Optional absent / holiday: set `plant.ehal_bindings.sens_absent_mode` to `componentId/ChannelId` (read via `read_channel`).
- Optional inverter: bindings on `inverters[].ehal_bindings` as `inv.{id}.*` (capability `supports_inv_power_limit` reported false until mapped; curtailment write when mapped + `control=full`).
- Southbound silent gate: reuse `silent_mode` (`local_settings.json`) for OpenEMS writes as well.
- ESS fields without an OpenEMS channel are never reported as written: `set_grid_export_power_limit` → `last_skipped_fields()` (Live trace "Übersprungen" with the OpenEMS reason from `last_skipped_messages()`; other adapters keep the generic "Mapping unvollständig" text), `set_ess_target_soc` and `set_ess_min_soc` → `last_unconfigured_fields()` (no row); each logs one warning per adapter instance. `set_ess_mode` stays silently ignored (Design C1).
- Write failures → `runtime/ehal_write_error.json` + UI banner on EHAL-Com / Daemon page.



## Implementation notes — Home Assistant + evcc

### Transport (push-only)

Home Assistant uses the **same Earnie↔SB HTTP contract as Loxone**. There is **no** `ehal.ha.transport` key and **no** REST pull of `/api/states` for live telemetry.

| Direction | Live I/O |
| --------- | -------- |
| **Read (HA → Earnie)** | HA automations / `rest_command` push activated telemetry to `GET /ehal/telemetry/<qualified-EHAL-id>/<value>` (token, inbox freshness, zero rule, last-known — same as Loxone). |
| **Write (Earnie → HA)** | HA polls `GET /ehal/status.json` (canonical; `/ehal/loxone/status.json` kept as alias) for setpoints under qualified keys; payload includes `heartbeat_earnie`. Only setpoints Earnie really published are served, in EHAL units (W, A): no placeholders before the first write and no planned values in Silent mode (after the switch to Silent the released setpoints stay for about a minute, then only the heartbeat). A missing key means "no setpoint", the generated automations then write nothing. |
| **Listener** | `integrations/ehal_request_http.py` on `system.ehal_http_port` (default **8541**). |
| **Token** | Optional `EARNIE_PUSH_TOKEN` (alias `EARNIE_PILOT_PUSH_TOKEN`): when set, required via header `X-Earnie-Token`, `/t/<token>/…`, or `?t=`; when unset, open LAN push (same as Loxone). |
| **Cadence** | Every read signal at least every `EARNIE_PUSH_REPEAT_S` (alias `EARNIE_PILOT_PUSH_REPEAT_S`; default **10 s**). Silent power while the heartbeat link is fresh → assumed **0** (`STATE_ZERO_ASSUMED_SILENT`); **energy counters are never assumed 0**. See [Loxone Signals — push cadence](loxone-signals.md#push-cadence-sb-neutral). |
| **Migration** | Leftover `ehal.ha.transport` is removed by `dm4.ha_pull_removal`; a leftover key afterwards fails loud with a migration hint. Stored HA `entity_id` values are discarded (activation keys kept). `dm4.ha_sign` asks whether a leftover `ehal.ha.sign` is kept or removed (the carrier YAML converts units, not signs); Live-Lesen shows pushed values after `sign`. |

Adapter: `integrations/ha_adapter.py` (push inbox + `status.json` only). Carrier YAML: `integrations/ha_carrier_yaml.py` / `python -m scripts.ha_carrier_yaml_gen` / EHAL-Com download.

### Units on the HA telemetry wire

Values in the telemetry URL path must already be in **canonical EHAL units** (§ Units table): active power **W**, energy **kWh**, SoC/fills **%**, EVCS current **A**, etc. Earnie does not receive HA `unit_of_measurement` on push — the **HA carrier** (generated Jinja) converts native entity units before calling `/ehal/telemetry/…` (W/kW/MW → W, Wh/kWh/MWh → kWh, %, A; unknown unit → no push + HA log). This covers the consumer power `sens_power_act` and the counters `sens_energy_total` / `sens_ess_energy_charge` / `_discharge` too; a package generated before they had a unit pushes the entity's number as it is and must be generated again. Setpoints in `status.json` use the same EHAL numeric units as Loxone (e.g. ESS limits in **W**).

### Config and binding UI

- Config: `ehal.backend=ha`; optional `sign` / `boolean_invert` under `ehal.ha` in `config.json`. Snippet: `share/config/ehal.ha.snippet.json` (no `transport`). No HA URL / token is needed: HA is push-only and Earnie never calls the HA API. `EHAL_HA_*` entries in `config/.env` are ignored.
- Bindings: `plant.ehal_bindings` / `batteries[].ehal_bindings` / `consumers[].ehal_bindings` / `inverters[].ehal_bindings` — **activation keys only** (empty values). Required keys are activated on Hauskonfigurator save (`dm4.required_signal_activation` for existing packs). Earnie stores **no** HA `entity_id`.
- Contract UI: EHAL-Com **Signalliste** (all backends) + **HA YAML-Paket** download (`ENTITY_*` placeholders, periodic `time_pattern` push, heartbeat, `status.json` REST sensor, setpoint automations including `ha_ess_force`). No HA entity-mapping chapter on EHAL-Com.
- Live aggregation (`aggregate_ha_entities`): activated keys → push-read / setpoint qualified IDs (plant grid/PV/export, battery `ess.{slug}.*`, inverter `inv.{id}.*`, EV/flex, optional energy counters).
- Compose lab: `docker/compose/ha-lab.yml`. Setup: [ha-lab-setup.md](../dev/ha-lab-setup.md). German overview: [../einrichtung/ha-evcc.md](../einrichtung/ha-evcc.md).
- Optimizer exclusivity + Modbus: `ha-evcc.md`. Same Live façade / write-error path as OpenEMS (`is_ehal_network_backend()`).



## Implementation notes — Loxone

- Adapter: `integrations/loxone_adapter.py` (HTTP markers via `loxone_client`). Live façade: `integrations/ehal_live.py` (`get_adapter()` includes Loxone).
- Default config: missing/`none`/`loxone` → `EHAL_BACKEND=loxone`, `adapter_id` default `loxone-home`. Entity-scoped keys on `plant` / `consumers[]` / `batteries[].ehal_bindings` / `inverters[].ehal_bindings` are activation flags (empty Merker values). Non-empty `config.loxone_blocks` is rejected (run `python -m scripts.migrate_ehal_bindings`).
- Telemetry: kW markers → W via the role `loxone` blocks (`ehal/field_registry.py`); Loxone battery **+discharge** → EHAL `sens_ess_power` **+discharge** (no inversion); grid pass-through as EHAL `+` import; field names §C (`sens_*`). Optional inverter Merker: recipe `share/loxone/recipes/inverter.json`. Helper: `qualified_inverter_id()`.
- Capabilities: `supports_ess_write` when charge/discharge markers exist; `supports_evcs_current` when EV current write path works; `supports_inv_power_limit` when `inv.{id}.set_inv_ac_power_limit` is mapped (Live curtailment write loop).
- Live writes: ESS limits / `set_ess_mode` via primary-battery entity-scoped `ess.{id}.*`; EV current+mode / flex enable via `status.json` qualified IDs; binding keys activate (Merker value optional).



## Implementation notes — Loxone one-click mapping

- Onboarding helper **inside** the Loxone-EHAL path — not a live I/O replacement.
- Structure scan (`integrations/loxone_structure.py`): supports **compare-all** (LoxAPP3 + candidate presence against LoxAPP3, source id `http_probe`, + optional **MCP 17.1**) for lab/compare. MCP helpers stay in `integrations/` (not used by the UI).
- **EHAL-Com UI:** there is no per-signal Merker mapping UI; bindings come from the Loxone-Import (Smarthome-Backend) and the Signalliste. MCP URL input, Ollama button, Quellenvergleich, and source picker are not in the shipping UI.
- **Greenfield presence probe:** `integrations/loxone_greenfield_import.probe_marker_names` classifies known `greenfield_device_map.json` names against LoxAPP3 control names (no Merker HTTP). EFM meters still need LoxAPP3.
- Contract UI on EHAL-Com: **Signalliste** for all backends (qualified IDs, Pflicht/optional/aktiviert, match status; Loxone VO/VI export; HA YAML package). Activation keys live on `plant` / `consumers[].ehal_bindings` / `batteries[].ehal_bindings` / `inverters[].ehal_bindings` (`components.json` for ESS and inverters).
- Optional LLM (code retained, **not** exposed in UI): local **Ollama** HTTP (`/api/chat`, JSON). Not bundled in Earnie image / LoxBerry ZIP.
- EFM interpretation C (meter tree → Hausprofil consumers + optional flex power): research note [efm-auto-sync.md](../dev/done/efm-auto-sync.md); library `integrations/loxone_efm_meters.py` via greenfield `merge_efm` (Smarthome-Backend Loxone-Import).



## Implementation notes — device / hardware profiles

- Schemas + examples only for Live; adapters keep hardcoded maps.
- Role labels / grouping: `role_field_labels` / `group_fields_by_role` (`ehal/profiles.py`).
- Contribution entry: [CONTRIBUTING.md](../../CONTRIBUTING.md) §4.
