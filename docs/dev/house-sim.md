# House simulator (`house_sim/`) — HouseSim S1–S4

**Status:** current (Energy-Optimizer **2.6.a** / HouseSim S1; bindings **2.6.g** entity-scoped; **HouseSim S4** custom integration; **Binding P5d** contract push harness)  
**Purpose:** Fixture-based house physics for HA binding tests — as a **mock REST** bench (S1, retired pull path), a **contract push** harness (P5d), as a real HA custom integration (S4), and as the generated-archetype **HA contract testbed** ([`ha-contract-testbed.md`](ha-contract-testbed.md)).

## What this is (and is not)

| Mode | What it is |
| --- | --- |
| **S1 mock** (`python -m house_sim --mode fixture`) | A **mock for Home Assistant REST**, not a running HAOS. Implements the few endpoints `HaAdapter` needs (Mode A goldens). |
| **Contract push** (`python -m house_sim --mode contract`) | **Binding P5d:** entities from Earnie activated keys; periodic push to `/ehal/telemetry/…` and `status.json` setpoints. No `entity_id` stored in Earnie bindings. |
| **S4 integration** (`earnie_house_sim`) | A **custom integration** inside a real HAOS (Synology dogfood or `ha_lab/haos-docker`) or the HA container of the testbed. Native `sensor` / `number` / `switch` entities; Earnie exchanges data with it over the push contract (HA → `:8541`, `status.json` → HA). Production Earnie code unchanged. |
| **HA contract testbed** (generated archetype) | An archetype **generated from an Earnie configuration pack** (`house_sim/archetype_gen.py`), loaded by S4 from `<config>/earnie_house_sim/archetypes/`, plus the carrier YAML with all `ENTITY_*` filled. Runs in a plain HA container with an automated check. Plan, runbook, support playbook: [`ha-contract-testbed.md`](ha-contract-testbed.md). |

| **Device mode** (`python -m house_sim --mode device --config …`) | **Simulated devices on their real protocol** (Modbus TCP), so a backend such as OpenEMS talks to them through its real driver. Own web UI and script API, no HA and no Earnie import. See [Device mode](#device-mode--simulated-devices-on-modbus-tcp). |

**Not the same as:** [`ha-lab-setup.md`](ha-lab-setup.md) / `ha_lab/` (Compose Earnie+HAOS+evcc = "HA Lab"). Do not put this simulator under `ha_lab/`. Simulator stages are **HouseSim S1–S4** (formerly "HA Lab P1–P4").

### Contract mode vs Mode A goldens

| | **Contract mode (P5d)** | **Mode A goldens (S1/S2)** |
| --- | --- | --- |
| Entity source | Activated `ehal_bindings` keys from a pack (or minimal test pack) | Hand-authored `fixtures/<name>/entities.json` + `ehal.ha.entities.json` |
| HA `entity_id` | Deterministic `sensor.earnie_<slug>` / `number.earnie_<slug>` | Vendor-like ids (`sensor.evcc_…`, …) |
| Earnie bindings | Keys only (empty values) — **no** stored `entity_id` | Golden map merges field→entity into bindings (pull path) |
| Transport | Push to Earnie inbox + poll `status.json` | REST pull via `HaAdapter` (retired for P5 gate; pull removal = **P5e**) |
| Vendor fixtures | Deferred — not required for the P5 gate | `evcc_en`, `fronius_de`, `huawei_en`, `sma_keba` |

Code: `house_sim/contract.py`, `house_sim/push_harness.py`. YAML placeholder fill for tests: `fill_yaml_placeholders` / `fill_carrier_yaml_for_contract`.

**Concept (German):** the maintainer's HA compatibility test concept (private, not published), §5 S4.

---

## Layout

```text
house_sim/
  core/                 # pure Python (no HA, no Earnie imports)
  fixtures/<name>/      # archetypes (single source) — Mode A goldens
  mock_rest.py          # S1 HTTP mock (pull bench)
  contract.py           # P5d: entities from activated keys
  push_harness.py       # P5d: push client + status.json apply
  vendor_bridge.py      # W3: contract ↔ vendor archetype (role of the HA carrier automations)
  stepper.py            # S1 adapter: StateStore → core setpoints
  ha_integration/
    custom_components/earnie_house_sim/
      _core/            # GENERATED copy of core/ (never hand-edit)
      fixtures/         # GENERATED copy of fixtures/
      …                 # config_flow, coordinator, platforms, services
```

Sync after editing `house_sim/core/` or `house_sim/fixtures/`:

```powershell
.venv\Scripts\python.exe -m scripts.sync_house_sim_integration
```

Pytest fails with a pointer to that command if the copy drifts (`tests/test_house_sim_s4_packaging.py`).

---

## S1 — mock REST bench

| Piece | Role |
| --- | --- |
| `house_sim/fixtures/evcc_en/` | One hand-authored archetype + golden field→entity map (Mode A) |
| `house_sim/mock_rest.py` | `GET /api/states`, `GET /api/states/{id}`, `POST /api/services/{domain}/{service}` + Bearer |
| `house_sim/core/` + `stepper.py` | SoC coulomb counter, synthetic PV kW series, optional thermal, cumulative energy (`total_increasing`) |
| Pytest | Real `HaAdapter` HTTP against the mock |

Out of scope for S1: `simulation/engine.py::run_simulation()`, `data/pv_forecast.py`, fake clock in `main.py`, EV/heat-pump physics. Suggest-and-confirm (**2.6.b**) reuses this fixture. Slot-Ist energy maps (**2.6.c**): golden keys `sens_pv_energy` / `sens_grid_energy_import` / `sens_grid_energy_export` (plant `ehal_bindings` after **2.6.g**).

### Run the mock, then start Earnie

1. Start the mock (leave this process running).
2. Start Earnie with `ehal.backend=ha` (Earnie no longer uses an HA URL / token — this mock bench belongs to the retired pull path, see the contract mode below for push). Optional `sign` under `ehal.ha` in `config.json`. Merge the golden field→entity IDs into **`plant.ehal_bindings`** in `house_profiles.json` (EV charger keys go on the wallbox in `components.json`, vehicle keys on the EV consumer). Do **not** rely on flat `ehal.ha.entities` for new installs.

| Setting | Value |
| --- | --- |
| Base URL (`EHAL_HA_BASE_URL`) | `http://127.0.0.1:8124` |
| Token (`EHAL_HA_TOKEN`) | `house-sim-bench-token` |
| Golden map | `house_sim/fixtures/evcc_en/ehal.ha.entities.json` (fixture format; merge keys into entity-scoped bindings) |

Token constant: `house_sim.mock_rest.DEFAULT_BENCH_TOKEN`.

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'
.venv\Scripts\python.exe -m house_sim --mode fixture --fixture evcc_en --port 8124
```

Closed-loop ticks without a long-lived server:

```powershell
.venv\Scripts\python.exe -m house_sim --mode fixture --fixture evcc_en --ticks 3 --dt-h 0.25
```

### Contract mode (Binding P5d)

Start Earnie with push token (`EARNIE_PILOT_PUSH_TOKEN`) and daemon HTTP on **8541**, then:

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'
$env:EARNIE_PILOT_PUSH_TOKEN='your-token'
.venv\Scripts\python.exe -m house_sim --mode contract --earnie-url http://127.0.0.1:8541 --interval 10
```

One-shot smoke (N cycles then exit):

```powershell
.venv\Scripts\python.exe -m house_sim --mode contract --token your-token --cycles 1
```

Default pack is the minimal activated-key fixture in `house_sim.contract.minimal_contract_docs` (plant grid/PV + house battery). Entity ids are local to HouseSim; Earnie bindings stay empty.

### Pytest (S1 + core + packaging + contract)

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'
.venv\Scripts\python.exe -m scripts.run_pytest `
  tests/test_house_sim_contract.py `
  tests/test_ha_carrier_yaml_gen.py `
  tests/test_house_sim_mock_rest.py `
  tests/test_house_sim_stepper.py `
  tests/test_house_sim_ha_adapter_loop.py `
  tests/test_house_sim_core_scenarios.py `
  tests/test_house_sim_s4_packaging.py `
  tests/test_house_sim_s2_archetypes.py `
  tests/test_ha_adapter.py -q --tb=short
```

`tests/test_house_sim_ha_adapter_loop.py` is skipped until **Binding P5e** removes pull (`reason: Binding P5d: pull retired pending P5e`). Prefer `tests/test_house_sim_contract.py` for the push path.

---

## S2 — vendor archetypes

Three more hand-authored archetypes on the same physics (Mode A golden maps). Each has a `meta.json` with sources, what was checked against the integration code, and what is still unverified.

| Archetype | Hardware (HA integration) | What it exercises |
| --- | --- | --- |
| `fronius_de` | Fronius GEN24 Plus + BYD HVS (Core `fronius`), Fronius Wattpilot (HACS `goecharger_api2`) | German entity ids/names, energy counters in **Wh**, **no ESS setpoints** (read-only integration), wallbox mode as `select` |
| `huawei_en` | Huawei SUN2000 + LUNA2000 + DTSU666 (HACS `huawei_solar`), go-e Gemini (HACS `goecharger_api2`) | **Vendor sign** (meter + = export, battery + = charge → `negate`), only charge/discharge **limits** (no active-power entity), SoC named "state of capacity", battery totals with `state_class: total` |
| `sma_keba` | SMA Sunny Tripower Smart Energy (Core `sma`), KEBA P30 (Core `keba`), user template/Modbus helpers | Mixed language, **kW** power and a **kW setpoint** (`input_number.batterie_sollleistung`), SMA split channels (supplied/absorbed, charge/discharge) behind signed template helpers, distractor `…_grid_power` (inverter AC), wallbox without writable current, no heat pump |

Core behaviour added for S2:

- **Unit-aware projection:** physics is written in each entity's `unit_of_measurement` (W/kW, Wh/kWh); a unit of the wrong quantity (e.g. kWh on a power field) raises. Fixture counter states in Wh are read as kWh.
- **Vendor sign:** `sign: {field: "negate"}` in the golden map makes the projection write the vendor sign; `HaAdapter` negates back to EHAL.
- **Unit-aware setpoints:** mapped setpoint entities in kW are read as W by the stepper.
- **`ess_fallback: "self_consumption"`** (house_params): without a mapped `set_ess_active_power`, the battery follows PV surplus / deficit within limits (`ess_max_charge_w` / `ess_max_discharge_w` or mapped limit entities) and never overshoots 0/100 % SoC. If neither a mapped limit nor the matching house param is set, the step raises — there is no silent kW default.
- **`derived_entities`** (house_params): `{entity_id: grid_import_power_w | grid_export_power_w | ess_charge_power_w | ess_discharge_power_w | grid_power_w | ess_power_w}` for unsigned split channels.
- Grid balance uses the EHAL sign: `grid = load − pv − ess` (discharge lowers import). Before S2 the battery term had the wrong sign.
- Mock REST rejects `number`/`input_number` values outside `min`/`max` and `select` options outside `options`, like HA.
- S4: `select` platform; sensor `state_class: total`.

Earnie side: HA bindings are unit-aware (`integrations/ha_units.py`) — only physically compatible entities are proposed/saved, and `HaAdapter` converts reads and setpoint writes using the entity's `unit_of_measurement` at runtime, so `sma_keba`'s kW setpoint is written in kW. Known gap: wallbox writes (`amp` / `frc`) do not yet act on physics (wallbox power is still a scenario override).

---

## S4 — custom integration `earnie_house_sim`

Dev/dogfood only — **not** shipped with the Earnie add-on. No PyPI package, no symlinks.

### Install on HAOS

For a Docker HA on the dev PC use `python -m scripts.ha_testbed install` (copies the integration, patches `configuration.yaml`, restarts HA); see [`ha-contract-testbed.md`](ha-contract-testbed.md). By hand on a HAOS:

1. Sync (from the Energy-Optimizer repo root): `python -m scripts.sync_house_sim_integration`
2. Copy `house_sim/ha_integration/custom_components/earnie_house_sim/` to HA `/config/custom_components/earnie_house_sim/` (Samba / SSH add-on).
3. Restart Home Assistant → Settings → Devices & services → Add integration → **Earnie House Simulator**.
4. Config flow: archetype (shipped: `evcc_en`, `fronius_de`, `huawei_en`, `sma_keba`; generated ones from `/config/earnie_house_sim/archetypes/<name>/`, see `scripts.ha_testbed_build`; a name used by both roots aborts the flow), PV source **synthetic** (fixture series) or **weather** (existing `weather.*` entity that exposes `cloud_coverage`; scaled by `pv_kwp` and `sun.sun` elevation). Missing `cloud_coverage` is rejected in the flow.
5. Connect Earnie over the push contract: `ehal.backend=ha`, `EARNIE_PILOT_PUSH_TOKEN` in `config/.env`, activate the signals in the Signalliste, generate the carrier YAML (EHAL-Com or `scripts.ha_carrier_yaml_gen`) and map the `ENTITY_*` placeholders to the sim entities — for a generated archetype `placeholders.json` already holds the mapping. There is no pull path and no HA URL / token in Earnie any more; do not merge the golden map into bindings.

### Entity ID note (`input_number` → `number`)

A custom integration cannot register `input_number`. Fixture rows `input_number.ess_*` become **`number.ess_*`** (same object id). Sensors, `number.evcc_loadpoint_1_max_current`, and `switch.evcc_loadpoint_1_enable` keep their archetype ids. The mock bench still uses `input_number.*` for S1 regression.

### Services

Domain `earnie_house_sim`: scenarios `cloud_pass`, `car_arrives`, `car_leaves`, `load_spike`, `set_soc`; faults `set_unavailable`, `reject_writes`, `setpoint_lag`, `unit_flip` (PV only: a kW entity is shown ×1000, a W entity ÷1000, unit attribute unchanged). All four shipped fixtures model their wallbox (below), so `car_arrives` takes `wallbox` and `ev` (optional `soc_pct`) and `car_leaves` takes `wallbox`; `power_w` applies only to an archetype without a wallbox model (e.g. generated ones). Plug states are `binary_sensor` entities (platform added for this). Every service takes an optional `archetype`; with several simulator entries it is required, so a call never lands on a guessed house. Checked on the HA `2025.7.0` testbed on 2026-11-09 (plan W3).

### Wallbox model (core, W1–W2; plan [`multi-ev-wallbox-plan.md`](multi-ev-wallbox-plan.md))

`house_sim/core/evcs.py`. An archetype opts in with `house_params.wallboxes[]` (`id`, `voltage_v`, `phases`, `min_current_a`, `max_current_a`, optional `read_only`, `initial_ev_id`) and `house_params.evs[]` (`id`, `capacity_kwh`, `initial_soc_pct`, `min_current_a`, `max_current_a`, `phases`, optional `vehicle_id`). Limits are currents on both devices: a pair charges between the larger minimum and the smaller maximum current, on the smaller phase count; a pair without a common current raises. Per tick each wallbox charges its plugged-in EV with `I × U × phases`, where `I` is the setpoint capped at the pair's maximum and 0 below its minimum or when disabled; the energy left to 100 % caps the power. A `read_only` box charges at the pair's maximum. The EV's SoC counts the AC energy (no charge losses). `step_physics(..., wallbox_setpoints={id: WallboxSetpoints(max_current_a, enabled)})` drives it; `ScenarioOverlay.car_arrives(wallbox=…, ev=…, soc_pct=…)` and `car_leaves(wallbox=…)` plug and unplug. `evcs_power_w` is the sum over wallboxes; `as_dict()` adds `evcs` (connections, EV SoC, power per wallbox). Mixing models fails loud: a fixed `car_arrives(power_w)` or `initial_evcs_power_w` on an archetype with wallboxes raises, and so does a wallbox event on one without.

**Vendor entities (W2).** Each wallbox may carry `entities`: `max_current` (setpoint in A), `enable` (`{entity_id, off_states}`: charges unless the entity is in an off state), `power`, `energy` (counter), `plugged` (`on` / `off`), `status` (`{entity_id, states}` mapping `none` / `connected` / `charging` / `complete` to vendor states) and `vehicle` (the plugged EV's `vehicle_id`, else `""`); each EV may carry `soc`, `plugged`, `power`. Setpoints are read from the store (S1–S3, `wallbox_setpoints_from_store`) or the coordinator (S4), telemetry is projected in each entity's unit. With a wallbox model the flat `sens_evcs_active_power` projection is skipped; the wallbox's own `power` entity carries the value. A writable wallbox whose current entity has no value gets no setpoints, and charging there raises.

| Fixture | Wallbox | Setpoints | Telemetry | Car |
|---|---|---|---|---|
| `evcc_en` | `lp1`, 6–32 A, 3 ph | `number.evcc_loadpoint_1_max_current`, `switch.evcc_loadpoint_1_enable` (off: `off`) | power, plug `binary_sensor`, vehicle name | `car_a` 60 kWh, 6–16 A, 3 ph, `Car A`, SoC sensor |
| `fronius_de` | `wattpilot`, 6–16 A, 3 ph | `number.goe_…_amp`, `select.goe_…_frc` (off: `1`) | power, go-e `car` status 1–4 | `car_a` 77 kWh, 6–16 A, 3 ph |
| `huawei_en` | `goe`, 6–32 A, 3 ph | as above | as above | `car_a` 40 kWh, 6–32 A, **1 ph** |
| `sma_keba` | `keba`, 6–16 A, 3 ph, `read_only` | none | power (kW), energy counter | `car_a` 58 kWh, 6–16 A, 3 ph |
| `evcc_multi_ev` | `lp1`, `lp2`, 6–16 A, 3 ph (copies of `evcc_en`'s loadpoint) | `number.evcc_loadpoint_{1,2}_max_current`, enable switches | as `evcc_en`, per loadpoint | `car_a` 3 ph and `car_b` 1 ph with own plug (`binary_sensor.car_*_plugged`) and charge power (`sensor.car_*_charge_power`); `car_c` 40 kWh with SoC only. Bench of the dynamic assignment (multi-EV M3, `tests/test_house_sim_ev_assignment_end_to_end.py`) |

The mock store still rejects `switch` services (negative write-domain case); tests set the evcc enable state directly.

### Persistence

Energy counters (`total_increasing`) and SoC are stored across HA restarts. After restart the wall clock resumes from “now” (downtime is not integrated as one jump).

### Manual acceptance (Synology / HA Lab)

- Integration loads; config flow with `evcc_en` creates devices and entities.
- Earnie reads PV, SoC, grid±, energy; slot Ist from ΔkWh looks plausible.
- Battery setpoint from Earnie moves SoC / grid on the next tick.
- `reject_writes` → Earnie `_record_write_error` / capability degrade; `set_unavailable` does not crash Earnie.
- Counters stay monotonic after HA restart.

---

## Device mode — simulated devices on Modbus TCP

Code: `house_sim/device_sim/` (standard library only). First device: **Fronius GEN24 with a battery and a Fronius Smart Meter**.

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'
.venv\Scripts\python.exe -m house_sim --mode device --config house_sim/device_sim/example.json
```

Web UI: <http://127.0.0.1:8095/>, Modbus TCP: port 5020, unit 1 = inverter, unit 200 = meter. There is no login: bind it only to a trusted network.

| File | Role |
| --- | --- |
| `sim_config.py`, `example.json` | `device` = what is installed and what its nameplate says (brand, model, firmware, rated values); `true_plant` = the physical values the house really has; every field is required |
| `plant.py` | Physics with DC-coupled PV and battery: losses, standby, response time, AC limit. The clock comes from the caller |
| `sunspec.py`, `modbus_tcp.py` | SunSpec models and Modbus TCP server (FC3/4/6/16) |
| `fronius_gen24.py` | Register contents, storage control, revert timer |
| `simulator.py`, `web.py`, `index.html`, `service.py` | Events and faults, API and page, real-time loop |

**Storage control.** `StorCtl_Mod` (40348) activates the charge limit (bit 0, `InWRte` 40356) and the discharge limit (bit 1, `OutWRte` 40355). A negative limit forces the opposite direction; opposite values of the same size therefore set a fixed battery power, which is how the OpenEMS driver works. `InOutWRte_RvrtTms` (40358) is the time after which the device drops the limits without a new write. `ChaGriSet` = 1 allows charging from the grid.

**Not checked against real hardware:** what the device does when the revert timer expires, how it treats `ChaGriSet` = 0, state and event registers beyond normal operation. The firmware level is only reported; it does not change the behaviour yet.

**Script API.** `GET /api/state`; `POST /api/events` with `Content-Type: application/json`:

| Event | Fields |
| --- | --- |
| `set_soc` | `soc_pct` |
| `clouds` | `coverage_pct` |
| `extra_load` | `power_w` (max. 15000), `minutes` |
| `network_outage` | `minutes` (0 ends it) |
| `device_restart` | – (setpoints are lost, 60 s offline) |
| `reject_writes` | `active` |
| `response_delay` | `seconds` |

`--schedule <file>` runs a list of `{"after_s": 600, "event": {…}}`.

**OpenEMS.** The GEN24 battery driver (`Ess.Fronius.Gen24.Battery`, `Ess.Fronius.Gen24.Inverter`) exists since OpenEMS **2026.9.0**. Tests: `tests/test_house_sim_device_sim.py`.

---

## Fixture layout

```text
house_sim/fixtures/<name>/
  entities.json           # vendor signature (HA state objects) + optional devices[]
  ehal.ha.entities.json   # golden field→entity_id map + optional sign
  house_params.json       # battery_kwh, load, optional thermal RC, ess_fallback, derived_entities
  pv_series.json          # short synthetic kW series
  meta.json               # S2+: provenance (sources, verified, unverified)
```

`evcc_en` includes `switch.evcc_loadpoint_1_enable` (not in the EHAL map — negative write-domain case; the wallbox model reads it as the loadpoint's enable) and no heat-pump entity. Optional `devices` list is used by S4 for HA device registry; the mock loader ignores it for HTTP shape.
