# EHAL — Earnie Hardware Access Layer (schema_version 4)

**Status:** current, `schema_version` 4.

This page is the contract for self-installers and for authors of hub adapters: field names, units, signs, value meanings, HTTP endpoints and config keys.

- SoC exists only as `ess.{id}.sens_ess_soc` (no plant-flat `sens_ess_soc`).
- Bindings are entity-scoped.
- The role `inverter` is optional and entity-scoped.

| Topic | Link |
| ----- | ---- |
| Canonical field names | [docs/ui/ehal-com.md](../ui/ehal-com.md) §B / §C |
| Schemas | [share/ehal/](../../share/ehal) |
| Lab setup (Compose, Earnie ↔ OpenEMS) | [openems-lab-setup.md](../entwicklung/openems-lab-setup.md) |
| Lab setup (Compose, Earnie ↔ HA + evcc) | [ha-lab-setup.md](../entwicklung/ha-lab-setup.md) |

## Purpose and naming

**EHAL** (Earnie Hardware Access Layer) is the only southbound contract between Earnie and hardware hubs. Wire format is normalized JSON: **Telemetry**, **Setpoints**, and **Capability-Flags**.

Earnie remains the sole strategic optimizer. Hubs provide I/O and device catalogs only. Adapters **translate**; they do not add their own surplus or spot-price strategies.

## Core contract

| Rule | Detail |
| ---- | ------ |
| Consumption | Earnie reads and writes **only** the EHAL documents described by these schemas |
| Hub isolation | No OpenEMS, Home Assistant, evcc, or Loxone types beyond the adapter |
| Adapter duty | Map hub channels/entities → EHAL; normalize signs and units inside the adapter |

### Transport

Network only (REST / WebSocket / JSON / MQTT). No linking or copying hub source into Earnie repos (Separate Works; keeps OpenEMS copyleft out of Earnie: Edge EPL-2.0, UI AGPL-3.0).

### Backends

| `ehal.backend` | Transport | Section |
| -------------- | --------- | ------- |
| `loxone` (default) | The Miniserver pushes telemetry by Virtual Outputs and polls `status.json` | [Loxone](#loxone) |
| `ha` | Home Assistant pushes telemetry and polls `status.json`; same HTTP contract as Loxone | [Home Assistant](#home-assistant) |
| `openems` | Earnie reads and writes the OpenEMS Edge REST API | [OpenEMS](#openems) |
| `mqtt` | The smarthome publishes telemetry on an MQTT broker; Earnie publishes setpoints and heartbeat there | [MQTT](#mqtt) |

### Bindings

Entity-scoped keys on `plant` / `consumers[]` / `batteries[]` / `inverters[]` (each in `ehal_bindings`) name the signals in use. For Loxone, Home Assistant and MQTT they are **activation flags** with empty values: Earnie stores no Merker name and no HA `entity_id`, and the signals are exchanged under their qualified IDs. For OpenEMS a binding value is a channel address `componentId/ChannelId`.

- ESS signals use `ess.{id}.*` on the battery; there is no plant-flat ESS alias.
- Inverter signals use `inv.{id}.*` on `inverters[].ehal_bindings`. When an inverter has attached PV systems, `sens_inv_power_pv` is required.
- Required signals are activated when the Hauskonfigurator saves. The **Signalliste** in EHAL-Com shows for every signal whether it is required, optional and activated.

## Qualified EHAL IDs

Exchange and display form of every signal: in the push address and as key in `status.json`.

| Form | Example | Notes |
| ---- | ------- | ----- |
| Plant bare | `sens_temperature_outside` | House-wide fields without a device Kennung; plant AC PV is derived from `inv.{id}.*`; optional per-PV-system power uses `pv.{id}.*` |
| Grid meter | `grid.meter.sens_grid_power_active` | First Kennung `meter`. The stored **plant** binding keeps the bare field name |
| Battery | `ess.<Kennung>.sens_ess_soc` | Entity-scoped binding key |
| Consumer by type | `consumer.<slug>.set_enable`, `heatpump.<slug>.*`, `pool.<slug>.*` (incl. `pool_filter`) | Storage and exchange; `flex.<slug>.*` is accepted when read |
| EV split | `evcs.<slug>.set_evcs_max_current`, `ev.<slug>.sens_evcs_soc_act` | Charger fields carry the **wallbox's** Kennung (`evcs.<Wallbox>.*`), vehicle fields the EV's (`ev.<EV>.*`). A wallbox has a fixed EV or is open to dynamic EVs. A wallbox created by the configuration migration has its EV's Kennung, so its IDs stay the same |
| Inverter | `inv.<Kennung>.*` | Entity-scoped on `inverters[].ehal_bindings` |
| Heartbeat (read) | `heartbeat_smarthome` | Link proof Hub→Earnie; not a field |
| Heartbeat (write) | `heartbeat_earnie` | Earnie→Hub Unix watchdog in `status.json` (MQTT: topic `<base>/heartbeat`); not a field |
| Request optimize | `request_optimize` | Receipt of the wake request (`POST /ehal/loxone/request_optimize`); not a field |

**No vehicle ID:** home wallboxes report none (IEC 61851 has no vehicle ID; RFID identifies a user, not a car). For a wallbox that is open to dynamic EVs, Earnie recognizes the car by `ev.<EV>.sens_ev_connected`, by `ev.<EV>.sens_ev_charge_power` during a test charge, or by the user's pick on the Monitor page.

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
| Heat feedback (`sens_temperature_heat_storage_top`, `sens_temperature_source`, `sens_temperature_dhw`, `sens_temperature_room`, `get_temperature_heat_storage_setpoint` / `_max`, `get_temperature_dhw_min`, `get_temperature_room_setpoint`) | **°C** | As above |
| `get_temperature_heat_storage_tolerance`                                                                                                           | **K**  | Band below the setpoint; `≥ 0`                                                        |
| `sens_heat_power`                                                                                                                                  | **W**  | Thermal power, `≥ 0`; Loxone kW via the role's `loxone` block                         |
| `sens_heat_power_solar` | **W** | Thermal power of the solar circuit, `≥ 0`; Loxone kW via the role's `loxone` block |
| `sens_heat_energy_solar` | **kWh** | Solar heat meter, cumulative, `≥ 0` |
| `sens_temperature_collector` | **°C** | Collector sensor; well above 100 °C possible at standstill |
| `sens_operating_mode` / `sens_sg_ready_state`                                                                                                      | —      | Enum `0`…`6` (off, space heating, hot water, defrost, locked, cooling, fault) / SG-Ready state `1`…`4` |
| `set_sg_ready_state` (`heatpump.<id>.set_sg_ready_state`) | — | SG-Ready state: `2` = normal, `3` = charge to setpoint + `heat_storage.boost_k`, `4` = forced charge at a negative buy price or with PV surplus that would be curtailed (only with COP points in the house profile). `1` is not sent. The backend falls back to `2` when `status.json` is stale |
| `set_temperature_heat_storage_target` (`heatpump.<id>.set_temperature_heat_storage_target`) | **°C** | Store charge target, read by the controller as its store setpoint; pass it on unchanged. Earnie has already subtracted the store band's tolerance, because the controller ends a charge at setpoint + tolerance. `0` = no target. The end of the charge is never above `get_temperature_heat_storage_max` when that value is mapped. The backend falls back to `0` when `status.json` is stale |
| `set_temperature_room_offset` (`heatpump.<id>.set_temperature_room_offset`) | **K** | Room offset, may be negative; stays inside the house's comfort band. The backend adds it to the room setpoints of the participating rooms. Used only together with `sens_temperature_room`. `0` = no shift. The backend falls back to `0` when `status.json` is stale |
| Duration (`get_filter_remaining_hours`, `get_filter_native_duration_hours`, …)                                                                     | **h**  | Hours; non-negative                                                                   |
| Modes / flags (`set_ess_mode`, `set_evcs_mode`, `sens_absent_mode`, `sens_evcs_connected`, …)                                                       | —      | Dimensionless (enums or `0`/`1`); no physical unit                                    |

**Export limit "unconstrained":** sticky backends always receive a number on `set_grid_export_power_limit`. When no cap applies, Earnie writes the plant's physical export maximum from the house configuration (grid-tied inverters only; `1 000 000` W when it is unknown).

**Grid** (`sens_grid_power_active`)**:** `+` = grid **import** (Bezug), `−` = **export** (Einspeisung). Adapters normalize hub-native signs before emit.

**PV:** `inv.{id}.sens_inv_power_pv` is the PV power on the DC side of the inverter, ≥ `0` (W). Plant AC PV is always derived from the grid-tied inverters and their configured `efficiency`; a bare plant `sens_pv_production_active` is **not** on the telemetry document. The optional `pv.{pv_system_id}.sens_pv_production_active` may fill a missing inverter value when every PV system attached to that inverter is mapped. Island inverters are excluded. An incomplete mapping is an error (OpenEMS: falls back to `_sum/ProductionActivePower`).

**EVCS** (`sens_evcs_active_power`)**:** charge power ≥ `0` (W) when charging; `0` when idle.

**ESS** (`sens_ess_power`; required per grid-tied house battery as `ess.{id}.sens_ess_power`, optional otherwise)**:** OpenEMS-aligned — `+` = **discharge**, `−` = **charge**. Adapters whose source uses the opposite convention (e.g. Victron: `+` = charge) must invert at the boundary. Loxone battery Merker already use `+` = discharge (no inversion).

**Reference power balance (normative):** all power signs are chosen so that every flow *into the house* is positive. Ignoring inverter losses:

```text
P_cons = P_PV + P_Grid + P_Bat
         (sens_power_consumers = plant_AC_PV + sens_grid_power_active + sens_ess_power)
```

| Term | Field / source | `+` | `−` |
|------|-------|-----|-----|
| `P_PV` | derived from `inv.*.sens_inv_power_pv` | production | — (≥ 0) |
| `P_Grid` | `sens_grid_power_active` | import (Bezug) | export (Einspeisung) |
| `P_Bat` | `sens_ess_power` | discharge | charge |
| `P_cons` | `sens_power_consumers` | house load | — (≥ 0) |

Every adapter follows this convention; hub-native signs are normalized at the adapter boundary. Example: Huawei registers 37113 (grid, `+` = export) and 37765 (battery, `+` = charge) must both be negated.

**Hub unit conversion:** the static conversion between hub and EHAL lives in optional `loxone` / `openems` blocks on the fields in `share/ehal/roles/*.json` (schema `device_roles.schema.json`). `factor` / `sign` always mean hub → EHAL; for writes the inverse applies, after the value was limited in EHAL units. `omit_if` / `read_required` apply to reads only. The per-field `required` in `ehal_fields[]` is mapping completeness. For Home Assistant the unit comes from the entity's `unit_of_measurement` at run time.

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
| `get_ess_soc_min`             | no       | %      | Optional discharge cut-off SoC (device config); limits the plan when `limits_from_live` is set              |
| `get_ess_soc_max`             | no       | %      | Optional charge cut-off SoC (device config); limits the plan when `limits_from_live` is set                 |
| `get_ess_max_charge_power`    | no       | W      | Optional device max charge power magnitude                                                                 |
| `get_ess_max_discharge_power` | no       | W      | Optional device max discharge power magnitude                                                              |
| `inv.{id}.sens_inv_power_ac`  | no       | W      | Per inverter; `+` = feeds the AC bus                                                                       |
| `inv.{id}.sens_inv_power_pv`  | yes*     | W      | ≥ 0; *required binding when the inverter has attached PV systems; plant AC PV is derived from these values |
| `inv.{id}.get_inv_max_ac_power` | no     | W      | Device AC rating, magnitude                                                                                |
| `inv.{id}.get_inv_max_pv_power` | no     | W      | DC/MPPT limit, magnitude                                                                                   |

### `get_ess_*` limits: device capability only, never an Earnie setpoint

With `limits_from_live`, Earnie plans with the tighter of the house configuration and these device values, for power and for SoC. The reads must carry a **static device capability** (rating, installed modules, at most BMS derating). They must **never** carry a value that Earnie writes itself: not a `set_ess_*_power_limit` echo, not a Loxone Merker fed from Earnie's own output, and not an HA `number` entity that is also bound as a setpoint. Vendor settings that Earnie or a HEMS writes (Huawei LUNA 47075/47077 "Maximum charging/discharging power") are out for the same reason. Use the read-only capability registers instead (Huawei LUNA **37046** / **37048**).

**What goes wrong otherwise:** Earnie blocks discharging and writes `set_ess_discharge_power_limit = 0`. If this `0` comes back as `get_ess_max_discharge_power`, Earnie takes it as the capability of the device, and the battery stays locked.

Earnie checks this for the primary battery: when a power read keeps repeating the limit Earnie wrote before, it logs a warning and the live monitor shows it. The plan is not changed. If a battery stays in Entladesperre without a reason, check first whether Live-Lesen shows "0 (gehalten)" for these reads.

Machine schema: [share/ehal/telemetry.schema.json](../../share/ehal/telemetry.schema.json).

## Setpoint-API (schema_version 4)

Setpoints are **limits / forced power / modes**, not a full inner-loop controller. Realtime enforcement stays in the subsystem (OpenEMS / HA / inverter).

**Force and limits:** force lives in `set_ess_active_power`; charge/discharge fields are **true caps**. OpenEMS uses active power + limits and **ignores** `set_ess_mode`.

**Sticky backends (hub/entity holds):** sticky hubs keep the **last written value**. Omitting `set_ess_active_power` on the wire does **not** clear a stale setpoint. Earnie therefore **always writes** `set_ess_mode` **on every ESS cycle**. **Automatik / inverter free =** `set_ess_mode = 0` — Config must treat mode 0 as “ignore Sollleistung / release force,” even if a sticky channel (Loxone example: `Earnie_Batterie_Sollleistung`) still holds an old number. Do **not** infer Automatik from absent/`null` active power alone on sticky paths. **Home Assistant:** with `batteries[].control = full` Earnie also publishes `set_ess_active_power = 0` on Automatik / Entladesperre (when the signal is activated), so a forced value in the sticky HA `number` is released (the `ha_ess_force` Huawei automation stops the forced charge at `|power| < 1`); a device where `0` means "hold at 0 W" needs its own mapping of `set_ess_mode`.

| Field | Required in doc | Unit | Notes |
| ----- | --------------- | ---- | ----- |
| `set_ess_active_power` | no* | W | Forced ESS power (`+` discharge, `−` charge); **omit** on Automatik (OpenEMS: no Equals) |
| `set_ess_charge_power_limit` | no* | W | Max charge power (magnitude ≥ 0) |
| `set_ess_discharge_power_limit` | no* | W | Max discharge power (magnitude ≥ 0) |
| `set_ess_mode` | no* | string/number | Sticky-backend control: **0 = Automatik**, 1 = Zwangsladen or Entladesperre, 2 = Zwangsentladen. Battery only (export caps via `set_grid_export_power_limit`); OpenEMS ignores. Required binding (`ess.{id}.set_ess_mode`) on Loxone with `batteries[].control = full`; HA / OpenEMS: optional. `status.json` carries the plant-flat `set_ess_mode` only when a battery binds it |
| `set_ess_target_soc` | no | % | Optional target SoC (0–100), written every cycle when the battery maps it: Entladesperre = current SoC, forced charge/discharge = planned SoC at slot end plus/minus a small margin so that the device does not end the forced mode early (within `min_soc` / `max_soc`), Automatik = 99. For hubs that end a forced mode at the target (Huawei via Loxone). OpenEMS ignores |
| `set_ess_min_soc` | no | % | Optional device minimum SoC (discharge cutoff, 0–100, one decimal), e.g. Huawei register 47082; see [`set_ess_min_soc`: limited writes](#set_ess_min_soc-limited-writes). OpenEMS has no channel |
| `set_ess_source_select` | no* | enum 0\|1 | Route locally-attached loads: **0 = grid** pass-through (charge allowed), **1 = battery-only** island. Wire as entity-scoped `ess.{id}.set_ess_source_select` on physical powerstation `standby_backup` only; omit for house ESS / plant. OpenEMS unused |
| `set_grid_export_power_limit` | no* | W | Max grid export, non-negative magnitude (like ESS limits); `0` = no export; unconstrained = plant maximum (fallback 1 000 000 W) |
| `inv.{id}.set_inv_ac_power_limit` | no* | W | Max AC output of this inverter (magnitude ≥ 0). Written when Earnie curtails PV; otherwise the inverter's rating (sticky release). Activate it only if the smarthome passes it on to the inverter; otherwise set `control: read_only`. OpenEMS: see [channel table](#openems-light-alignment) |
| `set_evcs_max_current` | no* | A | EV charge current setpoint / max current |
| `set_evcs_mode` | no* | enum | `off` \| `pv` \| `now`; as number in `status.json`: 0 / 1 / 2 |

A setpoint document must include **at least one** of these fields (plus envelope). Partial updates are allowed; omitted fields mean “leave unchanged” at the adapter (except Automatik → omit `set_ess_active_power` so Equals is not forced; sticky backends still rely on **mode = 0**).

Machine schema: [share/ehal/setpoint.schema.json](../../share/ehal/setpoint.schema.json).

### `set_ess_min_soc`: limited writes

When the primary house battery maps this field (Loxone, HA, MQTT), the device itself holds the virtual reserve: the value is `min_soc` plus the reserve held at the moment, rounded up to 0.1 %. Earnie then does not need Entladesperre or a discharge cap for the reserve.

The value is stored in the **flash of the device**, so writes are limited:

- Earnie writes only on a change, and at startup only when the value differs from the last written one.
- At most `plant.ess_min_soc_max_writes_per_day` (default 6) attempts per local day. At the cap Earnie writes nothing, logs one warning per day and plans with the value the device holds.
- The actuator in the hub must also write to the device on a change only, not on every poll.
- The HA fail-safe never writes it.

With the field mapped, `get_ess_soc_min` is a read-back only, not a limit. Earnie plans with the value the device reports, and warns when it still differs from the written value 20 min after the write.

## Battery controllability (`batteries[].control`)

Installation property in `components.json` (default `full`). It decides what Earnie plans for the battery and whether ESS setpoints are written. It applies to Live, simulation, backtesting and scenario comparison alike.

| `control`     | What Earnie plans | Modes / writes |
| ------------- | ----------------- | -------------- |
| `full`        | Charging from the grid and battery export allowed | Zwangsladen / Zwangsentladen when planned |
| `limits_only` | Charging from PV only, discharging for the house load only | Automatik / Entladesperre only (limits) |
| `read_only`   | The battery runs its own self-consumption control | No ESS setpoints |

**Capability cross-check:** EHAL-Com / Live warn when `control` asks for more than bound functions allow (`ess_limits` / `ess_active`).

<a id="inverter-topology-inverters-27l"></a>

## Inverter topology (`inverters[]`)

An inverter is a first-class device in `components.json` → `inverters[]`. PV systems and batteries point to it via `inverter_id`. Built-in inverters (EcoFlow, Balkonkraftwerk storage) are normal inverters with `owned_by: <battery_id>` — no special case on the wire.

**Entity fields:** `id`, `label`, `type` (`hybrid` | `pv_string` | `battery`), `max_ac_power_kw`, `max_pv_input_kw`, `max_ac_charge_kw`, `efficiency`, `control` (`full` | `limits_only` | `read_only`), `ac_connection` (`grid_tied` | `island`), `owned_by`, `ehal_bindings`.

**References:** `pv_systems[].inverter_id`, `batteries[].inverter_id` (n:1). A scenario selects `pv_system_ids[]` / `battery_ids[]`; the inverters in use follow from them.

| `type` | PV | Battery | Limits |
| --- | --- | --- | --- |
| `hybrid` | DC side | DC side | `pv + discharge ≤ max_ac`; PV ≤ `max_pv_input` |
| `pv_string` | yes | — | PV ≤ `max_ac` |
| `battery` | — | AC-coupled | charge/discharge ≤ `max_ac` |

`ac_connection`: **bus participation, not grid connectivity.** `grid_tied` = AC side on the house bus; `island` = AC side feeds only attached loads (not the house AC bus), its PV is not part of the house balance, battery never runs in Automatik. An `island` inverter may still have a grid-fed AC input as a one-way load (typical powerstation); that is not “off the grid”.

Built-in inverters (`owned_by`) are created and deleted with the battery. Virtual powerstations have no inverter (they are a share of the house battery).

`control` per inverter gates `set_inv_ac_power_limit` the same way `batteries[].control` gates ESS writes; EHAL-Com warns when `control` asks for more than bound functions allow.

A battery attached to an inverter with `type: pv_string` is **rejected** (schema / topology validation).

## Plant topology

Earnie balances at exactly one **root meter** = one tariff boundary: the meter at the house connection, `grid.meter.*` on `plant.ehal_bindings`. Earnie does not evaluate sub-meters; devices behind them belong to the same house balance.

**Rules for the installation:**

- One root meter with one tariff. The installer confirms this in `plant.grid_meter`. A plant without a readable meter at the house connection, or with a second billing meter, is not supported in Live.
- Power is read per device. Every grid-tied PV inverter and house battery behind the root meter must be mapped.
- At most one device may regulate on the root meter by its own control loop (`regulates_on: grid`).

**Config:**

- `plant.grid_meter`: `{ "at_house_connection": true, "single_tariff": true }` — both must be `true` on the **live path** (daemon + EHAL-Com). Absent or `false` → refuse. Scenario Explorer / backtesting may omit it.
- `batteries[].regulates_on`: `"grid"` \| `"none"`, **required** on `type: house` (no silent default). Powerstations must not carry the field. Meaning: which measurement the device’s **own** controller uses when Earnie does not force it. `control: read_only` does **not** mean “does not regulate.”
- Optional `inverters[].regulates_on` (absent ≡ `none`) for a dynamic feed-in limiter on the root meter.

Earnie refuses to load a configuration in an older shape; `python -m scripts.migrate_config` adds these keys and prints what the operator has to confirm.

**Live-path validation only** (not Scenario Explorer / backtesting):

| Rule | Behaviour |
| --- | --- |
| Control loops on the root meter | Count of **grid-tied** house batteries with `regulates_on: grid` plus inverters with `regulates_on: grid` ≤ 1; else refuse. Island packs are excluded from the count, and so are devices in `components.json` that the live scenario does not use. |
| Several house batteries | At most one grid-tied house battery in the live plan; a second → refuse. |
| One foreign loop | One `read_only` / `limits_only` house battery with `regulates_on: grid` is accepted (self-consumption). |

**Live balance:**

- Plant `sens_ess_power` is the sum of `ess.{id}.sens_ess_power` over the grid-tied house batteries **of the Live scenario** (Loxone, HA; without a resolved Live scenario: of all in `components.json`). The key is therefore a **required signal** for these batteries; a missing binding or value is an error. A battery outside the Live scenario is not required; if it reports 50 W or more, one log warning says so, because its power then counts as house load. Plants without a battery omit it.
- Plant AC PV is derived from the grid-tied inverters. Incomplete `inv.*` / `pv.*` coverage is an error (OpenEMS: falls back to `_sum/ProductionActivePower`).
- **Plausibility of pushed power (HA push; OpenEMS: plant `sens_ess_power` only, see [OpenEMS](#openems-light-alignment)):** `inv.{id}.sens_inv_power_pv`, `pv.{id}.sens_pv_production_active` and `ess.{id}.sens_ess_power` are bounded by the configured hardware — 3 × the larger of the inverter's `max_pv_input_kw` / `max_ac_power_kw` / attached kWp, 3 × the PV system's kWp, 3 × the battery's max charge / discharge power. A value beyond the bound (typically kW pushed as W) fails the telemetry read (`Implausible value for …`); it is never clamped. Without a configured reference nothing is checked; grid power has no configured reference and is not checked.
- Derived house load: a negative balance is accepted as `0` within a tolerance, the larger of `plant.balance_tolerance_pct` (percent of the PV power, default **5**) and `plant.balance_tolerance_w` (default **100**). Beyond it the telemetry read fails, which usually means a wrong sign or a missing device.
- `efficiency` is required on every inverter; there is no default.

**Accepted topologies:** one hybrid inverter with battery, also with further read-only PV string inverters that are mapped; island / standby powerstations. Setups with sub-meters or with devices in series are accepted with limits: Earnie does not evaluate the sub-meter and does not know the power limit of a pass-through path.

**Rejected in Live:** a foreign self-consumption battery beside another control loop, several grid-tied house batteries, no confirmed root meter, a second tariff (`single_tariff: false`).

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

With Elevate permissions enabled in [wlcrs/huawei_solar](https://github.com/wlcrs/huawei_solar), the generated HA YAML package contains automations that react to the `set_ess_active_power` attribute of `sensor.earnie_ehal_status` (`status.json`): `huawei_solar.forcible_discharge` for > 0 W, `forcible_charge` for < 0 W (power W, `duration_min` minutes) and `stop_forcible_charge` for |P| < 1 W (Automatik / Entladesperre). A running force is renewed at least every half `duration_min` (at most 10 minutes apart) and after an HA start; without a published value the automations do nothing and the watchdog ends the force. Changing `ha_ess_force` therefore requires re-downloading the YAML package. Together with both limit entities this makes forced charging and discharging available, so the plant can use `control: full`.

### HA fail-safe values: `plant.ha_fail_safe_values`

Optional map of qualified `set_*` IDs to a value, for example `{"ess.house.set_ess_discharge_power_limit": 5000, "evcs.e_auto.set_evcs_mode": 1}`. The watchdog automation of the generated HA YAML package writes these values when `status.json` is unreachable. A signal without a value is left alone. Changing the values requires re-downloading the YAML package.

**Values:**

- Signals with a physical unit take a value in EHAL units (W, A). It is converted to the entity's `unit_of_measurement` at run time; an incompatible unit skips the value with a warning. Only the active power may be negative.
- `set_evcs_mode` (0 off / 1 pv / 2 now) and `set_enable` (0 / 1) take their wire number, because no state is safe for every device. They are written as they are.
- A value without a usable signal fails the package generation: the signal is not activated, it has neither a unit nor a picked mode or flag, or it is the active power with `ha_ess_force`.

**Modes with one neutral state** are set by the watchdog without a value:

| Signal | Written value |
| ------ | ------------- |
| `set_ess_source_select` | 0 (grid) |
| `set_sg_ready_state` | 2 |
| `set_temperature_heat_storage_target` | 0 |
| `set_temperature_room_offset` | 0 |
| `set_ess_mode` | The mode that fits the battery's fail-safe values: 0 (Automatik) without one, 1 for a negative active power or a discharge limit of 0, 2 for a positive active power |

The modes are written before the values; if the value the mode was derived from is skipped for its unit, the mode goes back to 0. `set_ess_min_soc` and `set_ess_target_soc` keep their last value. The package header lists what the watchdog writes and which signals keep their last value.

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

On failed setpoint writes (OEM locks, read-only REST, missing HA write entities) an adapter must:

1. Not stop Earnie: the cycle continues, and a failed field does not block the other fields.
2. Log with enough context for support (adapter_id, field, hub status/message).
3. **Keep the capability flags** as the configuration defines them: a failed write never changes `supports_ess_write` / `supports_evcs_current` and never disables a charger.
4. Emit **Write-Error-Telemetry** (see below) on **every** failed cycle. EHAL-Com and the page of the optimizer service show it as a hint.
5. **Retry** every field on the next cycle. A persistent failure (OEM lock, missing binding) therefore shows up as a write error and log warning each cycle, not as a quiet skip.

### Write-Error-Telemetry shape

Envelope fields plus:

| Field           | Type            | Required | Meaning                                     |
| --------------- | --------------- | -------- | ------------------------------------------- |
| `failed_fields` | array of string | yes      | EHAL setpoints that failed: field name (`set_ess_mode`) or qualified ID (`ess.house.set_ess_mode`) |
| `message`       | string          | yes      | Human-readable summary (may be shown in UI) |
| `hub_status`    | string or null  | no       | Hub HTTP/RPC status or code if available    |
| `retryable`     | boolean         | yes      | Hint whether a later write may succeed      |

Machine schema: [share/ehal/write_error.schema.json](../../share/ehal/write_error.schema.json).

<a id="fehlertoleranz-m1-defaults"></a>

## Fault tolerance

| Situation                      | Behavior                                                                 |
| ------------------------------ | ------------------------------------------------------------------------ |
| Optional telemetry absent      | Omit / null; Core continues                                              |
| Primary `ess.{id}.sens_ess_soc` absent | Live abort                                                         |
| Setpoint write fails           | Log + Write-Error-Telemetry each cycle; retried next cycle; optimizer continues |
| Capability false from start    | Skip writes for that family; no repeated error spam beyond periodic hint |
| Schema validation fail         | Reject document; adapter must not pass invalid JSON to Core              |

<a id="implementation-notes--openems"></a>

## OpenEMS

REST only. Compose lab, channel setup and write tests: [openems-lab-setup.md](../entwicklung/openems-lab-setup.md). Config snippet: `share/config/ehal.openems.snippet.json`.

- **Cadence:** Earnie expects a telemetry refresh at least every 60 s.
- **Setpoint repeat:** the Edge controller `Controller.Api.Rest.ReadWrite` drops a written value after `apiTimeout` (default 60 s). Earnie therefore sends the accepted values again every 30 s (ESS, EVCS and inverter limits); `apiTimeout` must stay above 30 s. The repeat stops when Earnie stops, in Silent mode, while an incomplete setup holds the optimizer service, or when no cycle renewed the value for 20 min; OpenEMS then controls on its own.
- **Withdrawn setpoints:** a value Earnie no longer writes (battery now read-only, binding removed) is withdrawn at the end of that cycle, the current of a wallbox as soon as its dynamic car leaves. Automatik withdraws a held active power at once with `{"value": null}`, because an old `SetActivePowerEquals` wins over new limits.
- **EVCS:** EHAL `set_evcs_max_current` (A) → OpenEMS `<component>/<channel>` (W) with the voltage and phases of the wallbox and its EV. The address is set per wallbox: binding `set_evcs_max_current` = `<component>/SetChargePowerLimit` (e.g. `evcs0/SetChargePowerLimit`); a wallbox without it is not written.
- **Absence / holiday (optional):** set `plant.ehal_bindings.sens_absent_mode` to `componentId/ChannelId`.
- **Inverter (optional):** bindings on `inverters[].ehal_bindings` as `inv.{id}.*`. `supports_inv_power_limit` is false until the limit is mapped; it is written with `control = full`.
- **Silent mode** also stops the writes to OpenEMS.

### OpenEMS light alignment

Fields map to known OpenEMS Edge channels (semantic reference).

| EHAL field                      | OpenEMS (prototype)                                                                                                                         |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| `sens_grid_power_active`        | `_sum/GridActivePower` (OpenEMS: `+` = buy-from-grid, `−` = sell-to-grid; same sign as EHAL, role `openems` block `sign: 1`)                |
| plant AC PV (derived, no field) | `_sum/ProductionActivePower` (already AC; lower bound 0); used only when `inv.*.sens_inv_power_pv` does not cover every grid-tied inverter with PV |
| `ess.{id}.sens_ess_soc`         | `ess0/Soc` / `_sum/EssSoc` (primary; not on plant telemetry doc)                                                                              |
| `sens_ess_power`                | Hybrid inverter: `ess0/DcDischargePower` (battery alone; `ActivePower` there includes the PV). Otherwise (HTTP 404 for that channel) `ess0/ActivePower`, else `_sum/EssActivePower` (OpenEMS sign = EHAL sign, role `openems` block `sign: 1`); bounded by 3 × the summed max charge / discharge power of the grid-tied house batteries, a larger value fails the read (`Implausible value for sens_ess_power`) |
| `sens_evcs_active_power`        | Per charger component `ActivePower` (else `ChargePower`), summed over all chargers; role `openems` block `clamp_min: 0`. When one charger reports no value, the plant total is omitted (warning in the log), never counted as 0 W |
| `set_ess_active_power`          | e.g. `SetActivePowerEquals` (signed W; omit on Automatik)                                                                                   |
| `set_ess_charge_power_limit`    | e.g. `SetActivePowerGreaterOrEquals` (adapter maps magnitude)                                                                               |
| `set_ess_discharge_power_limit` | e.g. `SetActivePowerLessOrEquals`                                                                                                           |
| `set_ess_mode`                  | *(ignored by OpenEMS)*                                                                                                                      |
| `set_ess_target_soc`            | *(no channel; not written, one warning in the log)* |
| `set_ess_min_soc`               | *(no channel; not written, one warning in the log — the reserve is held with Entladesperre / discharge cap as without the field)* |
| `set_grid_export_power_limit`   | *(no channel wired; EHAL-Com shows it as skipped: "Übersprungen: kein OpenEMS-Kanal …", one warning in the log. The feed-in cap is **not enforced** on OpenEMS plants.)* |
| `get_ess_soc_min` / `get_ess_soc_max` / `get_ess_max_charge_power` / `get_ess_max_discharge_power` | *(optional; without an Edge channel the values of the Hauskonfigurator apply)* |
| `set_evcs_max_current`          | EVCS Max Current                                                                                                                            |
| `sens_absent_mode`              | Optional side-channel: `plant.ehal_bindings.sens_absent_mode` = `componentId/ChannelId` (no fixed Edge default; not in core telemetry wire) |
| `sens_inv_power_ac`             | ESS `ess0/ActivePower` (hybrid) / meter `…/ActivePower` (prototype; verify before freezing) |
| `sens_inv_power_pv`             | `charger0/ActualPower` (DC string on hybrid) / PV-inverter `…/ActivePower` |
| `get_inv_max_ac_power`          | `ess0/MaxApparentPower` |
| `get_inv_max_pv_power`          | *(optional / absent)* |
| `set_inv_ac_power_limit`        | PV-inverter `…/ActivePowerLimit` (where available); else unused |

<a id="implementation-notes--home-assistant--evcc"></a>

## Home Assistant

Home Assistant uses the **same HTTP contract as Loxone** and is **push-only**: Earnie never calls the HA API, there is no REST pull of `/api/states`, and no HA URL or token is needed (`EHAL_HA_*` entries in `config/.env` are ignored). German overview: [ha-evcc.md](../einrichtung/ha-evcc.md), including the rule that only one system controls a device. Compose lab: [ha-lab-setup.md](../entwicklung/ha-lab-setup.md).

### HTTP endpoints

| Direction | Contract |
| --------- | -------- |
| **Read (HA → Earnie)** | HA automations / `rest_command` push activated telemetry to `GET /ehal/telemetry/<qualified-EHAL-id>/<value>` |
| **Write (Earnie → HA)** | HA polls `GET /ehal/status.json` (canonical; `/ehal/loxone/status.json` is an alias) for setpoints under qualified keys; the payload includes `heartbeat_earnie`. Only setpoints Earnie really published are served, in EHAL units (W, A): no placeholders before the first write and no planned values in Silent mode (after the switch to Silent the released setpoints stay for about a minute, then only the heartbeat). A missing key means "no setpoint"; the generated automations then write nothing. |
| **Port** | `system.ehal_http_port` (default **8541**) |
| **Token** | Optional `EARNIE_PUSH_TOKEN` (alias `EARNIE_PILOT_PUSH_TOKEN`): when set, a telemetry push needs it as header `X-Earnie-Token`, as `/t/<token>/…`, or as `?t=`; when unset, Earnie accepts pushes from the LAN without a token (same as Loxone). |
| **Cadence** | Every read signal at least every `EARNIE_PUSH_REPEAT_S` (alias `EARNIE_PILOT_PUSH_REPEAT_S`; default **10 s**). **Energy counters are never assumed 0.** What Earnie does with a silent signal: [Loxone Signals — push cadence](loxone-signals.md#push-cadence-sb-neutral). |

### Units on the HA telemetry wire

Values in the telemetry address must already be in **canonical EHAL units** (see [Units](#units-and-sign-convention-frozen)): active power **W**, energy **kWh**, SoC/fills **%**, EVCS current **A**, etc. Earnie does not receive the HA `unit_of_measurement` on push. The generated YAML package converts native entity units before it calls `/ehal/telemetry/…` (W/kW/MW → W, Wh/kWh/MWh → kWh, %, A; unknown unit → no push + HA log). This includes the consumer power `sens_power_act` and the counters `sens_energy_total` / `sens_ess_energy_charge` / `_discharge`; a package that still pushes them without conversion must be generated again. Setpoints in `status.json` use the same EHAL units (e.g. ESS limits in **W**).

### Config and package

- `ehal.backend=ha`; optional `sign` / `boolean_invert` under `ehal.ha` in `config.json`. Snippet: `share/config/ehal.ha.snippet.json`. The YAML package converts units, not signs; Live-Lesen shows pushed values after `sign`.
- A configuration that still has the key `ehal.ha.transport` is rejected with a hint to the migration.
- EHAL-Com offers the **Signalliste** (all backends) and the download **HA YAML-Paket**: `ENTITY_*` placeholders to fill in, periodic push, heartbeat, REST sensor on `status.json` and the setpoint automations incl. `ha_ess_force`. The same package on the command line: `python -m scripts.ha_carrier_yaml_gen`.

<a id="implementation-notes--loxone"></a>

## Loxone

Same HTTP endpoints, port and token as in [Home Assistant](#http-endpoints), with Virtual Outputs for the push and a Virtual Input on `status.json`. Setup, templates and signal names: [Loxone signals](loxone-signals.md).

- **Config:** a missing `ehal.backend`, `none` and `loxone` all select Loxone; `adapter_id` defaults to `loxone-home`. A non-empty `config.loxone_blocks` is rejected (run `python -m scripts.migrate_ehal_bindings`).
- **Units and signs:** kW values are converted to W by the `loxone` blocks of the roles; battery power `+` = discharge, grid power `+` = import (no inversion).
- **Capabilities:** `supports_ess_write` when the charge and discharge limits are activated; `supports_evcs_current` when the EV current can be written; `supports_inv_power_limit` when `inv.{id}.set_inv_ac_power_limit` is mapped.
- **Writes:** all setpoints are served in `status.json` under their qualified IDs; ESS limits and `set_ess_mode` for the primary battery as `ess.{id}.*`.
- **Signal contract:** the **Signalliste** in EHAL-Com lists every signal and exports the Virtual Output / Virtual Input templates. The Loxone-Import on the Smarthome-Backend page suggests devices from the structure file of the Miniserver (LoxAPP3).

## MQTT

Earnie connects to a plain MQTT 3.1.1 broker, reads the activated signals and publishes the setpoints. Contract version 1. German setup page: [mqtt-broker.md](../einrichtung/mqtt-broker.md).

| Topic (`<base>` = `ehal.mqtt.base_topic`, default `earnie`) | From | Payload | Retained |
| ----- | ---- | ------- | -------- |
| `<base>/telemetry/<qualified-EHAL-id>` | smarthome | Plain value in the canonical EHAL unit (see [Units](#units-and-sign-convention-frozen)) | no |
| `<base>/cmd/request_optimize` | smarthome | `1` = request a run now | no |
| `<base>/set/<qualified-EHAL-id>` | Earnie | Setpoint, plain number in the canonical EHAL unit | no |
| `<base>/heartbeat` | Earnie | Unix time, every 10 s | no |
| `<base>/ack/<qualified-EHAL-id>` | smarthome, optional | Setpoint value the device really uses | no |
| `<base>/status` | Earnie, last will | `online` / `offline` | yes |
| `<base>/info` | Earnie | JSON: `instance`, `version`, `contract`, `setpoints` (`true`: this version can send setpoints) | yes |
| `<base>/plan`, `<base>/state/decision`, `<base>/state/run`, `<base>/state/savings` | Earnie, only with `publish_state` | JSON, see [State and plan](#state-and-plan-mqtt) | yes |
| `<base>/price/<import\|export>/active/<state\|attributes\|availability>` | Earnie, only with `publish_prices` | See [Prices](#prices-mqtt) | yes |

### Topics and payloads (MQTT)

- **ID in the topic:** one level with dots (`earnie/telemetry/ess.house.sens_ess_soc`). Earnie also accepts the dots as levels (`earnie/telemetry/ess/house/sens_ess_soc`); send each signal in one form only. The same holds for `ack`.
- **Numbers:** plain number with a decimal point, optional sign and exponent, no unit, at most 32 characters. Digital signals are `0` or `1`. `get_evcs_ready_by_time` takes a number or a time text such as `07:00`; empty, `0` or `-` = no alarm. Anything else is not a value.
- **Retained:** Earnie ignores telemetry, acknowledgements and commands that are retained on the broker and delivered on subscribe. Do not send them retained.

### Telemetry (MQTT)

- **Cadence:** send every activated signal at least every `EARNIE_PUSH_REPEAT_S` (default 10 s), with QoS 0 or 1. Send nothing when there is no value.
- **On demand only:** `request_optimize` (`1`; `0` does nothing) and `hub_write_failed` (see [Feedback](#feedback-mqtt)).
- **Silent signal:** the last value holds for 5 minutes, then the signal is a read error. A power is never assumed to be 0. Energy counters are not held. The ready-by time stays until its time.
- **Zero and digital signals:** a digital value and an explicit 0 are held while other signals arrive.
- **Outage of the smarthome:** after 5 minutes without any message every signal is a read error until it arrives again.
- **Unknown signals:** a valid ID that is not activated and a topic without a valid ID are reported in EHAL-Com and in the log, never used.

### Setpoints (MQTT)

- **Sending:** QoS 1, plain number with at most three decimals, at once on a change and all current ones every 30 s. A repeat is not a new command. `set_evcs_mode` is `0` / `1` / `2`.
- **Never retained:** neither setpoints nor the heartbeat. The smarthome ignores retained messages on these topics.
- **Lifetime in the smarthome:** a setpoint that has not been repeated for 90 s no longer applies. Exception: `set_ess_min_soc` stays in the device.
- **Lifetime in Earnie:** Earnie never sends a setpoint from before its own start, and none that was not renewed for 20 minutes. Exception: `set_ess_min_soc` is written on a change only, so Earnie repeats it without the 20 minutes while it controls the battery and the value is the one its last run decided. After a restart or a break in control it is sent again only when a run has decided it.
- **Battery mode:** `set_ess_mode` is optional but recommended, because 0 W alone does not tell Automatik from a discharge lock.

| `set_ess_mode` | Meaning of `set_ess_active_power` |
| -------------- | --------------------------------- |
| `0` (Automatik) | Ignore it |
| `1` | Charge with a negative power. With 0 W do not discharge; charging from PV stays allowed |
| `2` | Discharge with this power |

### Fallback, release and outage (MQTT)

- **First use:** no setpoint is sent until the user has confirmed the fallback on the page **Optimierer-Dienst**, also after a change from another backend. `status` and heartbeat are sent already.
- **Fallback (required on the smarthome side):** apply setpoints only while `status` is `online` **and** the last heartbeat arrived less than 60 s ago; otherwise use safe values. Table: [mqtt-broker.md](../einrichtung/mqtt-broker.md#rückfall-im-smarthome).
- **Setpoints around a fallback:** when it starts, drop every setpoint received so far except `set_ess_min_soc`; a dropped one applies again only after it was newly received. Keep those that arrive during the fallback: Earnie sends all current setpoints right after a connect, the heartbeat up to 10 s later.
- **Release:** in Silent mode, after 20 minutes without a complete run and on an orderly stop, Earnie publishes safe values for battery, export limit, inverter limit, SG-Ready and heat targets. EV and releases (`set_enable`) are not changed. In Silent mode the setpoint topics then fall silent; `status` and heartbeat go on.
- **Broker outage:** setpoints are not queued, and every run reports a write error. Earnie reconnects on its own, with pauses of at most 60 s. Then it sends the current setpoints once and continues with the 30 s repeat.
- **Late smarthome:** a smarthome that reconnects later than Earnie waits for the next repeat, at most 30 s.
- **No confirmation:** when the broker does not confirm a setpoint within 10 s, Earnie drops the connection and connects again.

### Feedback (MQTT)

- **Acknowledgement (optional):** the value the device really uses, as a plain number. Send it on every new setpoint, also when nothing changes in the device, and on every change in the device. It is shown in EHAL-Com and has no influence on the plan.
- **Failed writes (optional):** send `1` on `<base>/telemetry/hub_write_failed` only while a setpoint cannot be applied, repeated at the telemetry cadence. Otherwise send nothing, not even `0`. Earnie logs a warning.

### Connection and configuration (MQTT)

- **Config:** `ehal.mqtt` with `host`, `port`, optional `tls`, `ca_file` (only with `tls`), `base_topic`, `publish_state`, `publish_prices`. The login is `EARNIE_MQTT_USER` / `EARNIE_MQTT_PASSWORD` in `config/.env`. With TLS the certificate is always checked.
- **Several installs** on one broker need different `base_topic` values. Earnie does not connect while another install is `online` under its base topic.
- **Export:** EHAL-Com offers this contract for the activated signals of the installation as a ZIP (topic table, rules, broker rights and schemas).
- **HTTP:** with this backend the listener on `system.ehal_http_port` accepts no telemetry and serves no `status.json`. It is bound to 127.0.0.1 for run requests of the UI.

### State and plan (MQTT)

Sent only with `ehal.mqtt.publish_state = true` (default `false`, because the plan shows when nobody is at home). For display; devices follow the setpoints. German guide with an example: [mqtt-broker.md](../einrichtung/mqtt-broker.md#zustand-und-plan-anzeigen).

| Topic | Schema (`share/ehal/`) | Content |
| ----- | ---------------------- | ------- |
| `<base>/plan` | `mqtt_plan.schema.json`, `earnie/plan/1` | One series per quantity: `grid_w`, `pv_w`, `base_load_w`, `battery_w`, `battery_soc_percent`, `consumers_w.<id>` |
| `<base>/state/decision` | `mqtt_decision.schema.json`, `earnie/decision/1` | Battery mode and power, power per device (`immediate_charge`: the car charges at full power on the user's request), `sent` |
| `<base>/state/run` | `mqtt_run.schema.json`, `earnie/run/1` | `health`, `problems` (codes), `mode`, last run |
| `<base>/state/savings` | `mqtt_savings.schema.json`, `earnie/savings/1` | `total` of the closed days and preliminary `today` [EUR], each with period; baseline `same_plant_without_earnie` |

- **Schema:** the field `schema` names document and version. Unknown versions are not to be interpreted. The schemas describe every field with unit, sign and meaning and are part of the export of EHAL-Com.
- **Units:** power in W as mean of the slot, grid + import, battery + discharge. Value `i` of a series belongs to the slot that starts at `start + i × slot_minutes`. The battery series exist only with a house battery.
- **Balance:** per slot `grid_w = base_load_w + Σ consumers_w − pv_w − battery_w`, rounding aside. Exception: in a slot with a negative feed-in price Earnie feeds nothing in, `grid_w` is `0` instead of negative, and the difference is unused PV power; `pv_w` stays the forecast. A fixed feed-in limit of the house connection is not applied to the series.
- **IDs:** the first two parts of the qualified EHAL IDs, e.g. `ev.car`. Names are not sent.
- **Validity:** plan and decision apply only while `<base>/status` is `online`, `status` in the document is `current` and `valid_until` (20 minutes after the run) is not over. `outdated`: the run after this plan failed or was aborted, or none was completed for 20 minutes. `none`: no plan. `reason` says why. After a start Earnie publishes no plan from before.
- **Sending:** retained, QoS 1, only on a change, within about 5 s. Nothing is queued while the broker is gone.
- **Removal:** an empty message removes a document. Earnie removes them on an orderly stop, when the switch is turned off and when backend, broker or base topic change. After a crash with a changed switch or base topic this happens on the next connect to the same broker.
- **Size:** at most about 16 kB for a plan of two days with eight devices, less than 2 kB for each other document.

A broker may refuse these documents, for example by cutting the connection on a write without rights or on a message that is too large:

- **Loss:** the broker ends the connection within 10 s after such a message and has not confirmed it. Earnie then sends `online`, heartbeat and setpoints first and tries the documents again after that.
- **Giving up:** after the second loss in a row Earnie sends them there no more and removes once what the broker had accepted. Heartbeat and setpoints go on. Topics that could not be removed are named in the log and on the page **Smarthome-Backend**; `valid_until` limits their content. A removal under a former base topic is counted the same way and does not affect the present one.
- **Silence is no refusal:** while the broker does not confirm, or the connection fails for another reason, Earnie tries again without a limit, with pauses that grow to 15 minutes. A broker that drops such a message without a word (Mosquitto with an ACL file) looks the same as a working one.
- **New attempt:** after a restart of the service, a change of the broker settings, or switching `publish_state` off and on.

### Prices (MQTT)

Sent only with `ehal.mqtt.publish_prices = true` (default `false`). The import and export price Earnie plans with, no other tariff. German guide: [mqtt-broker.md](../einrichtung/mqtt-broker.md#preise-anzeigen).

| Topic (`<direction>` = `import`, `export`) | Payload |
| ----- | ------- |
| `<base>/price/<direction>/active/state` | Price of the current quarter hour, plain number |
| `<base>/price/<direction>/active/attributes` | JSON, schema `mqtt_price.schema.json` (`earnie/price/1`) in `share/ehal/`; the fields of the Earnie-TarEd publisher plus `schema` |
| `<base>/price/<direction>/active/availability` | `online` / `offline` |

- **Unit:** EUR/kWh, for a Swiss tariff CHF/kWh (`unit`), five decimals. `current_cent_kwh` is in cent (Rappen). The import price includes grid fee, levies and VAT, no fixed yearly or monthly fees.
- **Tariff:** `active` is a fixed word; after a change of the tariff the topics stay, `tariff_id` and `label` change.
- **Validity:** a price applies only while `<base>/status` and `availability` are both `online`. `offline`: the prices of today are not final, or Earnie has calculated none for 20 minutes; `state` and `attributes` are then removed. `availability` stays retained as `offline` while the switch is on: from the start until the first run has prices, after an orderly stop, and when the broker refuses the prices. When the switch goes off or the base topic changes, `offline` is sent and then all topics are removed.
- **Intervals:** always 15 minutes, also for a tariff settled per hour (four equal ones). `raw_today` covers the local day (92, 96 or 100 intervals), `raw_tomorrow` is empty until every price of tomorrow is final (`tomorrow_valid`). Each interval has `start`, `end` and `value`.
- **Forecast:** estimated prices are only in `forecast`, as far as Earnie plans; `forecast_method` is `mirror` (price of an earlier day), `forecast` (price forecast of Earnie) or `mixed`.
- **Not used:** `grid_fixed` and `catalog` are always `null`. There is no discovery message for a smarthome product.
- **Sending:** retained, QoS 1, on a change: `state` and `attributes` at every quarter hour, up to about 5 s after it. `availability` is sent last when a price becomes valid and first when it ends.
- **Removal and refusing broker:** as for [State and plan](#state-and-plan-mqtt), counted separately: a broker that refuses prices still gets state and plan, and the reverse. Earnie tries prices again after a restart of the service, a change of the broker settings, or switching `publish_prices` off and on.
- **Size:** `attributes` about 20 kB per direction.

## Consumer device classes

| Class | Contract |
| ----- | -------- |
| Heat pump | Not part of the plant telemetry document. Role `share/ehal/roles/heatpump.json`, Loxone recipe `share/loxone/recipes/heatpump.json`, VO file `VO_Earnie_Waermepumpe.xml` from the Signalliste export (consumer `waermepumpe`). Fields of the `thermal_annual` consumer are exchanged as `heatpump.{Kennung}.<field>`, incl. `sens_temperature_heat_storage` / `sens_temperature_heat_storage_low`. The feedback fields (see [Units](#units-and-sign-convention-frozen)) are optional |
| Heat pump: store band | With `get_temperature_heat_storage_setpoint` **and** `get_temperature_heat_storage_tolerance` mapped, Live plans with the backend's band. With only one of them, or when a value is missing in a cycle (warning in the log), the configured band applies. The other feedback fields are only recorded |
| Heating rod | Part of a `thermal_annual` consumer, Kennung `{consumer_id}_heating_rod`. Fields `heatpump.{Kennung}.set_enable`, `.sens_power_act`, `.sens_consumer_active`, stored in `consumers[].heating_rod_ehal_bindings`. Never required: Live plans the rod only with `set_enable`, a power or run-state read and the store temperature of the consumer. **No fail-safe on Earnie's side:** a set release stays until Earnie writes again; the smart home is responsible for over-temperature protection and for an outage of Earnie. On HA the user may pick a `set_enable` value for the package's watchdog (`plant.ha_fail_safe_values`) |
| Generic consumer | Fields mapped via `consumers[].ehal_bindings` as **`consumer.{Kennung}.*`**, incl. **`sens_consumer_active`**. Role + recipe `consumer.json`; VO Merker `Earnie_Verbraucher_<Slug>_Aktiv` |

## Device roles and hardware profiles

**Mapping aids and contribution seeds.** They do not change how Earnie reads or writes a device. How to contribute a profile: [CONTRIBUTING.md](../../CONTRIBUTING.md) §4.

| Artifact | Path | Purpose |
| -------- | ---- | ------- |
| Device-role schema | [share/ehal/device_roles.schema.json](../../share/ehal/device_roles.schema.json) | Groups EHAL fields by role; optional per-field `loxone` / `openems` conversion blocks |
| Role instances | [share/ehal/roles/](../../share/ehal/roles) | One JSON per `role_id` |
| Hardware-profile schema | [share/hardware_profiles/hardware_profile.schema.json](../../share/hardware_profiles/hardware_profile.schema.json) | SunSpec / proprietary Modbus outline → EHAL bindings |
| Outline examples | [share/hardware_profiles/examples/](../../share/hardware_profiles/examples) | `sunspec_inverter_ess.outline.json`, `huawei_via_loxone.outline.json` |
| Loxone recipes | [share/loxone/recipes/](../../share/loxone/recipes) | JSON Merker / Baustein tips → `ehal_bindings` (no `.loxone` binary) |

**Rules:** Stub roles carry `status: stub`, their fields `kind: stub`. Consumer fields are stored as `consumer|heatpump|pool.{slug}.*` in `consumers[].ehal_bindings`, plant fields in `plant.ehal_bindings`; all ESS including Quellenwahl in `batteries[].ehal_bindings` as `ess.{slug}.*` (`set_ess_source_select` only on physical `standby_backup`). Optional inverter role: `inv.{id}.*` on `inverters[].ehal_bindings` (`share/ehal/roles/inverter.json`).

## Out of scope

- Matter as a first-class hub; MQTT discovery formats of single smarthome products
- HA WebSocket state subscription / direct evcc REST adapter (HA is push-only)
- ARP scan / profile upload. The Modbus/SunSpec **outline** schemas under `share/hardware_profiles/` are not a runtime Modbus client.
