# data/ review, remaining part (2026-11-28, high, correctness)

Read-only package review by a side session. All findings are fixed or decided (2026-11-30): `backlog/Backlog-Erledigt.md` → **Findings of the 2026-11-28 rest reviews done**.

Read-only. Reviewed in three parallel reviewer agents; I verified the findings marked (v) myself in the code.
Severity H/M/L. CONFIRMED = traced or snippet, PLAUSIBLE = traced, impact not proven.

## High
1. (v) `data/open_meteo_climate_series.py:194-207` `_slot_key`/`_irradiance_wm2_at`: archive GTI (mean of the preceding hour) is read at stamp h for slot h; the forecast path (`data/pv_forecast.py:403-405`) and `solar_horizon` use stamp h+1. Archive PV and collector yield (backtest, SE, cons_data synthesis) are 1 h late vs prices/loads and vs Live. Fix: irradiance lookup at h+1 (temperature stays at h), test archive/forecast parity. CONFIRMED.
2. (v) `data/data_loader.py:21` `last_complete_month_end`: on the 1st, `- MonthBegin(1)` rolls back a full month: 2026-03-01 -> 2026-01-31 instead of 2026-02-28; SE/backtest window loses its last complete month. Fix: `data_max.replace(day=1) - Timedelta(days=1)`. CONFIRMED. (Same pattern reported in `cons_data_season_mirror.py:25`, not reviewed - other session.)
3. (v) `data/eu_market_features.py:139-161` `_public_power_hourly`: columns start at 0.0 and `add(fill_value=0)`, null values -> 0 MW; a type with wrong length is skipped (`continue`). `_missing_country_hours` (`:282`, `notna`) never sees the gap, so a lagging country's wind/load is silently 0 in training and live (no stand-in). Fix: NaN start / min_count sums, raise on length mismatch. CONFIRMED.

## Medium
4. (v) `data/modeled_climate.py:464-476` (thermal_rc) and `data/modeled_temperatures.py:157-160`: bundle series are local-naive (spring hour missing, autumn hour averaged -> 8759 values) but are indexed by position / rebuilt with gapless `date_range`; from spring DST to year end every hour gets the next hour's temperature (and solar gain); end padded with last value. `cooling_kw_at` (`:447-448`) likely same. Fix: reindex onto a gapless naive hourly year (spring hour filled explicitly) or look up by timestamp. CONFIRMED.
5. (v) `data/heating_need_pwm.py:46-54, 61-68`: pulses that do not fit overlap (`min(cursor, 24-length)`) and `_apply_pwm_pulse` overwrites instead of adding, stops at hour 24: a day above ~20 h runtime caps at 20 kWh at 1 kW nominal (21..30 kWh -> 20.0). Fix: contiguous fill when runtime > 24-(n+1), raise if day_kwh > 24*nominal. CONFIRMED (agent sweep).
6. (v) `data/pv_forecast_curve.py:91-104`: tzinfo stripped without conversion; hourly slots on the autumn DST night give two naive 02:00 -> `end == start` -> ZeroDivisionError in `_curve_mean_kw` (`:77`). QH slots: last 02:45 gets a negative span (harmless at night). Fix: slot end from aware instants. CONFIRMED (snippet).
7. (v) `data/pv_tuner.py:82-99` `_delta_kwh_from_state`: no Δt cap; daemon down noon->next noon at 5 kW returns 120 kWh into cons_data. Fix: Δt > ~2 cycles -> None + reseed with log. CONFIRMED by reading.
8. (v) `data/eu_market_features.py:718-737` `remap_power_by_hour_of_day`: reference day = yesterday; the day after spring DST has no 02:00 -> ValueError -> `price_forecast_live.py:398` drops to the mirror for the whole day. Fix: reference day with 24 h, or explicit documented neighbour hour (maintainer decision, fallback rule). CONFIRMED.
9. (v) `data/thermal_calibration.py:12-14`, `data/thermal_backtest.py:95-97` `_mark_stuck_hours`: rolling window flags only window ends; first min_flat_hours-1 hours of a stuck run stay in (15 flat h, window 12 -> 4 marked). Fix: mark whole runs via `ne(shift()).cumsum()`. CONFIRMED.
10. `data/consumer_targets.py:121-125` `_target_from_historical`: sums per-slot kW of `expected_flex_kw` without `* dt_h`; with QH matrix rows 4x the kWh (thermal consumer, target_date != today; `resolve_historical_baseline_targets_kwh`). Part of the area read on 2026-11-21. Fix: `energy_kwh_from_kw(..., DEFAULT_DT_H)`. PLAUSIBLE.
11. `data/consumer_targets.py:145-148, 167-169`: Loxone read fails today -> `_historical_totals_for_date(today)` = partial day (future hours 0 kW) as daily target. Fix: for today use configured target with warning. PLAUSIBLE.
12. `data/open_meteo_climate_series.py:199-207` + `data/modeled_climate.py:301-311, 447-448`: slots beyond archive end / NaN -> PV 0 kW, heating padded 0, cooling 0, silently (no-implicit-fallbacks). Fix: raise, or the explicit reference-year rule as thermal_rc. PLAUSIBLE.
13. `data/thermal_power.py:13-14, 36-45`: hourly on-fractions thresholded at 0.5 -> heating all-or-nothing per hour; biases backtest/calibration. Fix: weight by fraction. PLAUSIBLE.

## Low
14. `data/modeled_climate.py:188-192`: leap year index clamped to 8759, profiles built with 8760 -> all of 31 Dec = 30 Dec 23:00. CONFIRMED.
15. `data/modeled_temperatures.py:150-156`: climate bundle built without `horizon=` while kWh/a derivation uses it; chart unshaded vs model shaded. CONFIRMED.
16. `data/modeled_climate.py:118-129`: scenario PV systems default tilt/azimuth/kWp 0 when missing; non-dict items skipped silently. CONFIRMED by reading.
17. `data/loxone_csv_timeseries.py:207-214` `resample_to_hourly_zoh`: ffill across outages without max hold; partial edge hours labelled as full hours; naive wall clock across DST. CONFIRMED.
18. `data/cons_data_house_profile.py:48-69` `hourly_kw_by_consumer_for_timestamps`: no `<heating>_cooling` column, unlike the synthesis; backtest overlays under-state AC load. PLAUSIBLE.
19. `data/heating_need.py:572-575, 683`, `:65-66`, `heating_need_pwm.py:184-185`: 52x7 = 364 days (31 Dec dropped), padding invents a day, uniform factors when < 364 temperatures. CONFIRMED.
20. `data/price_forecast_model.py:152-157`: training CSV index ends up UTC; per-hour MAE chart and `price_forecast_eval.mirror_baseline_prices` use UTC hours (features unaffected). CONFIRMED.
21. `data/price_forecast_viz.py:125-131`: dev page may evaluate the cached full-data model on the holdout (in-sample). PLAUSIBLE.
22. `data/open_meteo_solar_archive.py:146-147, 456-457`: UTC days start-1..end-1 cover local days only east of UTC. PLAUSIBLE (irrelevant for AT/DE).

## Files read in full
open_meteo_solar_archive, solar_horizon, modeled_climate, modeled_temperatures, open_meteo_climate_series, pv_forecast_curve, pv_tuner, opendata_session, heating_need, heating_need_pwm, thermal_backtest, thermal_calibration, thermal_power, cons_data_house_profile, consumer_targets, data_loader, energiemonitor_csv, loxone_csv_timeseries, live_prefetch, planning_window_zones, eu_market_features, price_forecast_model, price_forecast_eval, price_forecast_viz, edibert_slot_prices, edibert_live_market, feed_in_prices, monthly_float_rates, ols_forecaster, tariff_parameter_preview.
Not reviewed: cons_data_store.py, cons_data_season_mirror.py (other session). No issues found in: live_prefetch, planning_window_zones, energiemonitor_csv, opendata_session, edibert_slot_prices, feed_in_prices, monthly_float_rates, tariff_parameter_preview, ols_forecaster (edibert_live_market: token read swallows errors, intended).
