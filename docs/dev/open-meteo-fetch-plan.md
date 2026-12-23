# Open-Meteo: fewer forecast requests

Status: P1 implemented (2026-12-21, not yet measured on an install), P2 and P3 open; planned for Version 2.9 (`backlog/Backlog.md`). Scope: the **Live** forecast requests of one install
(`data/outdoor_forecast.py`, `data/eu_weather_features.py`). Archive requests
(`archive-api.open-meteo.com`, `previous-runs-api.open-meteo.com`) stay as they are: settled days
are already cached on disk.

## 1. Today

Measured on the production install (2.9.0-dev, 2026-12-20, shadow feed `ext:outdoor:*`):

| What | Requests per day |
|---|---|
| Site weather (`outdoor_forecast.py`) | **376** (359 answered, 16 × HTTP 503, 1 timeout) |
| EU weather for the price forecast (`eu_weather_features.py`) | at least 33 loads (only loads ≥ 1 s are logged), 12 locations each |

Why 376 instead of 48 (one per 30 minutes):

- **One request per surface.** `global_tilted_irradiance` needs `tilt` / `azimuth`, so every PV
  system, collector and window direction asks separately. Here: 6 surfaces plus temperature alone.
- **Two time spans.** `forecast_days` follows the caller's horizon and is part of the cache key.
  Callers with 4 and 5 days fetch the same data twice: 7 series × 2 spans = 14 different requests.
- **Fixed age of 30 minutes** (`_CACHE_TTL`), independent of new model runs.

## 2. When does new data exist?

Open-Meteo publishes the run times per model:
`https://api.open-meteo.com/data/<model>/static/meta.json` (follow redirects). These calls do not
count towards the limits. Fields: `last_run_initialisation_time`, `last_run_availability_time`,
`update_interval_seconds`. Open-Meteo recommends waiting 10 more minutes after the availability
time, because its servers are updated one after the other.

| Model | Interval | Available after run start (one sample, 2026-12-21) |
|---|---|---|
| `dwd_icon_d2` | 3 h | 1 h 12 min |
| `dwd_icon_eu` | 3 h | 3 h 28 min |
| `dwd_icon` (global) | 6 h | 4 h 14 min |

**Limit:** Earnie does not name a model, so Open-Meteo uses `best_match`. In Central Europe this
includes ICON-D2-RUC (hourly runs, 27 h ahead). No metadata name was found for RUC, so its updates
cannot be detected; only a maximum age covers them.

## 3. Design

### 3.1 One request per site

One request with `temperature_2m`, `shortwave_radiation`, `direct_normal_irradiance` and
`diffuse_radiation` for a fixed span of 7 forecast days (longer only if a caller needs more, up
to 16). Up to 10 variables and 14 days count as one call. The default request spans 9 days (one past
day, one extra day); the longest one spans 17 and may count as more than one call.

Earnie computes the irradiance per surface itself: beam from DNI and the angle of incidence,
isotropic sky diffuse, ground reflection with albedo 0.2, averaged over the preceding hour with
six sun positions (`data.solar_horizon.sun_position`).

**Checked (2026-12-21):** 16 days at a neutral point (Munich), four surfaces (30° south, 30°
north, vertical east, vertical south) against Open-Meteo's own `global_tilted_irradiance`: mean
absolute error 0.1–0.2 % of the total, at most 4 W/m² in one hour.

**Checked with the P1 code's formula (2026-12-21):** 14 days each in December 2025 and June 2026, same four
surfaces, mean absolute error as a share of the total and largest single hour:

| Site | Winter | Summer |
|---|---|---|
| Munich | 0.18–0.30 %, 7 W/m² | 0.04–0.08 %, 2 W/m² |
| Santiago de Compostela (about 24° west of the CET meridian) | 0.35–0.72 %, 15 W/m² | 0.06–0.10 %, 5 W/m² |

The hourly DNI is spread over the samples with the sun up, not over the whole hour: with the
latter the vertical east surface in summer is 0.19 % off instead of 0.04 %.

Shading (`HorizonProfile`) gets simpler: the beam part is left out while the sun is behind the
horizon, instead of being subtracted from the tilted value. Against today's mask on Open-Meteo's
own values (Munich fixture, two horizons, four surfaces) the totals differ by at most 0.35 %.
Single hours differ by up to 83 W/m²: when the sun crosses the horizon line, six samples per
hour resolve the moment instead of four.

### 3.2 When to fetch

A pure function decides, without network or global state:

```python
def refresh_due(fetched_at, now, run_available_at, policy) -> str | None:
    """Reason for a fetch ("empty", "max_age", "new_run") or None."""
```

| Data | Fetch when | Requests per day |
|---|---|---|
| Site weather | nothing stored, older than 60 min, or a new ICON-D2 run is available for 10 min | about 24–32 |
| EU weather | nothing stored, older than 3 h, or the calendar span changes | about 8–10 (× 12 locations) |

- `run_available_at` comes from `meta.json`. It is asked only when a new run is expected (last run
  start + interval + last known delay), then once per cycle until the run is there.
- If `meta.json` fails, the maximum age alone decides; logged once per outage.
- The prefetch stays: `cache_valid_until` (`runtime_store/planning_clock.py`) is passed as `now`.
- Maximum age for site weather could later rise to 3 h (8 requests per day). Decide with data: P3.

### 3.3 When a request fails

Today a failed request goes straight to the caller's fallback (measured value or last year's
archive), although a forecast from half an hour ago is better. New: the stored forecast is used up
to an age of **6 h**, with a warning that names the age, and the next attempt follows after 10 minutes.
Older than 6 h: the documented fallbacks of the callers as today.

### 3.4 Structure

| Module | Content |
|---|---|
| `opendata/open_meteo.py` | new `model_run_info(session, model)` for `meta.json` |
| `opendata/refresh.py` (new) | `RefreshPolicy`, `refresh_due`; no Earnie imports (guarded by `tests/test_opendata_package.py`) |
| `data/tilted_irradiance.py` (new) | pure transposition GHI / DNI / DHI → surface, incl. shading |
| `data/outdoor_forecast.py` | one site cache instead of `_CACHE` and `_TILTED_CACHE`; public functions unchanged |
| `data/eu_weather_features.py`, `data/price_forecast_live.py` | EU weather uses `RefreshPolicy` instead of the 45 min TTL |

`opendata/refresh.py` and the single request per location hold no install-specific state, so the
same code can serve several locations at once, wherever it runs.

## 4. What must not change

- **Recorder and replay:** `start_state.tilted_irradiance` stores the values per surface, after the
  calculation. Old recordings replay unchanged.
- **Shadow feed:** the request parameters change, so a Shadow install finds no matching entry until
  Prod runs the same version. It then fetches live (allowed today, `allow_live_fallback=True`).
- **PV source:** forecast.solar with its own guard is not touched.

## 5. Steps

| Step | Content | Requests per day, site weather |
|---|---|---|
| P1 | Transposition and one request per site, 30 min as today | 376 → about 48 |
| P2 | `RefreshPolicy`, 60 min plus new run; EU weather 3 h; stored forecast on failure | → about 24–32 |
| P3 | Compare 60 min against 3 h: change of forecast and measured yield over 2–3 weeks | → about 8, if equal |

**P1 as built:** the request also carries `cloud_cover` for the sky in the Cockpit (5 of 10 variables of one call); a gap there never fails the request. A refresh asks for 7 days, or for the longest span a caller needed from the previous
answer (the PV snow switch asks for up to 16). An hour without a value fails only for the caller
that reads it; before, one gap anywhere in the answer failed the request. Each process (daemon,
UI) keeps its own cache, as before.

**Corrected 2026-12-23:** measured after P1 were about 4 requests per hour, not 2. The prefetch asks
whether an entry is still valid 2 min after the next start; an entry valid for exactly two cycles
(30 min) never was. `_CACHE_TTL` is 35 min now: one request every second cycle, always in the idle time.

P1 brings most of it and does not make the data older. P1 and P2 are separate commits.

**Tests**

- P1: transposition against a recorded Open-Meteo answer (winter and summer, four surfaces, ≤ 1 %
  of the total); shading; one request for several surfaces and horizons; clock change days.
- P2: `refresh_due` as a table test (empty, max age, new run, metadata missing, prefetch time);
  failed request with a stored forecast of 1 h and of 7 h.
- Parity fixtures of `tests/test_opendata_parity.py` that hold the old request list are recorded anew.
- Full suite and regression runner before the commit.

**Done when** the shadow feed of a normal day shows at most 35 `ext:outdoor:*` requests and the PV
forecast of the same hour differs by at most 1 % from the old path.

## 6. Open decisions

1. Maximum age for site weather: **60 min** (decided 2026-12-23, maintainer).
2. Maximum age of the stored forecast after a failure: **6 h** (decided 2026-12-23, maintainer).
3. Name the model (`models=icon_seamless`) instead of `best_match`? Then the update times are known
   exactly, but RUC and other models may be lost. Proposal: keep `best_match`.
