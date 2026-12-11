# Migration fixtures (ConfigMigration P0)

Scrubbed **before**-state pack snapshots for the guided config migration epic. Inventory: [`docs/dev/done/Config-Migration-Inventory.md`](../../../docs/dev/done/Config-Migration-Inventory.md). Design: [`docs/dev/done/Config-Migration-Draft.md`](../../../docs/dev/done/Config-Migration-Draft.md).

**Source:** private repo Earnie-env-home (`config/`). Never commit raw content from that repo.

**Re-extract:**

```powershell
$env:PYTHONIOENCODING='utf-8'; $env:PYTHONUTF8='1'
.venv\Scripts\python.exe -m scripts.extract_migration_fixtures --env-home <path-to-Earnie-env-home>
```

Goldens of migrated results: [`goldens/<snapshot>/`](goldens/) (ConfigMigration P1).

## Snapshots

| Folder | Source | Covers |
|--------|--------|--------|
| `v3_last/` | Earnie-env-home `7269b26` (3 batteries) | v3→v4 + plant-flat ESS **blocker** (cannot auto-pick target); `pool_filter` MILP fields still missing |
| `v3_single_battery/` | same SHA, sliced to one battery | happy-path chain start for P1 |
| `v3_pre_ehal/` | reconstructed: v1 (`26c9daf`) `loxone_blocks` + consumer nests on dm3 skeleton; ESS-mapped block keys and plant-flat ESS stripped so the ehal CLI can dry-run alone | `migrate_ehal_bindings` only |
| `v4_pre_quellenwahl/` | `760ab99` | `migrate_ess_bindings_once` phase 2 (Quellenwahl) |
| `v4_pre_inverter_gridfee/` | `515ea9a` | `migrate_inverters_once` + `migrate_grid_fee_profile` |
| `v4_pre_conversion/` | `49fc6a2` | `migrate_conversion_efficiency_once` |
| `v4_pre_topology/` | `c0cd597` | `migrate_topology_once` |
| `v4_pre_tariff_track/` | synthetic, from the `v4_pre_topology` golden (2026-10-26) | `dm5.netznutzung_split` + `tf1.tariff_format`: own base price (`profile_a`), base `0` (`profile_b`), no `netznutzung` (`profile_c`), untagged `grid_fees.json` / `user_tariffs.json`, `tariffs.json` on `earnie_data_model: 4`, gross import and net export user tariff without `vat_percent` |
| `v5_pre_scenario_feed_in/` | synthetic, from the `v4_pre_tariff_track` golden (2026-10-27) | `dm5.scenario_feed_in` (Earnie-TarEd P3b, D2): flat `k_push_cent` + `feed_in_mode` `fixed` / `dynamic_epex` without tariffs, and a scenario with tariffs plus a leftover `feed_in_mode` |
| `v5_pre_heat_source/` | synthetic, copy of `v5_pre_scenario_feed_in` (2026-10-31) | `dm5.heat_source` (SUSI P1): `heat_pump_type` `erde` (`profile_a`), missing → `luft` (`profile_b`), `luft` (`profile_c`) |
| `v5_pre_heating_systems/` | synthetic, `v5_pre_heat_source` after `dm5.heat_source` (2026-11-02, dogfooding state) | `dm5.heating_systems`: heat pump with storage, heating rod and `min_on_quarterhours` (`profile_a`), heat pump with storage (`profile_b`, its ID `heating_profile_b` is already taken in `components.json` → `_2`), gas without storage (`profile_c`) |
| `v5_pre_house_thermal/` | synthetic, `v5_pre_heating_systems` after `dm5.heating_systems` (2026-11-03) | `dm5.house_thermal`: building fields + `persons` + `absent_mode_enabled` move to the house (`profile_a`), house without heating consumer → `heating_enabled: false` (`profile_b`), legacy absolute `absent_temp_c`, `persons` 3, setback off (`profile_c`) |
| `v6_pre_wallbox_charger_keys/` | synthetic, the `v4_pre_quellenwahl` golden before `dm6.wallbox_charger_keys` (2026-11-21) | `dm6.wallbox_charger_keys`: migrated wallbox `e_auto` with bare charger keys (`alias_N`) next to an empty `evcs.e_auto.set_evcs_max_current`; also `dm6.pv_dc_loss` and `dm6.heating_surface` (heat pump `heating_profile_a` without heating-surface power) |

Pack files included when present: `config.json`, `house_profiles.json`, `components.json`, `deviation_rules.json`, `backtesting_scenarios.json`, `grid_fees.json`. No `uploads/`, schemas, examples, or private `tariffs.json`.

## Scrub rules

Applied by `scripts.extract_migration_fixtures`:

- Profile id → `profile_a`, label → `House A`
- Latitude / longitude → `47.0` / `10.0` (including thermal_rc)
- Non-empty values under `ehal_bindings`, `loxone_blocks`, `loxone_inputs` / `loxone_outputs`, `swimspa_filter_bindings` → `alias_N`
- CSV / path-like fields → `fixture/<basename>`
- Street / address substrings rewritten to `House A`

Structural ids (battery / consumer / inverter ids) are kept so detect/apply logic stays realistic; only personally identifying strings and hub addresses are scrubbed.
