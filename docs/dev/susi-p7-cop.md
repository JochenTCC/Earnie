# SUSI P7 — temperature-dependent COP and heat-load sizing

Status: decided 2026-12-11 (maintainer), built 2026-12-11 (stages 1–6). Backlog item **SUSI P7** (Version 2.9).

## 1. Problem

Every path that turns heat pump heat into electricity uses one constant factor, the JAZ
(`house_config.heat_source.heat_source_efficiency`). The year model, the Szenarien-Explorer
(SE), the synthetic consumption data and Live (without user `cop_points`) therefore
underestimate the winter electricity of air heat pumps and see no value in shifting heat
into warm hours. HeatControl P5 added a COP by temperature for Live, but only with
user-entered `cop_points` and only in the store level of the MILP.

## 2. Decisions (2026-12-11, maintainer)

| # | Question | Decision |
|---|---|---|
| D1 | Source of the default COP | Carnot form fitted at the norm point of each heat pump type (below). SUSI's own two-piece slopes are not used. |
| D2 | Scale to the JAZ | Yes: one factor per plant so that the seasonal performance factor over a reference year equals the configured JAZ. The JAZ keeps the annual electricity; the curve distributes it over the hours. |
| D3 | Live band above the setpoint | Only with the user's own `cop_points`. The default curve prices the electricity inside the band by temperature; charging above the setpoint stays bound to own points, because the default curve is an estimate. |
| D4 | Flow temperature field | Required field `heating_surface_w_per_m2` on heat pump heating systems, written by a migration step with a suggested value and listed as a manual todo. |

## 3. Default COP curve

`optimizer/heat_pump_default_cop.py`:

```
COP(source, sink) = g · T_hot / (T_hot − T_cold)
T_hot  = sink + 5 K,  T_cold = source − 5 K   (heat exchanger offsets, in K)
```

`g` is fitted so that the curve passes through the norm point of the type
(`share/config/heat_source_defaults.json`, `heat_pump_types.<type>.cop_norm_point`):

| Type | Norm point | Source over the year |
|---|---|---|
| `luft` | A−7/W35 COP 3.4 | outdoor air, held above 12 °C |
| `erde` | B5/W35 COP 5.2 | 5 °C all year |
| `grundwasser` | W10/W35 COP 6.5 | 10 °C all year |

The norm points are SUSI's. Resulting air values at W35: A2 4.1, A7 4.65, A12 and above 5.36;
A−7/W55 2.6. Brine and ground water vary with the sink only (space heat against hot
water); a seasonal ground temperature is not modelled.

The curve is a `CopCurve` grid (sources −25…12 °C in 1 K steps for air, sinks 20…80 °C in
5 K steps), the same form as user `cop_points`, so every path that reads a curve takes the
default too. User `cop_points` keep precedence everywhere.

## 4. Sinks

- **Space heat:** flow temperature after SUSI, `heating_surface_w_per_m2 / 3 + 31.7 °C`,
  constant over the year (SUSI has no heating curve). Suggested values per heating surface:
  floor heating 25 W/m² (≈ 40 °C), low-temperature radiators 70 W/m² (≈ 55 °C), radiators
  in old buildings 85 W/m² (≈ 60 °C).
- **Hot water:** 60 °C (`HOT_WATER_SINK_C`).
- **With a heat store:** space heat and hot water share the store; the hour's COP is the
  heat-weighted mean of both (harmonic: heat / Σ heat_i / COP_i).
- **Live store segments:** unchanged from HeatControl P5, the segment's upper edge.

## 5. Scale to the JAZ

`jaz_scale_factor(curve, jaz, source_c, heat_kwh, sink_c)` = JAZ / (Σ heat / Σ heat/COP) over
the hours of a reference year. Heat weights before the simulation: space heat per hour
∝ (target − outdoor temperature) in the hours below the heating limit, hot water constant
per hour, both scaled to the annual amounts of the profile. The weights are an estimate
before the simulation, so the simulated SPF matches the JAZ closely but not exactly; tests
pin the deviation (within 5 %).

The user's own `cop_points` (HeatControl P5) are absolute values and are not scaled; the
year model then uses them with the flow temperature as sink and, for brine and ground water,
the norm point's source temperature.

Year model and SE: the reference year is the calendar year being modelled. Live: the
reference climate of the house profile (`modeled_climate.reference_climate_for_thermal`, as
for the house parameters). A missing climate fails loud as on the existing paths.

## 6. Paths and stages

1. **Field and migration** (done 2026-12-11): `heating_systems[].heating_surface_w_per_m2`
   (heat pumps only, required; in the normalized consumer next to the heat source in
   `thermal`), schema, normalizer, Hauskonfigurator field (Richtwert by building class when
   empty), setup assistant, Loxone import stubs. Migration step `dm6.heating_surface`
   (`house_config/heating_surface.py`): building class of the houses that use the system as
   reference → 1–2: 25, 3: 70, 4: 85 W/m²; several classes → the highest; a system no house
   uses as reference → the highest class of the file; no house → the default class. No
   question in the wizard (a recorder replay must run it unattended); the manual todo names
   every system with its value and basis.
2. **Year model** (done 2026-12-11; `optimizer/thermal_house*.py`, kwarg `heat_pump_cop` from
   `heating_params_from_thermal`): per hour
   COP for space heat and hot water; heat output of the pump = electric power × COP (the
   heating power drops in the cold, as in SUSI); `HouseYearResult` also returns the daily
   heat, and every "electricity × JAZ" derivation (`daily_heat_kwh`,
   `thermal_daily_heat_kwh_for_date`, hp_store drain, `anchor_step`) uses it.
3. **SE store** (done 2026-12-11):
   - **COP per hour of the year model:** `HouseYearResult.hourly_cop` is the plant's COP of
     each hour for the heat that hour needs, whether the pump runs or not
     (`heat_pump_default_cop.hourly_cop_profile`: harmonic mix of space heat and hot water,
     weighted with `space_heat_weights`, the same weights as the scale factor). The realized
     COP of the simulation (heat / electricity) is not used: it jumps to the hot-water COP in
     every hour the pump is off and would make those hours look expensive.
   - **Per slot:** `data.consumption_profiles.modeled_heat_pump_cop_for_slots` maps it to the
     matrix exactly like the modeled electricity (`ModeledClimateContext.heat_pump_cop_at` with
     a climate, the modeled reference year without). None (constant efficiency) for a profile
     CSV, `thermal_rc`, other sources and the HDD path without living area.
   - **Store:** `HpStoreBalance.cop` per slot replaces the scalar `efficiency`. Drain = model
     electricity × slot COP; the pump's heat in the MILP = electricity × slot COP
     (`_store_heat_expr` takes the efficiency per slot; a single `StoreSegment` would be the
     same with more variables). `anchor_step.hp_store_levels_after_window` books the same.
   - **Day target in heat:** with an `hp_store_balance` the day's floor of
     `_add_thermal_day` is heat (Σ electricity × slot COP + rod heat ≥ day target × day COP;
     day COP = model heat / model electricity over the day's book slots, `hp_day_cops`).
     With the floor in electricity a warm slot could not save anything: the same electricity
     at a better COP only overfills the band. Rod heat enters as heat, capped at the day's
     heat. Without an hp store (Live house, other sources) the floor stays electricity.
   - **Plausibility check:** the book is the year model's electricity, so
     `simulation.plausibility.plausibility_flex_kwh` counts an SE heat pump with a store
     balance (and its rods) as delivered heat (electricity × slot COP + rod heat) over the year
     model's COP of the window. The anchor step stashes slot COP and model electricity
     (`plausibility_hp_cop` in the window meta).
4. **Live** (done 2026-12-11):
   - `resolve_live_efficiency(consumer, feedback, house_profile=…)`: a heat pump without
     `cop_points` gets `EFFICIENCY_DEFAULT_CURVE`: `default_cop_curve(type, scale)` with the
     reference year's factor (`ThermalParameters.heat_pump_cop_scale`, taken from
     `HouseYearResult.heat_pump_cop_scale` of the same year run that calibrates H). Source:
     outdoor forecast per slot for air (a mapped source signal is not used), the norm source
     for brine and ground water. Without living area (legacy path) the JAZ stays.
   - D3: `LiveEfficiency.own_curve` gates the P5 band release (`LiveStorePlan.band_released`)
     and the forced charge (`heat_storage_target.forced_charge_ids`); the default curve
     prices only the band up to `setpoint + boost_k` (segments as with own points).
     `start_heat_electric_kwh` already takes the lowest segment COP.
   - House plan without store (`plan_live_house_horizon`): heating power = electric power ×
     space COP of the hour, hot water / hot-water COP (`live_hourly_cop`; own points absolute,
     as in the year model).
   - Observability: `efficiency.default_curve`, `efficiency.cop_scale`.
   - Not changed: the store plan's own floor simulation (`_simulate_store_floor_hours`,
     forced hours, `opp_cap_electric_kwh`) still converts with the JAZ; the MILP level with
     segments decides the run.
5. **Heat-load hint** (done 2026-12-11, `data/heat_load.py`): heat load = annual space heat
   (HWB × reference area, `annual_space_heat_target_kwh`) × (20 °C − design outdoor temperature)
   / (HGT 20/12 × 24 h) + 0.6 kW per person; design outdoor temperature = coldest daily mean
   of the last 10 full archive years (temperature bundles, memoized per location), HGT 20/12 =
   mean over the same years. Shown below `heating_power_kw` of the reference system
   (`render_heat_load_hint`), never written; an archive failure is shown as a message.
6. **Docs** (done 2026-12-11): `docs/konfiguration/flexible-verbraucher.md` (Wirkungsgrad je
   Stunde, Heizlast-Richtwert, `heating_surface_w_per_m2`), `docs/einrichtung/betrieb.md`
   (`dm6.heating_surface`), release-notes draft `v2.9.0-susi-p7.draft.md`.

## 7. Not in scope

- A heating curve (flow temperature by outdoor temperature).
- Seasonal source temperature for brine.
- Separate hot-water sink inside a store.
- HouseSim's own heat pump model.
