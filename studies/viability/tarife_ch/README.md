# Swiss and Liechtenstein tariffs for a viability study

Study data, not catalog entries: the public catalog (`share/config/tariffs.json`) is frozen
(`tests/test_catalog_frozen.py`). Prices valid from 2027-01-01, checked 2026-12-19, net in CHF, each with its origin
in `source`. Earlier price years are priced with the 2027 values. No parameter file uses this folder yet.

| Tariff | Price (net) |
|---|---|
| `user_ch_lkw_free` | LKWfree: quarter-hourly EPEX Spot CH + 1.40 Rp./kWh |
| `user_ch_lkw_classic` | LKWclassic: 9.90 Rp./kWh, fixed for one year |
| `user_ch_ekz_energie_erneuerbar` | EKZ standard tariff: 13.00 Rp./kWh (October to March), 8.80 Rp./kWh (April to September) |

Liechtenstein is entered as `land: CH`: same price zone, currency and VAT rate. `LI` is not a country of the tariff format.

## To solve before a run

- **Currency:** market prices come in EUR and are not converted. A fee or fixed price in Rp. is added to or compared
  with EUR cents as if both were the same unit. Convert one side with the rate of the price year.
- **EKZ dynamic tariff ("EKZ Energie Dynamisch"):** the tariff format cannot express it, so it has no entry here. Per day,
  the price follows the shape of the Swiss day-ahead price, shifted so that the standard load profile costs the same
  as with the standard tariff, and capped at standard tariff ± 5 Rp./kWh (at most 2 hours per day at each cap). It is only sold
  with the dynamic grid tariff `EKZ Netz 400D`: same method, shape from the forecast grid load, standard grid tariff
  −5 / +15 Rp./kWh, four clusters from 2027. Published prices: <https://api.tariffs.ekz.ch/> from 18:00 for the next day.
  Method: [technical description 2027](https://www.ekz.ch/dam/ekz/angebote/strom/tarife/Technischer-Beschrieb-2027.pdf).
- **Grid fees and levies:** EKZ 2027 incl. 8.1 % VAT, Rp./kWh: grid 400ST 8.43, system services 0.21, federal levies 2.49,
  power reserve 0.18, shared costs 0.21, energy efficiency 0.17; base fee CHF 3.24 and metering CHF 6.70 per month. Grid fees
  of LKW are not researched yet.
- **Feed-in:** not entered. EKZ pays a market-based price from 2027, with a minimum of 6.0 Rp./kWh for most systems up to 30 kW.
