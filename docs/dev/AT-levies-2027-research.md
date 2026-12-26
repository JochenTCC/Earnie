# Austrian levies 2027 — research note (levy set of the grid catalog)

Research date: 2026-12-10. Backlog context: **Grid catalog upkeep → Levy set 2027** (Version 2.8.1). Catalog: `share/config/grid_fees.json`, `levy_sets.AT_NE7_LEVIES_2026`. Grid fees per Netzbereich (SNE-T-V 2027) are tracked in [SNE-G-V-2027-Research.md](SNE-G-V-2027-Research.md).

## 0. Update 2026-12-26 — law texts read (replaces the open points of sections 1 to 4)

Read in the federal gazette (RIS) and in the consolidated EAbgG, version of 2026-12-26.

| Component (`id`) | Value for 2027 | Passage | Status |
|---|---|---|---|
| `electricity_levy` | **1.5 ct/kWh** | EAbgG § 4 Abs. 2: „Die Abgabe beträgt 0,015 Euro je kWh." The reduced rates of § 7 Abs. 16 apply only to „Vorgänge nach dem 31. Dezember 2025 und vor dem 1. Jänner 2027". The amendment history ends with BGBl. I Nr. 95/2025 [L10] | final |
| `renewables_flat_fee` | **0 EUR/year** | EAG § 73 Abs. 1, sentence added by BGBl. I Nr. 112/2026, Z 78 (issued 2026-12-23, in force 2027-01-01 by § 103 Abs. 15 Z 2): „Für das Kalenderjahr 2027 ist keine Erneuerbaren-Förderpauschale zu entrichten." [L11] | final |
| `renewables_contribution`, `renewables_contribution_loss`, `renewables_contribution_flat` | not set | EAG § 75 Abs. 2: set every year in advance by ordinance. The ordinance for 2026 (BGBl. II Nr. 301/2025) covers „das Kalenderjahr 2026" only. No ordinance for 2027 found in the RIS on 2026-12-26 (search by title; newest gazette entry seen is of 2026-12-23) | **open**, 0 is announced [L4] |

- **Corrects section 3:** the zero for the Förderpauschale stands in the law itself. The plenary changed the committee version, so no ordinance is needed for it.
- **Still missing for the 2027 levy set:** only the Erneuerbaren-Förderbeitragsverordnung 2027. Those of 2022, 2023 and 2025 were issued between 27 and 30 December.
- **Grid fees 2027 are final too:** SNE-T-V 2027, see [SNE-G-V-2027-Research.md](SNE-G-V-2027-Research.md), update 2026-12-26. The catalog should change to 2027 in one step (work prices, grid loss, flat amount, levies).

## 1. Result per catalog component (status 2026-12-10)

| Component (`id`) | 2026 in the catalog | 2027 | Status 2026-12-10 |
|---|---|---|---|
| `electricity_levy` | 0.1 ct/kWh (households) | **1.5 ct/kWh** | Follows from current law (sunset), per secondary sources [L1], [L2]; the law text itself was not read |
| `renewables_flat_fee` (Erneuerbaren-Förderpauschale) | 19.02 EUR/year | expected **0** | Announced [L4]; the zero needs an ordinance that is not published |
| `renewables_contribution`, `renewables_contribution_loss`, `renewables_contribution_flat` (Erneuerbaren-Förderbeitrag) | 0.583 / 0.364 ct/kWh, 0.037 ct/kWh, 3.796 EUR/year | expected **0** | Announced [L4]; the 2027 ordinance is not published |

## 2. Elektrizitätsabgabe

- The reduced rates (households 0.1 ct/kWh, others 0.82 ct/kWh) apply to events after 2025-12-31 and before 2027-01-01 (EAbgG § 7 Abs. 16, introduced by BGBl. I Nr. 95/2025) [L1], [L2]. From 2027-01-01 the regular rate of § 4 Abs. 2 EAbgG applies again: 1.5 ct/kWh, the same for households and businesses.
- No extension: the Greens' motion 1050/A was postponed in the Finanzausschuss on 2026-09-29 [L3], [L8]; the Budgetbegleitgesetz 2027–2028 and the Abgabenänderungsgesetz 2026 do not change the rate [L1]. The BMF says the reduction ends at the end of 2026 [L4].
- **To verify:** read EAbgG § 4 Abs. 2 and § 7 Abs. 16 in the RIS before the value goes into the catalog.

## 3. Erneuerbaren-Förderpauschale and -Förderbeitrag

- **Announcement:** BMF press release of 2026-11-15: in 2027 both the Förderbeitrag and the Förderpauschale are suspended completely, about 50 EUR gross a year for a household with 3,500 kWh [L4]. Not limited to households (business examples in the same release).
- **Law:** EAG amendment, motion 1195/A (filed 2026-11-18), committee report 770 d.B. (2026-11-26, ÖVP, SPÖ, NEOS for, FPÖ, Greens against) [L5], [L6]. On the agenda of the Nationalrat on 2026-12-10, status "Beschlossen" on the parliament page, no vote result shown; press reports of the same day say the Greens supplied the two-thirds majority needed for the constitutional provisions [L7], [L9].
- **What the law text says (committee version):** it sets no zero for 2027. New sentence in § 73 Abs. 7 EAG: the minister may adjust the levying of the Förderpauschale for the following calendar year by ordinance if a financing forecast supports it; per the explanatory notes the new setting then applies for three further years. § 75 EAG (Förderbeitrag) changes only in wording; the Förderbeitrag is set by ordinance every year anyway. In force 2027-01-01 (§ 103 Abs. 15 EAG of the bill).
- **So the zeros for 2027 come by two ordinances:** an amendment of the Erneuerbaren-Förderpauschale-Verordnung 2025 (BGBl. II Nr. 416/2024, which sets 19.02 EUR for 2025–2027) and an Erneuerbaren-Förderbeitragsverordnung 2027. Neither was found on 2026-12-10.
- **Not checked:** whether the plenary vote changed the committee text (amendment with the Greens), and whether the Bundesrat still has to vote.

## 4. Consequences for the catalog

- Add a levy set `AT_NE7_LEVIES_2027` only when the two ordinances are published in BGBl. II; then take the values from the ordinance text (zero or not) and cite them per component, like the 2026 set.
- `electricity_levy` 1.5 ct/kWh can go into that set after the RIS check of § 2.
- The earnie-server grid file item (renewables contribution on the flat fee) applies only to 2026 if the 2027 Förderbeitrag is zero.
- Without the 2027 set the catalog keeps the 2026 values after 2027-01-01. If both ordinances set 0, that overstates the renewables levies by about 0.62 ct/kWh plus 22.82 EUR/year and understates the Elektrizitätsabgabe by 1.4 ct/kWh (net, unmetered NE 7).

## 5. Sources

- [L1] stromliste.at, "Elektrizitätsabgabe 2027: zurück auf 1,5 Cent", updated 2026-11-30: <https://stromliste.at/aktuelles/elektrizitaetsabgabe-2027>
- [L2] steiermark.biz, "Strom wird billiger: Regierung setzt Ökostromabgaben aus", status 2026-11-10: <https://steiermark.biz/oekostromabgaben-2027-ausgesetzt-strom-billiger-steiermark/>
- [L3] Parliament, motion 1050/A (Elektrizitätsabgabegesetz, Änderung): <https://www.parlament.gv.at/gegenstand/XXVIII/A/1050>
- [L4] BMF press release, 2026-11-15: <https://www.bmf.gv.at/presse/pressemeldungen/2026/november-2026/oekostrompauschale.html>
- [L5] Parliament, motion 1195/A (EAG, ÖSG, Änderung): <https://www.parlament.gv.at/gegenstand/XXVIII/A/1195>
- [L6] Parliament, committee report 770 d.B.: <https://www.parlament.gv.at/gegenstand/XXVIII/I/770>; law text <https://www.parlament.gv.at/dokument/XXVIII/I/770/fnameorig_1793043.html>
- [L7] OTS, SPÖ press release on the energy package, 2026-12-10: <https://www.ots.at/presseaussendung/OTS_20261210_OTS0183/spoe-schroll-zu-energie-paket-wir-greifen-in-die-preise-ein-und-sorgen-vor>
- [L8] OTS, Finanzausschuss, 2026-09-29: <https://www.ots.at/presseaussendung/OTS_20260929_OTS0144/finanzausschuss-diskutiert-forderungen-der-gruenen-zur-elektrizitaetsabgabe-energiekrisenbeitraege-und-dienstwaegen>
- [L9] MeinBezirk, "Nationalrat beschließt Strompaket", 2026-12-10: <https://www.meinbezirk.at/c-politik/nationalrat-beschliesst-strompaket-fuer-kuenftige-preisschocks_a9063308>
- Ordinances 2026 (catalog sources): BGBl. II Nr. 301/2025 (Förderbeitrag 2026), BGBl. II Nr. 416/2024 (Förderpauschale 2025–2027), BGBl. I Nr. 95/2025 (Elektrizitätsabgabe).
- [L10] RIS, Elektrizitätsabgabegesetz, consolidated version of 2026-12-26: <https://www.ris.bka.gv.at/GeltendeFassung.wxe?Abfrage=Bundesnormen&Gesetzesnummer=10005027>
- [L11] BGBl. I Nr. 112/2026, amendment of the EAG and the ÖSG 2012: <https://www.ris.bka.gv.at/eli/bgbl/I/2026/112/20261223>
