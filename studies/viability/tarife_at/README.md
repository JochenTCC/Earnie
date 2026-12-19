# Austrian tariffs for the viability study

Study data, not catalog entries: the public catalog (`share/config/tariffs.json`) is frozen
(`tests/test_catalog_frozen.py`). `make_houses` copies both files into every pack because `haeuser.json` sets
`netz.nutzer_tarife` to this folder. Prices as of 2026-12-18, net, each with its origin in `source`.

| Scenario (`haeuser.json`) | Import | Feed-in | Grid area |
|---|---|---|---|
| `duo` | `user_at_vkw_strom_duo` | `user_at_vkw_pv_flex` | `AT-VBG` |
| `dynamisch` | `user_at_vkw_strom_dynamisch` | `user_at_vkw_pv_dynamisch` | `AT-VBG` |
| `tiwag_fix` | `user_at_tiwag_dual_fix_privat` | `user_at_tiwag_flex_pv` | `AT-TIROL` |
| `tiwag_dynamisch` | `user_at_tiwag_flex_privat` | `user_at_tiwag_flex_pv` | `AT-TIROL` |
| `verbund_fix` | `user_at_verbund_v_strom_oesterreich` | `user_at_verbund_abnahme_float` | any |
| `verbund_dynamisch` | `user_at_verbund_v_strom_spot` | `user_at_verbund_abnahme_float` | any |

- Tariffs without a minimum term and without time-limited discounts. The VKW discount (2.80 ct until 2027-03-31)
  is left out on purpose.
- VERBUND is the nationwide supplier of the study. `V-Strom Österreich` is the one exception to the minimum-term rule
  (12 months); it is priced at the rate from the second year on, without the first-year discount of 3.00 ct.
- The summer price (10:00 to 16:00, April to September) is a time rule, not a monthly average as in the catalog
  entry `at_vkw_strom_duo_normalpreis`.
- A pack has one grid area (`annahmen.netzbereich`), so the TIWAG scenarios need a parameter file with `AT-TIROL`.
- TIWAG offers only `flex PV` to new feed-in contracts, so both TIWAG scenarios use it.
- `user_grid_fees.json` has no areas of its own; the generator needs the file.
