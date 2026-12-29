# EHAL-Com (Connection & Debug)

The **EHAL-Com** page under **Daemon Control** is the place for live connectivity checks and debugging of the active smarthome backend: **Loxone**, **Home Assistant (EHAL)**, **OpenEMS**, or **MQTT**.

- It shows live reads (**Live-Lesen**) and the writes of the last production run of `main.py` (**Live-Schreiben**).
- The **Signalliste** is the binding UI for **all** backends: qualified EHAL IDs, Pflicht / optional / aktiviert, match status, and SB-specific export (Loxone VO/VI ZIP; HA YAML package; MQTT topic contract ZIP). There is no separate HA entity-mapping chapter.
- Binding keys on `plant` / consumers / batteries / inverters are activation flags (empty values; the hub-side names live in the Loxone templates or the HA YAML package).
- An ad hoc optimization run is triggered by the Virtual Output `Earnie_Request_Optimize`, which calls `POST /ehal/loxone/request_optimize` on the daemon HTTP listener. The port is `system.ehal_http_port` (default **8541**; the environment variable `EARNIE_EHAL_HTTP_PORT` takes precedence; the old names `system.ehal_loxone_http_port` / `EARNIE_EHAL_LOXONE_HTTP_PORT` are also read). The receipt ID `request_optimize` appears on the **Signalliste** and in **Live-Lesen**, so you can verify that the hub reached Earnie.

Table and button labels on the page are German. This document uses the German label where a UI element is named, with an English gloss on first use.

## Access

1. Start Streamlit: `python -m scripts.run_streamlit`
2. Navigation: **Daemon Control → EHAL-Com**

The page is hidden until a smarthome backend has been chosen on **Smarthome-Backend**. The **Betrieb** pages (Monitor, Manuelle Geräte) additionally stay locked until the connection for live operation is complete and correct. EHAL-Com shows a notice while they are locked.

<a id="connection"></a>

## A) Connection

The **smarthome backend** itself is picked on [Smarthome-Backend](smarthome-backend.md) (discovery, selection, and the **Anbindung** credentials). EHAL-Com does not check or edit credentials. It shows live read/write and the contract UI for whichever backend is active:


| Backend        | Storage                                       | Contract UI on this page                                 |
| -------------- | --------------------------------------------- | ------------------------------------------------------ |
| Loxone         | `config/.env` (`LOXONE_IP` / `USER` / `PASS`) | **Signalliste** (qualified IDs · Pflicht/aktiviert · match · VO/VI export) |
| Home Assistant | optional `sign` / `boolean_invert` in `config.json` → `ehal.ha` | **Signalliste** + **HA YAML-Paket** download (`ENTITY_*` · periodic push · `status.json`) |
| OpenEMS        | `config.json` → `ehal.openems`                | **Signalliste** (credentials on Smarthome-Backend) |
| MQTT           | `config.json` → `ehal.mqtt`, login in `config/.env` | Broker state and ignored values, **Signalliste** with the state of every signal at the broker, **Export** of the topic contract (ZIP). Live-Schreiben and Schreibtest work after the setpoints were allowed on **Optimierer-Dienst**. Topics: [EHAL § MQTT](../referenz/ehal.md#mqtt) |


`ehal.backend` controls the live path in `main.py` (Loxone and HA: push inbox + `status.json`; OpenEMS: REST; MQTT: push inbox filled from the broker, setpoints published on it). Which backend choice makes sense when: [Choose Smarthome-Backend](../einrichtung/smarthome-backend-wahl.md).

## B) EHAL Wire (Fields, Units, Signals)

Overview of the **canonical EHAL wire fields** (the per-role matrix is in §C below). Adapters produce and consume these names between the hub and Earnie Core.


| Category               | Field                            | Required | Unit / sign convention                                                                                    |
| ------------------------ | ---------------------------------- | -------- | -------------------------------------------------------------------------------------------------------------- |
| Envelope                | `schema_version`                  | yes      | integer; wire version, current **4** |
| Envelope                | `ts`                               | yes      | ISO-8601 timestamp **with timezone** (UTC preferred)                                                          |
| Envelope                | `adapter_id`                       | yes      | stable adapter ID (e.g. `openems-lab`, `earnie-hems`)                                                             |
| Telemetry               | `sens_grid_power_active`           | yes      | **W**; `+` = grid **import**, `-` = **export**                                                                 |
| Live / binding          | `ess.{id}.sens_ess_soc`            | Live yes | **%**; 0…100; not on the plant telemetry document                                                              |
| Telemetry               | `sens_ess_power`                   | no*      | **W**; ESS sign **OpenEMS-aligned**: `+` = **discharge**, `-` = **charge**; *required per grid-tied house battery as `ess.{id}.sens_ess_power` (plant value is derived), optional otherwise |
| Telemetry (optional)    | `sens_evcs_active_power`           | no       | **W**; >= 0 (typically 0 when idle)                                                                            |
| Telemetry (optional)    | `sens_power_consumers`             | no       | **W**; house load; from a mapped hub channel if present, otherwise derived from grid/PV/ESS                  |
| Telemetry (optional)    | `get_grid_export_power_limit`      | no       | **W**; inbound max export from grid/HEMS (magnitude ≥ 0; negative/absent or ≥ 1 000 000 W = no cap) |
| Telemetry (optional)    | `get_ess_soc_min`                  | no       | **%**; discharge cut-off SoC (device config; used for planning when `limits_from_live`)             |
| Telemetry (optional)    | `get_ess_soc_max`                  | no       | **%**; charge cut-off SoC (device config; used for planning when `limits_from_live`)                |
| Telemetry (optional)    | `get_ess_max_charge_power`         | no       | **W**; device max charge power magnitude                                                           |
| Telemetry (optional)    | `get_ess_max_discharge_power`      | no       | **W**; device max discharge power magnitude                                                        |
| Telemetry (optional)    | `inv.{id}.sens_inv_power_ac`       | no       | **W**; per inverter; `+` = feeds the AC bus                                                        |
| Live / binding          | `inv.{id}.sens_inv_power_pv`       | yes*     | **W**; ≥ 0; *required when the inverter has attached PV; plant AC PV is derived (not on telemetry doc) |
| Telemetry (optional)    | `pv.{id}.sens_pv_production_active` | no      | **W**; ≥ 0; optional per-PV-system DC power on `pv_systems[].ehal_bindings`                                         |
| Telemetry (optional)    | `inv.{id}.get_inv_max_ac_power`    | no       | **W**; device AC rating magnitude                                                                  |
| Telemetry (optional)    | `inv.{id}.get_inv_max_pv_power`    | no       | **W**; DC/MPPT limit magnitude                                                                     |
| Setpoints (force)       | `set_ess_active_power`             | no*      | **W**; signed; OpenEMS-aligned: `+` = **discharge**, `−` = **charge**; omit for automatic mode (see [sign convention for `set_ess_active_power`](#sign-set_ess_active_power)) |
| Setpoints (limits)      | `set_ess_charge_power_limit`       | no*      | **W**; non-negative amount (true max. charge power)                                                            |
| Setpoints (limits)      | `set_ess_discharge_power_limit`    | no*      | **W**; non-negative amount (true max. discharge power)                                                         |
| Setpoints (limits)      | `set_grid_export_power_limit`      | no*      | **W**; non-negative max grid export (magnitude, like ESS limits); `0` = no export; unconstrained = plant maximum (per grid-tied inverter; fallback 1 000 000 W)  |
| Setpoints (limits)      | `inv.{id}.set_inv_ac_power_limit`  | no*      | **W**; max AC output of this inverter (magnitude ≥ 0); Live curtailment when plant `p_pv_curtail` > 0, else sticky rating |
| Setpoints (limits)      | `set_evcs_max_current`             | no*      | **A**; non-negative amount (EV charging target/max current)                                                    |
| Setpoints (mode)        | `set_ess_mode`                     | no*      | Sticky backend: always write; **0 = automatic**; battery only (export caps via `set_grid_export_power_limit`); OpenEMS ignores it. Signal list: **Pflicht** on Loxone with `control = full` |
| Setpoints (target)      | `set_ess_target_soc`               | no       | **%** (0–100); optional; hold (Entladesperre) = current SoC, forced charge/discharge = planned SoC at slot end plus a small buffer, automatic = 99; OpenEMS ignores it |
| Setpoints (device)      | `set_ess_min_soc`                  | no       | **%** (0–100, one decimal); optional device minimum SoC that holds the virtual reserve floor; written only on a change, daily cap `plant.ess_min_soc_max_writes_per_day` (default 6); the Live-Schreiben section shows the written value with its time, the value the device reports (`get_ess_soc_min`, marked when the device did not take it; until the first read-back after a write it says „noch keine Rückmeldung“) and today's writes; in a run without a write its table row says „Kein Schreiben nötig“ with the same values; OpenEMS ignores it |
| Setpoints (source)      | `ess.<id>.set_ess_source_select`   | no*      | **0** = grid pass-through, **1** = battery island; entity-scoped on physical `standby_backup` only; omit for house ESS / plant |
| Setpoints (extended)    | `set_evcs_mode`                    | no*      | Enum: `off` \| `pv` \| `now`; on Home Assistant a number (`off`=0 / `pv`=1 / `now`=2), published next to `set_evcs_max_current`; with „Sofort laden“ only the mode `now` is published (no current) |
| Capability flags        | `supports_ess_write`               | yes      | boolean; ESS setpoints may be written                                                                          |
| Capability flags        | `supports_evcs_current`            | yes      | boolean; `set_evcs_max_current` may be written                                                                  |
| Capability flags        | `supports_ess_source_select`       | no       | boolean; entity-scoped Quellenwahl (`ess.<id>.set_ess_source_select`) may be written                                 |
| Capability flags        | `supports_inv_power_limit`         | no       | boolean; `inv.{id}.set_inv_ac_power_limit` may be written                                                     |


A setpoint document must contain **at least one** of the setpoint fields. Omitted fields generally mean **"leave unchanged"** (partial updates are allowed). **Exception for sticky hubs (HA/Loxone):** sticky channels keep the last value — automatic is `set_ess_mode = 0`, not "setpoint power omitted". Full device roles including `get_*` / additional `sens_evcs_*` / `ess.{id}.*` / `inv.{id}.*`: see §C.

<a id="sign-set_ess_active_power"></a>

### Sign Convention for `set_ess_active_power`

This field is the **forced setpoint** for ESS active power. Unit on the EHAL wire: **watts**. Sign as with `sens_ess_power` (**OpenEMS-aligned**):

| Wire value (example)              | Meaning |
| ------------------------------------ | --------- |
| `set_ess_active_power = +2000`      | **Discharge** at 2 kW (battery → house / grid) |
| `set_ess_active_power = −1500`      | **Charge** at 1.5 kW (house / PV / grid → battery) |
| Field **omitted**                    | No force (automatic); OpenEMS then writes no `SetActivePowerEquals` |

**Do not confuse** this with the limit fields: `set_ess_charge_power_limit` and `set_ess_discharge_power_limit` are **non-negative amounts** (true maxima), not a sign for charge vs. discharge direction.

Adapters must translate hub-specific conventions to EHAL **at the boundary**. Most important differences:

| Backend | Wire / write | Note |
| ------- | ------------- | ----- |
| OpenEMS | `ess0/SetActivePowerEquals` | Same sign as EHAL (`+` discharge); value in **W** |
| Home Assistant | mapped entity | Value in **W**, EHAL sign; don't mix with evcc price limits |
| Loxone | `status.json` key `ess.<id>.set_ess_active_power` | Value in **kW**, **same sign** as EHAL (`+` discharge). Config/inverter must use the same sign. |
| Victron GX | device-dependent | Measurement channel reg. **842** is often `+` = charging — **invert** for EHAL. An ESS setpoint must be mapped per the respective ESS-mode-2/3 documentation. |

**Loxone live vs. setpoint:** when **reading** `sens_ess_power`, the adapter only converts kW → W; Loxone live already uses `+` = discharge like EHAL. When **writing** `set_ess_active_power`, only **W → kW** is converted; the sign stays EHAL (`+` = discharge). Config must therefore not invert the setpoint again.

Sticky backends: the hub keeps the last setpoint. Enable/automatic is `set_ess_mode = 0`, not "setpoint power = 0" or an omitted field alone. On Home Assistant (`control = full`) Earnie additionally publishes `set_ess_active_power = 0` when it returns to automatic, because the HA `number` would otherwise keep the last forced value.

## C) Combined Field List: EHAL, OpenEMS, evcc, Victron, Loxone

The following tables combine, per **device role**:

- the existing **EHAL fields**
- the currently used **OpenEMS channels**
- the corresponding **evcc attributes** (YAML view, not HA `entity_id`)
- **Victron GX / EVCS** via Modbus TCP (unit ID **100** = `com.victronenergy.system`; EVCS registers from **5000** on the charger)
- the **Loxone** side: qualified EHAL ID or VO/VI template title (VO title `Push_<id with dots as underscores>`, VI title `<id with dots as underscores>`), plus Loxone extras

Matching content is on **the same row**. Where a side currently has **no match**, the cell stays empty.

Column **type:** **measurement** = read (telemetry), **control value** = written (setpoint / enable), **capability** = adapter capability (no live channel).

Victron sources: [GX Modbus-TCP Manual](https://www.victronenergy.com/live/ccgx:modbustcp_faq), [ESS Mode 2/3](https://www.victronenergy.com/live/ess:ess_mode_2_and_3), [EVCS Modbus register list v3.8](https://www.victronenergy.com/upload/documents/EVCS-Modbus-TCP-register-list-v3.8.xlsx), HA mapping example [ha-modbus-manager Victron EVCS](https://github.com/TCzerny/ha-modbus-manager/blob/main/docs/README_victron_ev_charging_station.md).

### C.1 Plant (Grid / PV sum)

<a id="c1-inverter-grid-pv"></a>


| Area / meaning          | Type          | EHAL value name              | OpenEMS                       | evcc (YAML attribute) | Victron GX / EVCS (Modbus)                                                                                          | Loxone / Loxone extra                                   |
| -------------------------- | --------------- | ------------------------------ | -------------------------------- | ----------------------- | ------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------- |
| Grid power               | Measurement   | `sens_grid_power_active`      | `_sum/GridActivePower`          | `meters.grid.power`     | Unit 100 reg. **820–822** (`grid_power_l`*, W; `+` = import, `−` = export); alternatively grid meter **2600–2602**  | `grid.meter.sens_grid_power_active` (VO `Push_grid_meter_sens_grid_power_active`) |
| PV production (plant, derived) | derived  | — (no field; Σ `inv.{id}.sens_inv_power_pv` · η_inv) | `_sum/ProductionActivePower` (only when the inverter mapping is incomplete) | `meters.pv.power`       | Unit 100 reg. **850** (DC PV, W) resp. AC PV **808–813**; total is often the sum of DC+AC                          | none on `plant.ehal_bindings`; map PV per inverter, see [C.7](#c7-inverter-per-device) |
| Power to consumers        | Measurement   | `sens_power_consumers`        |                                   |                          |                                                                                                                       | `ehal_bindings.sens_power_consumers` (otherwise derived)    |
| Outside temperature       | Measurement   | `sens_temperature_outside`    |                                   |                          |                                                                                                                       | `Earnie_Aussentemperatur` / `plant.ehal_bindings`           |
| Absent / holiday          | Measurement   | `sens_absent_mode`            |                                   |                          |                                                                                                                       | `Earnie_Abwesend` / `plant.ehal_bindings` (0/1; OR with HK) |




### C.2 ESS (Battery)

**Per-battery mapping:** In EHAL-Com each mappable battery is its own entity (house batteries and **physical** powerstations). **Virtual** powerstations are omitted — they inherit the house ESS and have no EHAL bindings. Bindings are stored on `components.json` → `batteries[].ehal_bindings` as entity-scoped `ess.{slug}.sens_ess_soc` / `set_ess_*` / `get_ess_*` (slug = battery id). Quellenwahl is `ess.{slug}.set_ess_source_select` on physical `role: standby_backup` only (not on plant or house ESS). The plant row keeps grid/PV/load/export. SoC is entity-scoped only; a bare push `/ehal/telemetry/sens_ess_soc/…` is rejected. Loxone VO/VI titles carry the battery id (`Push_ess_<id>_…` / `ess_<id>_…`).

A battery belongs to an inverter via `batteries[].inverter_id`; the topology is `inverters[].ac_connection` (`grid_tied` | `island`). `island` means bus participation only (feeds attached loads, not the house AC bus) — not “off the grid”; AC input may be grid-fed.


| Area / meaning                  | Type          | EHAL value name                                              | OpenEMS                                       | evcc (YAML attribute)          | Victron GX / EVCS (Modbus)                                                                                              | Loxone / Loxone extra                                        |
| ---------------------------------- | --------------- | ---------------------------------------------------------------- | --------------------------------------------- | --------------------------------- | ----------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------- |
| Battery SoC                      | Measurement   | `ess.{id}.sens_ess_soc`                                          | `ess0/Soc` or `_sum/EssSoc`                   | `meters.battery.soc`             | Unit 100 reg. **843** (`battery_soc`, %)                                                                                | `ess.{id}.sens_ess_soc` (VO `Push_ess_<id>_sens_ess_soc`)        |
| Battery power                    | Measurement   | `sens_ess_power`                                                 | `ess0/ActivePower` or `_sum/EssActivePower`; hybrid: `ess0/DcDischargePower`   | `meters.battery.power`           | Unit 100 reg. **842** (W; Victron: `+` = charging, `−` = discharging → **invert sign** for EHAL)                        | `ess.{id}.sens_ess_power` (VO `Push_ess_<id>_sens_ess_power`)     |
| ESS SOC-Min (device cut-off)     | Input value   | `get_ess_soc_min`                                                | *(optional / absent)*                         |                                    | Huawei LUNA **47082** (U16, gain 10)                                                                                    | `Earnie_Batterie_SOC_Min`                                  |
| ESS SOC-Max (device cut-off)     | Input value   | `get_ess_soc_max`                                                | *(optional / absent)*                         |                                    | Huawei LUNA **47081** (U16, gain 10)                                                                                    | `Earnie_Batterie_SOC_Max`                                  |
| ESS max charge power (device)    | Input value   | `get_ess_max_charge_power`                                       | *(optional / absent)*                         |                                    | Huawei LUNA **37046** (U32 W, read-only capability); **not** 47075 or any value Earnie writes ([ehal.md](../referenz/ehal.md#get_ess_-limits-device-capability-only-never-an-earnie-setpoint)); HA: never the `number` bound to the charge limit | `Earnie_Batterie_Max_Ladeleistung` kW → EHAL W           |
| ESS max discharge power (device)| Input value   | `get_ess_max_discharge_power`                                    | *(optional / absent)*                         |                                    | Huawei LUNA **37048** (U32 W, read-only capability); **not** 47077 or any value Earnie writes — a read-back 0 locks the battery; HA: never the `number` bound to the discharge limit | `Earnie_Batterie_Max_Entladeleistung` kW → EHAL W        |
| Write ESS setpoint power         | Control value | `set_ess_active_power` (**W**; `+` discharge, `−` charge)       | `ess0/SetActivePowerEquals` (same sign, W)    |                                    | (device-dependent; Victron measurement often `+` charging → invert; not the evcc price limit)                          | `ess.{id}.set_ess_active_power` (VI `ess_<id>_set_ess_active_power`; kW, **same** EHAL sign) |
| Write ESS charge limit           | Control value | `set_ess_charge_power_limit`                                     | `ess0/SetActivePowerGreaterOrEquals`          |                                    | ESS mode 2 unit 100 reg. **2705** (`system_max_charge_current`, A) resp. on/off **2701** (no 1:1 W limit like OpenEMS)  | `ess.{id}.set_ess_charge_power_limit` (VI `ess_<id>_set_ess_charge_power_limit`) |
| Write ESS discharge limit        | Control value | `set_ess_discharge_power_limit`                                  | `ess0/SetActivePowerLessOrEquals`             |                                    | ESS mode 2 unit 100 reg. **2704** (`ess_max_discharge_power`, W)                                                        | `ess.{id}.set_ess_discharge_power_limit` (VI `ess_<id>_set_ess_discharge_power_limit`) |
| Control command battery / Huawei | Control value | `set_ess_mode (0 = automatic / 1 = forced charge / 2 = forced discharge)` | *(ignored)*                          |                                    | See ESS mode 2/3 ESS write capability                                                                                   | `ess.{id}.set_ess_mode` (VI `ess_<id>_set_ess_mode`)              |
| ESS write capability             | Capability    | `supports_ess_write`                                             | derived adapter capability                    | derived adapter capability        | ESS mode 2/3 (reg. **2700+** / mode 3 VE.Bus setpoints); see ESS Mode 2/3 Manual                                        | derived from the activated `ess.{id}.set_ess_*` fields            |
| Huawei force (optional)          | Plant config  | `plant.ha_ess_force` (`driver: huawei_solar`, `device_id`, `duration_min`) | — | `huawei_solar.forcible_charge` / `forcible_discharge` / `stop_forcible_charge` | Elevate permissions in the integration; use when no `set_ess_active_power` entity exists | — |

**Battery `control` vs mapping:** If `components.json` → `batteries[].control` is `full` but neither `set_ess_active_power` nor `ha_ess_force` is configured (or `limits_only` without both limit entities), EHAL-Com shows a warning. `read_only` needs no ESS write functions.




### C.3 EVCS (Wallbox / EV)


| Area / meaning             | Type          | EHAL value name                                                | OpenEMS                                       | evcc (YAML attribute)             | Victron GX / EVCS (Modbus)                                          | Loxone / Loxone extra                                                 |
| ------------------------------ | --------------- | ------------------------------------------------------------------ | ---------------------------------------------- | -------------------------------------- | ----------------------------------------------------------------- | --------------------------------------------------------------------- |
| Wallbox charging power        | Measurement   | `sens_evcs_active_power`                                          | `<component>/ActivePower` or `…/ChargePower` per wallbox | `chargers.wallbox.power`              | EVCS reg. **5014** (`Power`, W); optional phases **5011–5013**    | `evcs.<Wallbox>.sens_evcs_active_power` / EFM load                      |
| EV connected                  | Measurement   | `sens_evcs_connected`                                              |                                                 | binary_sensor.evcc_lab_connected      | EVCS reg. **5015** status `> 0` resp. binary `EV Connected`       | `evcs.<Wallbox>.sens_evcs_connected`                                    |
| EV current SOC                | Measurement   | `sens_evcs_soc_act`                                                |                                                 | sensor.evcc_lab_vehicle_soc           | (AC EVCS typically doesn't provide a vehicle SoC)                  | `ev.<EV>.sens_evcs_soc_act`                                             |
| EV nominal current (readable) | Input value   | `get_evcs_nominal_current`                                         |                                                 |                                         | EVCS reg. **5017** max. charge current (A; power = f(A, phases, V)) | `evcs.<Wallbox>.get_evcs_nominal_current`                               |
| Car reports plugged in        | Measurement   | `ev.<Kennung>.sens_ev_connected` (dynamic wallbox assignment)      |                                                 | vehicle integration, e.g. `binary_sensor.<car>_plugged` |                                                                     | `ehal_bindings` of the EV                                               |
| Car charge power              | Measurement   | `ev.<Kennung>.sens_ev_charge_power` (W; test charge)               |                                                 | vehicle integration, e.g. `sensor.<car>_charge_power`   |                                                                     | `ehal_bindings` of the EV                                               |
| EV battery capacity           | Measurement   | `sens_evcs_bat_capacity`                                           |                                                 | sensor.evcc_battery_capacity          |                                                                     | `ev.<EV>.sens_evcs_bat_capacity`                                        |
| Write wallbox max current     | Control value | `set_evcs_max_current`                                              | per wallbox `<component>/SetChargePowerLimit` in the binding (A→W in the adapter) | `chargers.wallbox.maxcurrent`         | EVCS reg. **5016** (`Charging Current Setpoint`, A)                | `evcs.<Wallbox>.set_evcs_max_current` (VI `evcs_<Wallbox>_set_evcs_max_current`) |
| EV charging mode              | Control value | `set_evcs_mode` (`off=0` / `pv=1` / `now=2` / `minpv` = n/a)       |                                                 |                                         |                                                                     |                                                                        |
| EV deadline / ready-by time   | Input value   | `get_evcs_ready_by_time`                                            |                                                 |                                         |                                                                     | AlarmClock designation; push inbox: Tna text, or a number              |
| EVCS write capability         | Capability    | `supports_evcs_current`                                             | derived adapter capability                     | derived adapter capability             | yes (incl. **5016**, **5010** enable, **5009** mode)                | when `set_evcs_max_current` is activated                                |
| SOC charge target             | Input value   | `get_evcs_limit_soc`                                                |                                                 | number.evcc_lab_limit_soc              |                                                                     | `Earnie_EAuto_LimitSOC` / `ehal_bindings.get_evcs_limit_soc`             |
| SOC min immediate             | Input value   | `get_evcs_soc_min_immediate`                                        |                                                 |                                         |                                                                     | `Earnie_EAuto_SOCMinSofort` / `ehal_bindings.get_evcs_soc_min_immediate` (≤0 = inactive) |

Charger fields carry the wallbox's Kennung (`evcs.<Wallbox>.*`), vehicle fields the EV's (`ev.<EV>.*`). After the migration to data model 6 each wallbox has the Kennung of its EV, so the IDs stay the same.

With **dynamic wallbox assignment** (several EVs, several wallboxes), every wallbox a dynamically assigned EV may use has its own row **Wallbox …** in the mapping with the charger fields (`evcs.<Wallbox>.*`, stored in `components.json`); `sens_evcs_connected` is required there. The row of the dynamically assigned EV shows only the vehicle fields, among them **Auto meldet angesteckt** (car reports plugged in) and **Auto-Ladeleistung** (car charge power) for plug matching and the test charge ([Dynamische Zuordnung](../konfiguration/flexible-verbraucher.md#dynamische-zuordnung-mehrere-autos-mehrere-wallboxen)).




### C.4 Other Consumers (Stub)

Live operation runs via the house-profile consumer bindings. Role template: `share/ehal/roles/consumer.json`. **Heat pump** → [C.5](#c5-heat-pump-stub); **Pool** → [C.6](#c6-pool--swimspa-stub).

The role template uses `flex.{hk_id}.sens_power_act` / `flex.{hk_id}.set_enable`; stored bindings and exchange IDs use the namespace of the consumer type (`consumer.{slug}.*`, `heatpump.{slug}.*`, `pool.{slug}.*`). Entity-scoped `flex.{slug}.*` keys are accepted on read; the configuration migration `dm4.consumer_flex_bindings` rekeys them. **Live-Lesen** shows the same qualified IDs. For meter IDs `zaehler_<slug>`, the Kennung has no prefix (example: `consumer.trockner.sens_power_act`).

**VO push telemetry:** Loxone Virtual Outputs call `GET /ehal/telemetry/<qualified-EHAL-ID>/<v>` on the daemon port (default **8541**), with optional token via `?t=`, header, or address prefix `/t/<token>`. When `EARNIE_PUSH_TOKEN` (alias `EARNIE_PILOT_PUSH_TOKEN`) is set, the token is required; when unset, Earnie accepts open LAN push. All pushable `sens_*` / `get_*` fields — including meter energy counters (`sens_pv_energy`, `grid.meter.sens_grid_energy_*`, `consumer.*.sens_energy_*`, `ess.*.sens_ess_energy_charge` / `_discharge`) — read from the push inbox. Battery template: generated `VO_Earnie_Batterie_<id>.xml` (Signalliste export). **Writes** are push-only via `status.json` under qualified Check keys. See [Loxone Signals](../referenz/loxone-signals.md).


| Area / meaning        | Type          | EHAL value name (stub)             | OpenEMS | evcc (YAML attribute) | Victron GX / EVCS (Modbus) | Loxone / Loxone extra                        |
| ------------------------ | --------------- | ------------------------------------- | ------- | ------------------------ | ----------------------------- | ------------------------------------------------ |
| Flex power / state      | Measurement   | `consumer.{slug}.sens_power_act`     |         |                           |                                | `Earnie_Verbraucher_Leistung` or EFM load        |
| Flex consumer active    | Measurement   | `consumer.{slug}.sens_consumer_active` |       |                           |                                | `Earnie_Verbraucher_<Slug>_Aktiv` (digital 0/1; reserve release) |
| Flex enable             | Control value | `consumer.{slug}.set_enable`         |         |                           |                                | `Earnie_Verbraucher_Freigabe`                     |




### C.5 Heat Pump (Stub)

Role template: `share/ehal/roles/heatpump.json`. Greenfield prefix `Earnie_Waermepumpe_*`. In live operation typically a `thermal_annual` consumer (e.g. `wp_heating`).


| Area / meaning              | Type          | EHAL value name (stub / wire) | OpenEMS | evcc | Victron | HA / Loxone |
| ------------------------------ | --------------- | -------------------------------- | ------- | ---- | ------- | ----------------------------------------------- |
| Heat pump power               | Measurement   | `heatpump.{slug}.sens_power_act` |        |      |         | HA power entity / `Earnie_Waermepumpe_Leistung` or EFM |
| Heat pump enable              | Control value | `heatpump.{slug}.set_enable`    |         |      |         | HA switch/input_boolean / `Earnie_Waermepumpe_Freigabe` |
| SG-Ready state requested (2/3/4) | Control value | `heatpump.{slug}.set_sg_ready_state` |    |      |         | HA input_number/number / `Earnie_Waermepumpe_SG_Ready_Soll` |
| Store charge target (°C, 0 = none) | Control value | `heatpump.{slug}.set_temperature_heat_storage_target` | | |   | HA input_number/number / `Earnie_Waermespeicher_Ladeziel` |
| Room offset (K, 0 = none)     | Control value | `heatpump.{slug}.set_temperature_room_offset` | |  |         | HA input_number/number / `Earnie_Raum_Offset` |
| Heat storage `T_eq`           | Measurement   | `sens_temperature_heat_storage` |         |      |         | HA °C sensor / `Earnie_Waermespeicher_Temp_eq` |
| Heat storage `T_low`          | Measurement   | `sens_temperature_heat_storage_low` |     |      |         | HA °C sensor (bottom) / `Earnie_Waermespeicher_Temp_low` |
| Heat storage top sensor       | Measurement   | `sens_temperature_heat_storage_top` |     |      |         | HA °C sensor (top) / `Earnie_Waermespeicher_Temp_top` |
| Store setpoint of the controller | Parameter  | `get_temperature_heat_storage_setpoint` | |      |         | HA °C sensor / `Earnie_Waermespeicher_Soll` |
| Store tolerance of the controller | Parameter | `get_temperature_heat_storage_tolerance` | |     |         | HA K sensor / `Earnie_Waermespeicher_Toleranz` |
| Store maximum                 | Parameter     | `get_temperature_heat_storage_max` |      |      |         | HA °C sensor / `Earnie_Waermespeicher_Temp_max` |
| Operating mode (0–6)          | Measurement   | `sens_operating_mode`           |         |      |         | HA sensor / `Earnie_Waermepumpe_Betriebsart` |
| SG-Ready state applied (1–4)  | Measurement   | `sens_sg_ready_state`           |         |      |         | HA sensor / `Earnie_Waermepumpe_SG_Ready` |
| Thermal power                 | Measurement   | `sens_heat_power`               |         |      |         | HA power entity / `Earnie_Waermepumpe_Waermeleistung` (kW) |
| Source temperature during operation (held by the backend at standstill) | Measurement | `sens_temperature_source` |  |      |         | HA °C sensor / `Earnie_Waermepumpe_Temp_Quelle` |
| Hot-water tank / comfort minimum | Measurement / Parameter | `sens_temperature_dhw` / `get_temperature_dhw_min` | | | | HA °C sensors / `Earnie_Warmwasser_Temp` / `_min` |
| Room temperature / setpoint   | Measurement / Parameter | `sens_temperature_room` / `get_temperature_room_setpoint` | | | | HA °C sensors / `Earnie_Raum_Temp` / `_Soll` |
| Solar heat meter, total energy | Measurement | `sens_heat_energy_solar` | | | | HA energy entity / `Earnie_Solarthermie_Energie` (kWh) |
| Solar circuit thermal power   | Measurement   | `sens_heat_power_solar`         |         |      |         | HA power entity / `Earnie_Solarthermie_Leistung` (kW) |
| Collector temperature         | Measurement   | `sens_temperature_collector`    |         |      |         | HA °C sensor / `Earnie_Solarthermie_Temp_Kollektor` |


Notes: entity-scoped — VI = enable from Earnie (`heatpump.{slug}.set_enable` in the check); VO = optional push `heatpump.{slug}.sens_power_act` plus store temps. Outside temperature only on the plant (`sens_temperature_outside`, see C.1) — not on the heat-pump VO. There is no target-kW Merker for the heat pump. Recipe: `share/loxone/recipes/heatpump.json`; VO: `VO_Earnie_Waermepumpe.xml`.

**Operating state:** `set_sg_ready_state` is an optional write next to the required enable: `3` where the plan runs the heat pump (charge to setpoint + `heat_storage.boost_k`), else `2`. With COP points in the heating system a planned run on a negative buy price or on curtailed PV surplus is sent as `4` (forced charge up to the maximum). The HA package's watchdog sets it to `2` when `status.json` is unreachable; Loxone needs the same in its fallback logic.

**Store charge target:** `set_temperature_heat_storage_target` is an optional write: the planned end temperature of the present run (between setpoint and setpoint + boost, capped by the reported maximum), `0` when the plan does not run the heat pump now. The HA watchdog sets it to `0`.

**Room offset:** `set_temperature_room_offset` is an optional write: the planned room temperature one hour ahead minus the target temperature, inside the house's comfort band, `0` without a planned building level. It needs `sens_temperature_room` (the mean of the participating rooms); with only the offset mapped, the mapping page warns. The HA watchdog sets it to `0`. Details: [Gebäude als Speicher](../konfiguration/flexible-verbraucher.md#haus-wärme-gebäude-als-speicher).

**Feedback:** the rows from the top sensor down are optional and read-only; Live-Lesen lists them for every `thermal_annual` consumer as `heatpump.{slug}.<field>`. With setpoint and tolerance both mapped, Live plans with the controller's store band instead of `heat_storage.setpoint_c` / `tolerance_c`; the mapping page warns when only one of the two is mapped. The other fields are only recorded.

**Source temperature:** `sens_temperature_source` is the source temperature (brine, ground water) while the compressor runs. With COP points in the heating system, Live uses it for the efficiency of the heat pump, held over the horizon. A sensor in the source circuit shows the source only during operation, so the backend sends the mean over the run after a settling time, freezes it at the stop and holds it until the next valid run ("running" = electric power above a threshold, not the controller's request). Earnie uses the value as reported and does not filter it. Details: [Rückmeldesignale der Heizung](../konfiguration/flexible-verbraucher.md#haus-wärme-rückmeldesignale).

**Heat storage:** stratified tanks must expose energy-equivalent `T_eq` (volume-weighted mean) as `sens_temperature_heat_storage`, plus raw bottom sensor `T_low` as `sens_temperature_heat_storage_low`. Do not bind a single top-layer sensor as the store temperature. On HA, activate both fields on the `thermal_annual` consumer (same entity-scoped activation keys as Loxone) and fill the two temperature entities into the matching `ENTITY_*` placeholders of the YAML package. Operator guide: [waermespeicher-schichtung-teq.md](../konfiguration/waermespeicher-schichtung-teq.md).

<a id="c6-pool--swimspa-stub"></a>

### C.6 Pool (Stub)

Covers heating + filter. Two live entities: heat (`daily_target_source: thermal`) and filter (`loxone_remaining_hours`). Greenfield prefix `Earnie_Pool_*` / `Earnie_Pool_Filter_*`. Recipe: `share/loxone/recipes/pool.json`.


| Area / meaning              | Type          | EHAL value name (stub)                     | OpenEMS | evcc | Victron | Loxone / Loxone extra                                             |
| -------------------------------- | --------------- | ---------------------------------------------- | ------- | ---- | ------- | ---------------------------------------------------------------- |
| Pool total power               | Measurement   | `pool.{slug}.sens_power_act`                  |         |      |         | `Earnie_Pool_P_act` or EFM load (case B: heating+filter+jets)     |
| Pool heating enable             | Control value | `pool.{slug}.set_enable`                       |         |      |         | `Earnie_Pool_Freigabe`                                             |
| Pool current temperature        | Measurement   | `sens_temperature_water`                       |         |      |         | `Earnie_Pool_Temp_Ist`                                              |
| Pool target temperature         | Input value   | `get_temperature_water_setpoint`               |         |      |         | `Earnie_Pool_Temp_Soll`                                             |
| Temperature tolerance           | Input value   | `get_temperature_tolerance_c`                  |         |      |         | `Earnie_Pool_Temp_Toleranz`                                         |
| Heating active                  | Measurement   | `sens_heating_active`                          |         |      |         | `Earnie_Pool_Heizung_aktiv`                                         |
| Filter target hours             | Input value   | `get_filter_remaining_hours`                   |         |      |         | `Earnie_Pool_Filter_Sollstunden`                                    |
| Filter enable                   | Control value | `pool.{slug}.set_enable` (filter entity)       |         |      |         | `Earnie_Pool_Filter_Freigabe`                                       |
| Filter running (binary)         | Measurement   | `sens_filter_active`                           |         |      |         | `Earnie_Pool_Filter_aktiv`                                          |
| Native filter start hour        | Input value   | `get_filter_native_start_hour`                 |         |      |         | `Earnie_Pool_Filter_NativeStart`                                    |
| Native filter duration          | Input value   | `get_filter_native_duration_hours`             |         |      |         | `Earnie_Pool_Filter_NativeDauer`                                    |


Notes: outside temperature only on the plant (`sens_temperature_outside`, see C.1). The chart may subtract filter power via `subtract_consumer_ids` (not an EHAL field). entity-scoped: `VI_Earnie_Pool` (enables), `VO_Earnie_Pool` (telemetry) from the Signal-list export. **VI Check:** qualified IDs (`pool.{slug}.set_enable`, `pool.pool_filter.set_enable`, …). `status.json` publishes qualified Check keys only.

**EHAL-Com mapping:** filter fields (`get_filter_remaining_hours`, `pool.pool_filter.sens_power_act`, `sens_filter_active`, native start/duration, enable) are mapped on the house-profile consumer `pool_filter` under `ehal_bindings`. Without `pool_filter` Earnie plans no filter runs. Without a mapping, the filter stays inactive.

### C.7 Inverter (per device)

<a id="c7-inverter-per-device"></a>

Bindings live on `inverters[].ehal_bindings` as entity-scoped `inv.{id}.*` (id = inverter Kennung). Optional; role template `share/ehal/roles/inverter.json`. Built-in inverters (`owned_by`) share a physical device with an ESS: map both Kennungen to that device's entities. Optional per-PV-system power: `pv.{id}.sens_pv_production_active` on `pv_systems[].ehal_bindings`. See also [Inverter topology](../referenz/ehal.md#inverter-topology-inverters-27l) in `ehal.md`.


| Area / meaning | Type | EHAL value name | OpenEMS | evcc | Victron GX | Loxone / Loxone extra |
| --- | --- | --- | --- | --- | --- | --- |
| Inverter AC power | Measurement | `inv.{id}.sens_inv_power_ac` | `ess0/ActivePower` / PV-inverter `…/ActivePower` | | TBD | `Earnie_WR_Leistung_AC` |
| Inverter PV input power | Measurement | `inv.{id}.sens_inv_power_pv` | `charger0/ActualPower` | | TBD | `Earnie_PV_Leistung` |
| Inverter max AC power (device) | Input value | `inv.{id}.get_inv_max_ac_power` | `ess0/MaxApparentPower` | | | `Earnie_WR_Max_AC` |
| Inverter max PV input (device) | Input value | `inv.{id}.get_inv_max_pv_power` | *(optional / absent)* | | | `Earnie_WR_Max_PV` |
| Write inverter AC limit | Control value | `inv.{id}.set_inv_ac_power_limit` | PV-inverter `…/ActivePowerLimit` | | | `Earnie_WR_Limit_AC` |
| Inverter limit write capability | Capability | `supports_inv_power_limit` | derived adapter capability | derived | | derived from the activated `inv.{id}.set_inv_ac_power_limit` |

Inverter `control` vs mapping: `full` needs `set_inv_ac_power_limit`; `limits_only` / `read_only` need no inverter write. EHAL-Com warns like for ESS. Curtailment write: lower limit only when plant `p_pv_curtail[t0] > 0` (allocated by PV forecast); otherwise write rating to release sticky backends.

<a id="ehal-com"></a>

## Page Sections

Top to bottom, the page shows:

1. The path of the active configuration, the Betrieb lock notice (while it applies), and the result of the **live topology check**. A rejected topology appears as the error `Live-Topologie abgelehnt: …`; an unreadable one as a warning.
   Below it, the warning **Zählerstände zu grob — bitte handeln** when an energy counter (PV, grid or a consumer) reported only steps above 0.01 kWh, e.g. whole kWh, in the last day. Such a counter would put a whole step (1 kWh = 4 kW) into one quarter hour and 0 into the others, so Earnie uses the power mean for that channel instead (see [Charts](charts.md)). The fix: send the counter with 3 decimals — Loxone Virtual Output command `<v.3>` instead of `<v>`; if the value already arrives as `…000`, the counter in Loxone itself counts whole kWh. The warning goes once the counter counts finely again. The optimizer log warns once per channel and start.
   Next to it, the warning **Zähler passt nicht zur Leistung — bitte prüfen** when, in the last day, a PV or consumer counter's quarter-hour power differed from the measured power mean by more than 0.5 kW and by more than half of the larger value. It lists both values per counter. Usually the counter carries the wrong register, e.g. a hybrid inverter's total yield (counts battery discharge) instead of the PV yield. For such quarter hours Earnie uses the power mean (see [Charts](charts.md)). The fix: check which counter feeds the value, or stop sending the energy field. The warning goes once counter and power match again in a quarter hour with enough samples; a quarter hour with fewer than 10 samples or more than 90 s without a sample (restart) neither raises nor clears it.
   With MQTT, the messages about the broker come next, above Live-Lesen:
   - Setpoints are not allowed yet (Earnie reads and plans, but does not control the plant).
   - Error when the `ehal.mqtt` settings are invalid; warning when no login is set; warning when the optimizer service is not running (only the service connects to the broker). With invalid settings or a stopped service, no connection state follows.
   - Connection state: connected (broker, since when, topic prefix), being set up, not reported yet, or no connection with the reason.
   - Warning when the broker refused state and plan or prices, so that Earnie no longer sends or removes them; the text names the remedy.
   - Ignored values: unreadable and retained values (warnings); received but not activated, and topics without a valid EHAL ID (notes).
2. **Live-Lesen** (Live Read) and **Live-Schreiben** (Live Write), including the **Schreibtest** expander.
3. For Home Assistant: **HA Push-Carrier** / **YAML-Paket** download.
4. **Signalliste** (all backends) — contract table and export.

### Optimizer service and write mode

EHAL-Com has no status bar of its own. Write mode and service state live on **Optimierer-Dienst** (same navigation section):

- **Silent-Modus** toggle (section *Schreibzugriffe*): when on, the optimizer does not write setpoints to the hub.
- **Status**, **PID**, **Lock**, and **Letzter Optimierungslauf**: state of the optimizer service (`main.py`) and the age of its last run.

Setpoints reach the hub only in **Loud mode while the service is running**. Loud mode with a stopped service writes nothing. Switching to Silent releases the last setpoints once (battery automatic without forced power, heat pump normal operation; EV and enables stay); the same happens when no run completes for 20 minutes. With MQTT, EV and enables are no longer repeated after 20 minutes without a run, while the device minimum SoC (`set_ess_min_soc`) the last run decided is repeated without a time limit as long as the service controls the battery. MQTT setpoints need one confirmation before the first use; until then the status line shows `Backend MQTT - Optimierer läuft und liest, Sollwerte sind noch nicht freigegeben (Seite Optimierer-Dienst)`. When setpoints do not reach the broker (no connection, or not before the next run), it shows `Loud-Modus - Optimierer läuft, sendet über MQTT derzeit aber keine Sollwerte`. See [Betrieb](../einrichtung/betrieb.md) (in German). EHAL-Com shows the outcome of the last run: **Live-Schreiben** reports `Silent-Modus beim letzten Lauf …` when that run was silent. If a Loud run stored no write records, it shows a warning instead and lists the planned setpoints, not the written ones. On Loxone, a caption at the top shows when the Miniserver last called Earnie (`Letzter Aufruf vom Miniserver`).

### Live Read

Only `sens_*` and `get_*` (measurements / inputs). The table lists **all** expected EHAL fields (plant + batteries + inverters + consumers); without a binding **and** without a usable push resolve, Status is **Kein Mapping** (no mapping). Live tables group by role label (including **Wechselrichter** for `inv.{id}.*`). Columns:

| Column (UI label)      | Meaning |
| ---------------------- | ------- |
| `EHAL-Feld` (EHAL field) | Exchange EHAL ID (qualified where that is the wire form). |
| `Wert` (value)         | Hub/raw side (Loxone push/check value with hub unit when known). Same header on HA/OpenEMS: filled only when reverse conversion is possible, else `—`. |
| `Wert (EHAL)`          | Value in EHAL units (Loxone: after role-registry conversion; HA push: already canonical on the wire). `—` when no conversion path exists. |
| `Status`               | `OK`, `Warnung`, error states, or `Kein Mapping`. For push backends also push-state strings (`0 angenommen (verstummt)`, `0 (gehalten)`, `Zuletzt bekannt (gehalten)`, …). |
| `Detail`               | Error text (empty when OK); optional empty rows may show a fallback hint. |
| `Zuletzt gelesen` (last read) | Pull rows: timestamp of the query. Push rows: the inbox `last_ts` (local clock), i.e. when the hub last pushed; `—` when the signal was never received. |

**Units:** from role `loxone` / `openems` blocks in `share/ehal/roles/*.json` (HA: EHAL wire units; conversion happens in the carrier YAML Jinja) — not hard-coded in the UI. Every value cell shows its unit as a suffix when known.

**Row colours (additive; Status stays authoritative):** black/default = mandatory fresh OK; gray = optional; blue = cached held; yellow = outdated/assumed/warning; red = no mapping or read error.


**Loxone:**

- **Source:** pushable `sens_*` / `get_*` come from the VO inbox. A present binding key with an empty value reads via the qualified EHAL ID (push-only).
- **Kein Mapping** means unbound only — not “value is 0”.
- **Freshness:** a last-known value within 5 minutes counts as **OK** (`Zuletzt bekannt …`). A missing push, or a last-known value older than 5 minutes, shows as **Warnung** in Live-Lesen and in the startup verify — not as a hard error.
- **Startup:** on `main.py` start, Earnie hydrates `runtime/loxone_push_inbox.json`, starts the VO HTTP listener, and waits for the push link (up to ~40 s when `EARNIE_PUSH_TOKEN` or its alias `EARNIE_PILOT_PUSH_TOKEN` is set). It then runs loxone-verify.
- **Grid meter:** rows are always `grid.meter.*`, never bare `sens_grid_*` / `get_grid_*`. Storage keys on `plant.ehal_bindings` may stay bare.
- **ESS:** when EHAL-mappable batteries exist, the rows are only `ess.<id>.*`; bare plant `sens_ess_*` / `get_ess_*` are omitted. A plant without EHAL-mappable batteries shows bare plant ESS rows.
- **Plant PV:** there is no plant PV row; PV shows per inverter (`inv.<id>.sens_inv_power_pv`) and, where mapped, per PV system (`pv.<id>.sens_pv_production_active`).
- **Plant fields that stay bare:** optional `sens_power_consumers`, `sens_temperature_outside`, `sens_absent_mode`, and `sens_pv_energy`.
- **Consumers** use qualified EHAL IDs: EV → `evcs.{id}.*` / `ev.{id}.*`; flex power → `consumer.{slug}.sens_power_act` (or `heatpump.*` / `pool.*` by type); domain temperatures under the same namespace. No `set_*` fields or enables appear in Live-Lesen.
- **`get_evcs_ready_by_time`:** Text of the AlarmClock output (Tna, `Morgen, 07:00`), or a number (Unix or Loxone time). On Loxone and MQTT the last received time stays valid until it is over, also without repeats; on Home Assistant it counts as switched off after 5 minutes without a value.
- **Counters:** numeric counters (Loxone epoch since 2009-01-01) are converted to Unix time and shown in readable local form in the `Wert` column (`YYYY-MM-DD HH:MM:SS (unix …)`).

**HA:** Live read/write uses the same push inbox + `GET /ehal/status.json` as Loxone. Telemetry on the wire is canonical EHAL units (carrier converts in HA). Fill `ENTITY_*` in the downloaded YAML and keep the periodic push cadence (default 10 s) — see [push cadence](../referenz/loxone-signals.md#push-cadence-sb-neutral). Derived house load: `—(derived)`. Optional caption for live power in kW.

**OpenEMS:** Live-Lesen uses the OpenEMS adapter channels (`sens_*` / `get_*` in the table).

**MQTT:** Live-Lesen shows the values received on `<base>/telemetry/<EHAL-ID>`, in EHAL units.

Units and signs: see §B. Full role matrix: §C.

### Live Write

`set_*` fields (plant / EV) as well as flex **enable** (`consumer|heatpump|pool.<slug>.set_enable`, `evcs.<id>.set_evcs_*`). The grid export write is `grid.meter.set_grid_export_power_limit`. With entity-scoped batteries, bare plant `set_ess_*` fields are omitted in favour of `ess.<id>.*` (source selection, *Quellenwahl* = `ess.<id>.set_ess_source_select`, on physical `standby_backup` only).

The table lists **all** expected write fields. Values and success come from the last `main.py` run (`runtime/optimizer_run_state.json`). Unmapped rows have an empty mapping column. Columns:

| Column (UI label)      | Meaning |
| ---------------------- | ------- |
| `EHAL-Feld` (EHAL field) | Qualified EHAL ID of the `set_*` field, for example `consumer.<slug>.set_enable`. |
| `Mapping auf Loxone` / `Mapping auf Home Assistant` / `Mapping auf OpenEMS` / `MQTT-Topic` | Activation / channel column (title follows the active backend). For push backends the binding key may be present with an empty hub name; empty if not activated. MQTT: the topic `<base>/set/<EHAL-ID>`, `—` if not activated. |
| `Wert`                 | EHAL / internal setpoint (with EHAL unit). Loxone loud traces that store hub units are normalized here. |
| `Wert (Hub)`           | Value after conversion to hub units (what is published / mirrored). `—` when no conversion path exists. |
| `Erfolg` (success)     | `Ja` / `Nein`; Loxone rows can also show `Übersprungen` (skipped). |
| `Gesendet um` (sent at) | Timestamp. |
| `Meldung` (message)    | Error text or silent-mode note. |


- **Loxone:** trace `loxone_writes` (IO name is traced back to the EHAL field); silent: planned setpoints from `loxone_sent` with status "not sent".
- **HA:** setpoints published to `status.json` (qualified keys); Schreibtest success = published ledger + HA (or test client) fetched `status.json` (`published_fetched_at`). Error banner from `runtime/ehal_write_error.json`.
- **OpenEMS:** `ehal_writes` (field, value, success, time, message); error banner from `runtime/ehal_write_error.json`.
- **MQTT:** setpoints published on `<base>/set/<EHAL-ID>`. `Erfolg` is `Nein`, with the reason in `Meldung`, when the setpoint could not go to the broker. `Ja` does not show that the smarthome received it, see [Match with MQTT](#match-with-mqtt).

### Schreibtest

Under **Live-Schreiben**, the **Schreibtest** expander lists all activated write fields (plant, entity-scoped `ess.{slug}.set_*`, EV, flex enable, heat pump). Enable **Senden** per row, set values, then write. A written value holds only until the next cycle publishes the plan (at most 15 minutes). Optional **Auto-Roundtrip**: for Loxone and HA, success = published into the ledger + hub `status.json` callback `fetched_at` (no hub value echo); for MQTT, success = the broker confirmed the value.

**Preconditions**

- Silent mode **off** (same gate as the daemon). While silent mode is on, the buttons are disabled.
- MQTT: setpoints allowed on **Optimierer-Dienst**.
- Rows are all mapped Live-Schreiben fields, including `ess.<id>.set_ess_source_select`, `set_evcs_mode`, and flex `set_enable`.
- A confirmation dialog precedes every live write.

**Limits (useful / safe values)**

| Field | Range |
| ----- | ----- |
| `set_ess_charge_power_limit`, `set_ess_discharge_power_limit` | `0 … max_power_kw` (sent as W on the wire) |
| `set_inv_ac_power_limit` | `0 … max_ac_power_kw` (sent as W on the wire) |
| `set_grid_export_power_limit` | `0 … 1 000 000` W (magnitude; `0` = no export; upper bound = the unconstrained value) |
| `set_evcs_max_current` | `0 … min(nominal current, 6 A)` (6 A when the nominal current is unknown) |
| `set_ess_mode` | `0` automatic / `1` charge / `2` discharge |
| `set_evcs_mode` | `off` / `pv` / `now` |
| `ess.<id>.set_ess_source_select` | `0` grid / `1` battery |
| flex `set_enable` | `0` off / `1` on |
| `heatpump.<id>.set_temperature_heat_storage_target` | `0` (no target) … maximum in °C: `get_temperature_heat_storage_max` when it reports a value, else store setpoint + boost from the house profile. Without both, the row says so and cannot be sent. |
| `heatpump.<id>.set_temperature_room_offset` | `-1 … +1` K |
| `heatpump.<id>.set_sg_ready_state` | `2` normal / `3` charge / `4` forced charge |
| `ess.<id>.set_ess_target_soc` | `0 … 100` % (not on OpenEMS: no channel) |
| `ess.<id>.set_ess_min_soc` | not sent: the device stores it in flash, so only Earnie itself writes it, with a daily limit |

**Force ESS power:** `set_ess_active_power` (also entity-scoped) is always listed. The row stays locked until the Force checkbox is ticked. Force unlocks **Senden** (default 100 W, hard limit ±200 W) and requires a **second** confirmation.

**Auto-Roundtrip** result:

| Result | Meaning |
| ------ | ------- |
| Pass | Write OK and the read-back matches (tolerance: absolute ≤ 1 or relative ≤ 1 %; for the heat pump setpoints absolute ≤ 0.05 or relative ≤ 1 %). |
| Partial | Write OK, but no readable read-back (for example OpenEMS without channel read-back). |
| Fail / write error | Mismatch or adapter error. |

After an Auto-Roundtrip, safe setpoints are always written: ESS automatic and EVCS 0 A, and every enable, heat pump setpoint and target SoC Earnie has published goes back to its neutral value (enable `0`, store target `0`, room offset `0`, SG-Ready `2`, target SoC `99` %). To do this manually, use the **Sicher wiederherstellen** button. Lab adapters are only flagged by a hint, not blocked.

### HA YAML package

Only with backend **Home Assistant**. Under **HA Push-Carrier**, download a YAML package generated from **activated** signals:

- Per read signal: `rest_command` + automation with **periodic** `time_pattern` (interval = `EARNIE_PUSH_REPEAT_S`, alias `EARNIE_PILOT_PUSH_REPEAT_S`, default **10 s** — not only on state change).
- Heartbeat push; REST sensor on Earnie `status.json`; setpoint automations (`status.json` attribute → `number.set_value` on the target entity; re-applied at HA start and every push interval, but only written when the target differs by more than ~1 %, so a restart or a manual change is corrected without a write every 10 s; fields Earnie did not publish are ignored). After a write the automation re-checks the target after 5 s; if it still differs it logs a warning and pushes `hub_write_failed` (value 1) to Earnie. EHAL-Com then shows a yellow *Home Assistant meldet: … nicht angewendet* warning under Live-Schreiben (for 3 push intervals after the last report) and the daemon logs a warning at the next write — „Erfolg“ in Live-Schreiben only means *published*, not *applied*. This feedback does not degrade capabilities (the `write_error` schema is unchanged), including `ha_ess_force` where configured.
- Placeholders `ENTITY_*` only — replace them in HA with real `entity_id`s.
- Jinja converts entity units to canonical EHAL units before the push URL is called.

CLI equivalent: `python -m scripts.ha_carrier_yaml_gen --config-dir <config> --host <Earnie-host> --port 8541 --out earnie_ha_carrier.yaml` (`--watchdog-s <seconds>`, default 300, `0` = no watchdog: the package releases a forced ESS active power and writes `plant.ha_fail_safe_values` when `status.json` stays unreachable that long). Lab checklist: [HA lab setup](../entwicklung/ha-lab-setup.md). Cadence / zero rule: [Loxone Signals](../referenz/loxone-signals.md#push-cadence-sb-neutral).

<a id="signalliste-loxone-contract"></a>

### Signalliste (signal contract)

Shown for **every** backend. This is the binding UI.

| Column | Meaning |
| ------ | ------- |
| Direction | Read (`sens_*` / `get_*`) or write (`set_*` / enables) |
| Qualified EHAL ID | Exchange form (`grid.meter.*`, `ess.{id}.*`, `consumer.` / `heatpump.` / `pool.` / `evcs.` / `ev.` / `inv.{id}.*`) |
| Meaning | Entity Bezeichnung + field label |
| Pflicht / aktiviert | Required vs optional; whether the binding key is present |
| Hub unit | Loxone only — expected hub unit from role `loxone` block (e.g. **kW**); omitted for HA and MQTT |
| EHAL unit | EHAL wire unit from the registry (e.g. **W**); `—` if none |
| Required by | EHAL functions that need the field |
| Match | Read = last received in the push inbox (age) / never; older than five minutes shows a warning, except for digital signals (0/1 states such as `sens_heating_active`, `sens_evcs_connected`, `sens_absent_mode`): they are pushed on a change only, so their last value stays valid. Write = last hub fetch of `status.json` / never published; a value published after the last fetch shows as waiting for the fetch. `heartbeat_earnie` is not in the publish ledger (`status.json` fills in the current Unix time on every fetch): it shows the last `status.json` fetch, or „status.json noch nicht abgerufen“. A heartbeat push alone does not count as a fetch. MQTT: see [Match with MQTT](#match-with-mqtt). |
| Export | Loxone: ZIP of VO + VI pilot templates + README; HA: use the **YAML-Paket** section (activated signals); MQTT: ZIP with the topic contract, see [Match with MQTT](#match-with-mqtt) |

Optional signals default off; toggle them in the Signalliste (on = add activation key, off = remove). **Gerät** limits the switches to one device, the first part of the EHAL ID (e.g. `ess`; `plant` = IDs without a device part), **Sortierung** orders them by component, EHAL ID or meaning. Both change only the view. The key is spelled as the EHAL mapping stores it: heat-pump and pool read fields (e.g. `sens_temperature_heat_storage`, `sens_temperature_water`) bare, the others qualified. A field stored under either spelling counts as activated, switching it on adds no second key, and switching it off removes every spelling. Only a click writes: each render reseeds the switches from the files, so a switch state left in a browser tab (e.g. kept open over a container restart) never changes the configuration. Packs that already hold both get them merged by the configuration migration (`dm6.consumer_bare_bindings`; two different Merker names block it until one is removed). Required signals are activated when a component is saved in the Hauskonfigurator. For a grid-tied house battery this includes `ess.{id}.sens_ess_power`; changing an inverter's `ac_connection` re-evaluates its batteries. Existing packs get the key through the configuration migration (`dm4.required_signal_activation`); regenerate the HA YAML package afterwards and map the new `ENTITY_ess_<id>_sens_ess_power` placeholder.

#### Match with MQTT

With MQTT, **Match** is the third column and shows a symbol and a text: for reads the last received value with its age, for writes the last sent value.

| Symbol | Read | Write |
| ------ | ---- | ----- |
| ✅ | current value | the smarthome reported the same value on `<base>/ack/<EHAL-ID>` |
| 📤 | — | the broker has it; no acknowledgement for this value (yet). `heartbeat_earnie`: being sent |
| ⏳ | — | not confirmed by the broker yet |
| ⚠️ | last value held for at most 5 minutes, received but not activated, or Earnie is not connected | the smarthome reports another value, the acknowledgement is unreadable, the setpoint is no longer renewed, or Earnie is not connected |
| ❌ | unreadable, retained (ignored), no longer valid, or the smarthome reports a setpoint not taken over | — |
| ⏸️ | — | not sent at the moment, with the reason (not allowed yet, Silent mode, waiting for the next run) |
| ⬜ | never received | never sent; `heartbeat_earnie`: not connected |
| · | not activated | not activated |

`set_ess_min_soc` is repeated without a time limit while Earnie controls the battery. It shows as no longer renewed when that ends, e.g. with a read-only battery, or when the last run could not write the value it wants.

The state is the one at page load. What each text means for the setup (German): [mqtt-broker.md](../einrichtung/mqtt-broker.md#zustand-der-signale-prüfen).

**Export** (button **Topic-Vertrag herunterladen (ZIP)**, no login inside):

- `Earnie-MQTT-Topics.csv`: one line per topic – activated signals, status and info topics, acknowledgement topics of the setpoints, and the state, plan and price topics when they are published.
- `LIESMICH.txt` (German): rules for sending values and applying setpoints, the required fallback with safe values, optional acknowledgements and the broker rights.
- The JSON schemas of state, plan and prices, when they are published.

The export is refused while a required signal is not activated.

**Wallboxes:** the charger signals are listed under the wallbox (`evcs.<Wallbox>.*`), one set per wallbox an EV uses, and the switches write `components.json` (`wallboxes[].ehal_bindings`). The EV lists its vehicle signals only (`ev.<E-Auto>.*`). `set_evcs_max_current` is required; `sens_evcs_connected` is required at a wallbox a dynamically assigned EV may use.

**Export check:** the export stops with a message naming the Kennung when a qualified ID is not accepted by Earnie (allowed: `a–z`, `0–9`, `_`, at most 64 characters). IDs created in the Hauskonfigurator always fit; a hand-edited or imported id may not.

Always listed as **Pflicht** (not a binding, not in the optional-signals expander): `heartbeat_smarthome` (read / Hub→Earnie) and `heartbeat_earnie` (write / Earnie→Hub, Unix seconds). Control receipt `request_optimize` (VO cmd `Earnie_Request_Optimize` → daemon POST; MQTT: `1` on `<base>/cmd/request_optimize`; age stays OK even when older than five minutes).

**Loxone import** (on **Smarthome-Backend**) creates typed entities from Merker/EFM names and writes **empty** binding values (activation flags only). Packs that hold Merker names in their bindings get the question from the configuration migration `dm4.loxone_binding_names` (keep or clear; the keys stay activation flags). To clear them outside the migration: `python -m scripts.clear_loxone_binding_names_once --config-dir <config>`.

**EFM meters:** applied by **Smarthome-Backend → Loxone-Import** (`merge_efm`). That path activates energy push fields on `ehal_bindings` (`sens_pv_energy` / `sens_grid_energy_*` / consumer `sens_energy_total` mono only) so the daemon can derive slot Ist from VO-pushed counters. Wire the matching energy VOs next to power. Page: [Smarthome-Backend](smarthome-backend.md). Library templates: [Loxone Signals](../referenz/loxone-signals.md#library-setup).

## Write push-only

Loud writes publish only to `status.json` under qualified EHAL IDs. Loxone VI and HA REST sensors / automations poll on the repeat interval (default **10 s**). Loxone VI templates come from the Signal-list export. With MQTT, Earnie instead publishes the setpoints on `<base>/set/<EHAL-ID>`, at once on a change and every 30 seconds.

## See Also

- [Smarthome-Backend](smarthome-backend.md)
- [Loxone Integration](../einrichtung/loxone-anbindung.md)
- [Home Assistant + evcc](../einrichtung/ha-evcc.md)
- [Loxone Signals](../referenz/loxone-signals.md)
- [Operation](../einrichtung/betrieb.md)
- Victron: [GX Modbus-TCP](https://www.victronenergy.com/live/ccgx:modbustcp_faq), [ESS Mode 2/3](https://www.victronenergy.com/live/ess:ess_mode_2_and_3), [EVCS Modbus register list](https://www.victronenergy.com/upload/documents/EVCS-Modbus-TCP-register-list-v3.8.xlsx)
- CLI (Loxone): `python -m scripts.verify_loxone_setup`
