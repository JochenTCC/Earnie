# house_config/ review, remaining modules (high, 2026-11-28, read-only)

Read-only package review by a side session. All findings are fixed or decided (2026-11-30): `backlog/Backlog-Erledigt.md` → **Findings of the 2026-11-28 rest reviews done**.

Five parallel reviewer agents (groups A–E), each finding re-checked against the code
(the key lines read again by the coordinating session; most reproduced by the agents with venv snippets).
Nothing edited, nothing committed, no suite run.

## High
- **C1** `house_config/consumption_csv.py:652` (`_looks_like_loxone_meter`) + `data/loxone_csv_timeseries.py:203` (`dayfirst=True`):
  canonical CSV with header `timestamp;leistung[_kw]` and ISO timestamps goes the Loxone path; `2024-01-02` → 1 Feb,
  days > 12 → NaT, dropped; zero-order hold fills the gaps → silently wrong profile.
  Fix: no Loxone detection when the first data cell is ISO; no `dayfirst` on ISO strings, fail loud otherwise.

## Medium
- **E1** `house_config/inverter.py:60-62`, `:355-357`, `inverter_lifecycle.py:22-23` vs `powerstation.py:64`:
  missing `backing` = physical in raw-doc checks, virtual in `is_virtual_powerstation`. Powerstation without
  `backing` can't load either way ("run migrate_inverters_once" without `inverter_id`, "virtuelle Powerstation darf
  keinen inverter_id" with it). Fix: one predicate (`is_virtual_powerstation`) everywhere, or `backing` required.
- **B1** `house_config/ehal_bindings.py:495-499` (plant), `:212-220`, `:633-639` (consumers), `ehal_bindings_util.py:12`:
  `ensure_migrated` (dm4 + `migration/validate.py`) drops empty-string activation keys (`{"set_grid_limit": ""}`),
  which are valid activation flags → signal silently off after migration. Fix: key-preserving copy like `_activation_map`.
- **B2** `house_config/clean_entity_ids.py:118-148, :197-198` (one-shot `scripts/clean_entity_ids_once.py`):
  (a) reads `profile["flexible_consumers"]`, profiles store `consumers` → `appliance_recommendation.powerstation_id`
  dangling; (b) `inverters[].owned_by` not rewritten → `validate_inverter_topology` raises, pack does not load;
  (c) `pv.<old>.*` bindings not rewritten. Test fixture uses `flexible_consumers`, so tests pass.
  Fix: iterate `consumers`, rewrite `owned_by`, call `rewrite_pv_bindings_slug`.
- **B3** `house_config/ha_ehal_bindings.py:276-277, :298-299, :320-321`: `except Exception: return []`; only production
  caller `integrations/ehal_live_adapters.py:65` passes no `components_doc` → unreadable / migration-pending
  components.json gives an HA binding map without ESS/inverter/PV keys, no log. Fix: re-raise; `[]` only for "no path".
- **C2** `house_config/consumption_csv.py:346-350, :401` + `derive_total_from_balance` `:557`: PV normalized without
  `preserve_sign` (already flipped positive), then `invert_pv` flips again → derived load −PV+batt+grid, daytime
  clipped to 0. Fix: `preserve_sign=True` for PV in both balance paths, `invert_pv` the only sign control.
- **C3** `house_config/generic_schedule.py:280-283`, `:217-244`, `:173`: run crossing midnight — allowed hours drop
  `hour >= 24`, day target counts full run (23:00 + 2 h × 2 kW → 4 kWh target, 2 kWh placeable), baseline profile
  wraps into the same day's morning. Fix: reject `start+duration > 24` or spill into day+1 in all three.
  (Confidence medium: MILP target constraint not traced to the end.)
- **D1** `house_config/planning_flex_bridge.py:74-137` (reference fingerprint): ignores house profile (grid area,
  `land`/VAT, load profile) → two SE scenarios with different `house_profile_id` share one reference series
  (`simulation/reference_costs.py:plan_per_scenario_reference_tasks`). Fix: add profile id / area / land / VAT.
  (Confidence medium: may be an unstated assumption that scenarios use the Live profile — maintainer decision.)
- **D2** `house_config/planning_flex_converters.py:351-352`: `int(sched.get("start_hour", 10) or 10)` → start 0
  becomes 10:00 (`_from_stored` at :339 gives 0). Same `or 4.0` for `duration_h`. Fix: `is None` check.
- **D4** `house_config/tariffs_store.py:580` → `settings/json_io.py:72` `write_json_dict`: `open(path,"w")` + dump,
  not atomic; crash/disk-full truncates the whole tariff catalog. Fix: temp file + `os.replace` (helps every caller).
- **A1** `house_config/wallboxes.py:727` (`_route_one_ev`, `else` branch `stored.update(charger)`) + `normalize_wallbox`
  `:117-132`: stored bare `set_evcs_max_current` + imported qualified `evcs.W.set_evcs_max_current` → both kept;
  `_charger_bindings_of` gives new, `wallbox_binding_key` old. Fix: `_drop_kind` before set; normalize rejects two
  keys of one kind.

## Low / low-medium
- **A2** `wallboxes.py:96-106`: `max_current_a: 0` accepted → EV planned with 0 kW. Fix: max > 0.
- **A3** `heat_source.py:390`, `_positive` `:223`: rod without `nominal_power_kw` → bare `TypeError`, no label. Fix: labeled ValueError.
- **A4** `house_thermal.py:119, 132-137`: `living_area_m2` negative accepted; negative HWB / heat loss silently fall back to building class. Fix: raise.
- **A5** `house_thermal.py:127-129`: `absent_mode_enabled: "false"` → True. Fix: bool type check like the others.
- **A6** `ev_profile.py:47`: `target_soc_percent: 0` → 100, no range check (250 accepted). Fix: default only for None, 0..100.
- **A7** `heating_systems.py:97-99`: `min_on_quarterhours` 0/negative → 1. Fix: raise < 1.
- **A8** `heating_systems.py:687`: scenario gas variant keeps `cooling.type: heat_pump` (no effect today). Fix: re-run `normalize_cooling`.
- **A9** `wallboxes.py:78-87`, `heating_systems.py:120`: NaN passes `> 0`. Fix: `math.isfinite`.
- **B4** `ess_bindings.py:16-27`: `mappable_batteries` swallows load errors → residual-ESS guard skipped. Fix: re-raise.
- **B5** `entity_resolution.py:157-161`, `battery_normalize.py:223-227`, label `:136`: JSON null → address/label "None". Fix: `str(v or "")`.
- **B6** `ha_ess_force.py:28`: `duration_min: 0` → 20 instead of range error. Fix: default only when missing.
- **B7** `battery_control.py:42-46`: unknown control level → `full` (most permissive). Fix: raise.
- **C4** `generic_schedule.py:83-84`: clamps/defaults before `validate_generic_schedule` (missing start → 12, 25 → 1, shift 20 → 12); validator range errors dead. Fix: validate raw first.
- **C5** `profiles_consumers.py:371`: `generic_annual_kwh(spec)` before `annual_kwh` copied → configured `annual_kwh` lost, saved as 0; `baseload.py:97-99` branch dead. Fix: pass raw `annual_kwh`.
- **C6** `consumption_csv.py:705-720`: W/kW heuristic keeps 40 W p99 as 40 kW. Fix: unit from header / explicit unit.
- **C7** `baseload.py:21-23`: unknown `baseload_distribution` → `equal`. Fix: raise.
- **C8** `known_chart_display.py:165`: peel can push the stack above the forecast. Fix: cap at remaining baseload.
- **C9** `consumption_csv.py:111`: header-less canonical CSV line numbers off by one; `:101-107` unknown power header → column 1 silently. Fix: start=1; raise.
- **D3** `planning_flex_converters.py:370-381, :388, :293/312/314`: unparsable `daily_target_kwh` → `except: pass` fallback; explicit 0 → defaults. Fix: raise, `is None`.
- **D5** `scenario_resolution.py:259`: non-fixed export → `k_push_cent = 0.0`, used by history/MILP fallbacks (`history_chart_rows.py:257`, `history_timeline.py:124`, `milp.py:291/473`, `main.py:1225`) → feed-in booked at 0 ct. Fix: no value for non-fixed, fallbacks fail loud.
- **D6** `tariffs_store.py:266-269`: error says `price_cent_kwh fehlt`, key is `fix_cent_kwh`.
- **E2** `battery_normalize.py:264-274, :197`: no range check SoC/capacity (0.1/0.9 as fractions accepted). Fix: 0 ≤ min < max ≤ 100, capacity ≥ 0.
- **E3** `inverter_lifecycle.py:60-94`: `ensure_owned_island_inverter` takes over a user inverter `wr_<id>` → house battery moved off the AC bus. Fix: raise on foreign owner / other references.

## Minor, outside scope / not reported as findings
- `tariff_plausibility.py:110,152`: legacy alias `awattar_sunny_float` raises instead of being collected.
- `profiles_store.py:256-257`: unknown/missing `land` → `"AT"` silently (outside the read files of this review; was in the 2026-11-21 read set only for load/save).
- `geo_timezone.timezone_for_land` falls back to Europe/Vienna (latent, `land` validated upstream).
- `load_house_profiles_document` cache object stored as `_house_profile` unchanged (`scenario_resolution.py:122,132`); no mutation found.

## Files read in full
A: wallboxes, heating_systems, ev_profile, heat_source, heating_rod_bindings, house_thermal, house_cooling, house_gains, thermal_rc_profile, profiles_thermal_annual, thermal_labels.
B: ehal_bindings, ha_ehal_bindings, ehal_bindings_filter, ehal_bindings_util, entity_resolution, entity_id_lock, clean_entity_ids, ess_bindings, ha_ess_force, ha_fail_safe, clear_loxone_binding_names, topology_live, topology_regulates, control_capability, battery_control.
C: consumption_csv, energy_counter_csv, profiles_consumers, profiles_normalize, profile_csv_policy, profile_schema_defaults, baseload, generic_schedule, household_reference, consumer_points_fields, earnie_points, known_chart_display, label_uniqueness, id_slug.
D: planning_flex_bridge, planning_flex_overlays, planning_flex_converters, scenario_resolution, tariffs_store, edibert_tariffs, tariff_plausibility, tariff_month_hints, own_grid_fee, netznutzung, import_cap.
E: inverter, inverter_lifecycle, inverter_presets, powerstation, battery_normalize, battery_kind, pv_forecast_source, geo_timezone, earnie_role, components_store (non load/save parts).
Not read in this review (already covered 2026-11-21): migrate_*.py, required_signal_activation.py, profiles_store.py / components_store.py load+save; `__init__.py` trivial.
No issues found: earnie_points (matches spec v3), energy_counter_csv, household_reference, consumer_points_fields, label_uniqueness, id_slug, profile_schema_defaults, profile_csv_policy, netznutzung, own_grid_fee, tariff_month_hints, edibert_tariffs, entity_id_lock, ha_fail_safe, topology_live/regulates, clear_loxone_binding_names, house_gains, house_cooling, thermal_rc_profile.
