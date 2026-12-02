# Open-Meteo / Energy-Charts parity fixture (Earnie-TarEd P6)

Recorded with `python -m scripts.opendata_golden record` on the pre-P6 access code, clock frozen at
2026-10-27 18:00 Europe/Vienna. Read by `tests/test_opendata_parity.py` (replay, no network).

- `responses.json.gz`: HTTP responses keyed by URL and parameters (gzip JSON).
- `expected.json`: outputs and request list per entry point.

Data sources and licences:

- Open-Meteo (archive and forecast), https://open-meteo.com/, CC BY 4.0.
- Energy-Charts (Fraunhofer ISE), https://energy-charts.info/, CC BY 4.0.

## Edits after recording

- 2026-11-28, `eu_power`, hour `2025-10-26T00:00:00.000Z`: `eu_wind_mw` 80456.1 → 82248.1 and
  `eu_solar_mw` 46.7 → 61.7. The recorded Spain response has a null quarter hour at 00:30Z (wind
  onshore, solar); the pre-P6 code counted it as 0 MW in the hourly mean, the fixed
  `eu_market_features._public_power_hourly` keeps it as a missing value (mean of the three quarters).
