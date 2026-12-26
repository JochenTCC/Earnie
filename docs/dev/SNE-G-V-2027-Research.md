# SNE-G-V 2027 — research note (capacity-based grid fee, Austria)

Research date: 2026-10-24. Backlog context: **Earnie-TarEd integration → Capacity charge AT 2027** and **Implement max-power dependent tariff** (Version 2.8). Companion drafts: [Capacity-Peak-Budget-Draft.md](Capacity-Peak-Budget-Draft.md); the maintainer's Leistungstarif concept (private, not published).

Purpose: record what is **final** in the ordinance text, what is still **open**, and where each statement comes from, so the Earnie/Earnie-TarEd design can cite it instead of secondary articles.

## 1. Legal status

| Item | Finding | Source |
|---|---|---|
| Enabling law | ElWG (Elektrizitätswirtschaftsgesetz), BGBl. I Nr. 91/2025, Nationalrat 2025-12-11, Bundesrat 2025-12-17, in force since 2025-12-24 | [S9], [S10] |
| Ordinance | **Systemnutzungsentgelte-Grundsatzverordnung (SNE-G-V)**, BGBl. II Nr. 299/2026, issued 2026-10-12, by the Vorstand of E-Control | [S1] |
| In force | 2027-01-01 (§ 32 Abs. 1); §§ 6 Abs. 3b and 7 Abs. 4b from 2026-10-13 | [S1] |
| Earlier stages | market consultation 2026-02-19 (8 kW split discussed), Begutachtungsentwurf with consultation until 2026-07-24 | [S4], [S5], [S6] |
| Prices | **not** in the SNE-G-V; set by the Tarifverordnung **SNE-T-V** per Netzbereich and Netzebene (ct/kW per month) | [S1], [S2] |

## 2. Rules confirmed from the ordinance text ([S1], read in full §§ 1–35)

- **Billing base:** calendar month, "basierend auf dem höchsten monatlichen Viertelstundenleistungswert" (§ 3 Abs. 1). § 2 Z 17 defines the Viertelstundenleistungswert as the average import or export power over 15 minutes. → Earnie's month-to-date peak = highest clock-aligned 15-min average import power of the calendar month.
- **Netzebene 7 structure:** two monthly capacity prices in ct/kW, one for the share up to 10 kW and one for the remaining share (§ 6 Abs. 2). The text does not say the upper share is more expensive; the E-Control presentation [S3] shows it at double the rate. → The ladder stays two linear segments; keep the slope of segment 2 a parameter.
- **Minimum billing base:** Netzebene 7: 2 kW, except Kleinstanschlüsse (§ 6 Abs. 3 Z 2). The 20 % of contracted power rule applies to Netzebenen 1–6 only (§ 6 Abs. 3 Z 1).
- **Ratio capacity : energy price:** to be raised stepwise in favour of the capacity price (§ 5 Abs. 1); **no quota and no year steps in the text**. E-Control communicates a 50:50 target [S2]; the presentation [S3] quotes end-state values.
- **Transition 2027:** § 6 Abs. 3a covers 2027-01-01 → 2027-11-30, including a flat EUR amount per Zählpunkt for customers without measured 15-min values (§ 6 Abs. 3a Z 1, referring to § 5 Abs. 1 Z 6 SNE-V 2018).
- **Introduction per Netzbereich:** operators report their expected readiness to the regulator by 2026-11-11 (§ 6 Abs. 3b); the dates can be modified per Netzbereich within 2027-01-01 → 2028-06-30 by a further ordinance under § 135 Abs. 1 ElWG. Secondary sources phrase this as "between 1 January 2027 and 1 July 2028, depending on the grid area" [S7].
- **Existing Netzebene-7 connections (§ 34 Abs. 1):** for connections built or contracted before 2027-01-01 the highest of (1) 10 kW, (2) the contracted netzwirksame Leistung as of 2026-12-31, (3) the mean of the two highest monthly 15-min peaks of 2026 (or 2027 if 2026 is missing) is "maßgeblich". Exceptions: Kleinstanschlüsse and connections that were interruptible per § 2 Abs. 1 Z 13 SNE-V 2018 on 2026-12-31 (§ 34 Abs. 2). **Reading:** this fixes the contracted power for grid-fee purposes (Netzbereitstellung / contracted capacity), not the monthly billing base of the capacity price (which is the measured peak with the 2 kW floor). **To verify against the Erläuterungen** before Earnie-TarEd hardcodes anything.
- **No 15-min values:** SNAP and WiNAP do not apply to connections without measured 15-min values (§ 7 Abs. 5). A smart-meter opt-out is not regulated in the text.
- **Rounding:** commercially to two decimals (§ 28 Abs. 2).
- **SNAP / WiNAP windows (§ 7 Abs. 3, 4):** SNAP 1 April → 30 September, 10:00–16:00; WiNAP 1 October → 31 March, 23:00–05:00, first WiNAP from 2027-10-01 (§ 32 Abs. 4). Relevant for the existing SNAP regression case in Earnie-TarEd/Earnie.

## 3. Still open (as of 2026-10-24)

- **Prices per Netzbereich:** SNE-T-V. Consultation announced for end of October 2026 [S7]; final values expected December 2026 [S8]. Indicative **end-state** values from the E-Control presentation of 2026-07-14 [S3]: energy price 4.53 ct/kWh, capacity price 33.82 EUR/kW/a up to 10 kW, 67.64 EUR/kW/a above. Presentation, not ordinance; first-year values will be lower because of the stepwise phase-in.
- **Start date per Netzbereich:** depends on operator readiness (report by 2026-11-11) and a follow-up ordinance.
- **Billing month of the peak:** same month vs. following month is not regulated in the text ([S1]); one operator FAQ describes the higher price "im darauffolgenden Monat" [S7] — operator practice, to be checked per Netzbereich.
- **§ 34 Abs. 1 interpretation:** see above.
- **Phase-in steps:** no numbers in the text; E-Control communication varies between "within three years" and "within the next years" [S2].

### Update 2026-11-07

- **SNE-T-V draft:** in consultation since 2026-10-29, comments until 2026-11-20 [S22]. Tariffs are published for both systems; the new one applies only once a Netzbereich has switched. The press release, its charts and the E-Control pages read give **no capacity price per kW** and no link to the draft text, so catalog values (plan D1) are still out of reach. The chart for the new system shows per-kWh equivalents at an assumed 4 kW and 3,500 kWh a year, for example Austrian average 9.55 ct/kWh, Vorarlberg 6.86 ct/kWh, net [S23]. These are preliminary and not usable as tariff data.
- **Start date:** the press release says the operators decide per Netzbereich, between 2027-01-01 and 2028-07-01 at the latest [S22]. One source gives 2027-12-01 as the default start [S24]. It fits the transition in § 6 Abs. 3a, which ends 2027-11-30, but was not checked against the ordinance. No dates per Netzbereich were published on the pages read; the operators' report is due 2026-11-11.
- **Next check:** after 2026-11-20 and when the final SNE-T-V is out (expected December 2026).

### Update 2026-12-02

- **SNE-T-V 2027 draft text read** [S25] (26 pages, "Entwurf", Regulierungskommission). In force 2027-01-01 (§ 17), replaces the SNE-V 2018. The final SNE-T-V was **not yet published** on 2026-12-02 (no RIS entry found; secondary sources expect the decision in December).
- **Capacity price is a monthly value** in ct/kW (§ 2 Z 4, Erläuterungen: "nicht mehr als Jahres- sondern als Monatswert"), rounded to two decimals. Matches Edibert's `capacity_charges` unit (ct per kW and month).
- **End state, Netzebene 7 (§ 5 Abs. 1 Z 6), per Netzbereich:** LP for the share up to 10 kW, LP above 10 kW, AP, and one SNAP/WiNAP value (80 % of AP, Erläuterungen to Z 5 and 7). The upper LP is **1.5 ×** the lower in every Netzbereich (not 2 × as in the presentation [S3]). Examples (draft values):

  | Netzbereich | LP ≤ 10 kW (ct/kW/month) | LP > 10 kW | AP (ct/kWh) | SNAP / WiNAP | AP interruptible |
  |---|---|---|---|---|---|
  | Vorarlberg | 200 | 300 | 3.77 | 3.02 | 3.95 |
  | Wien | 246 | 369 | 5.58 | 4.46 | 4.90 |
  | Tirol | 245 | 368 | 4.98 | 3.98 | 5.80 |
  | Kleinwalsertal | 583 | 875 | 11.10 | 8.88 | 9.60 |

- **Transition (§ 5 Abs. 2 of the draft):** until a date per Netzbereich that the Regulierungskommission sets after the consultation ("XXX" in the draft), NE 7 has one uniform LP for measured customers, a flat 82.80 EUR/year per metering point for customers without measured power, and own AP / SNAP / WiNAP values. Vorarlberg (§ 5 Abs. 2 Z 1 lit. l, page 6): measured LP 481 ct/kW, AP 2.57, SNAP/WiNAP 2.06; not measured 8,280 ct/year flat, AP 4.20, SNAP/WiNAP 3.36; interruptible AP 3.95, SNAP/WiNAP 3.16. The table header says only "Cent/kW" without a period; by § 2 Z 4 it is a monthly value, but 481 is more than twice the end-state 200 — check before using it.
  - **Who is "nicht gemessen" (checked 2026-12-02 in [S27]):** SNE-G-V § 6 Abs. 3a Z 1 refers to § 5 Abs. 1 Z 6 SNE-V 2018. That table splits NE 7 into "gemessene Leistung", "nicht gemessene Leistung" and "unterbrechbar"; the meaning comes from SNE-V 2018 § 2 Abs. 1 Z 3: for NE 7 users "bei denen keine Messung der Leistung vorgenommen wird", the power-related grid fee is a flat amount per calendar year. So the category depends on whether the operator measures and bills power (Viertelstundenmaximum- or Lastprofilzählung, § 2 Abs. 1 Z 2, 5, 6, 14), not on the meter type; the text does not say that a smart meter with quarter-hour values moves a customer into "gemessen". Reading (not stated in the text): ordinary households are "nicht gemessen" today and stay on a flat amount during the transition, so their monthly peak costs nothing until their Netzbereich switches to the tiered system (regularly 2027-12-01). Not checked: operator practice per Netzbereich.
  - **Values in force in 2026 (SNE-V 2018, version of 2026-05-08, § 5 Abs. 1 Z 6):** flat amount "5 400 /Jahr" (54.00 EUR per year) in every Netzbereich; LP for measured power 4,692 to 8,412 per kW, an annual value (the old definition has no period, the flat amount is per year). Against that, the transition LP of 481 ct/kW per **month** in the draft is 57.72 EUR/kW per year, the same order as today's annual values, which supports the monthly reading of § 2 Z 4. The flat amount rises from 54.00 to 82.80 EUR per year in the draft.
- **Start date confirmed in the ordinance:** SNE-G-V § 6 Abs. 3a and § 7 Abs. 4a set the transition 2027-01-01 → 2027-11-30, so the tiered NE 7 capacity price applies from **2027-12-01** unless a further ordinance moves it per Netzbereich within 2027-01-01 → 2028-06-30 (§ 6 Abs. 3b, § 7 Abs. 4b) [S1]. WiNAP from 2027-10-01. No per-Netzbereich dates published yet.
- **Flexible withdrawal (§ 10 of the draft):** reduced LP (NE 7 Vorarlberg 50.00 ct/kW in the end state, 120.25 in the transition; about 75 % below the regular LP); power above the fixed zone during a restricted period costs **10 ×** the regular LP on top (§ 10 Abs. 3). SNE-G-V: the remaining fixed share on NE 7 is at least 4 kW.
- **Consequence:** catalog values (plan D1) are now available as **draft** values; enter them only once the final SNE-T-V is out, or mark them `draft`. The MILP model (two segments, 2 kW floor, monthly reset) still matches; the segment-2 slope is 1.5 × in the draft.
- **Next check:** final SNE-T-V on RIS (expected December 2026), and the per-Netzbereich start dates.

### Update 2026-12-08

- **Final SNE-T-V 2027 still not published:** no RIS / BGBl. II entry and no E-Control press release on a decision found on 2026-12-08. An operator press release of 2026-12-03 says the ordinance will be issued "noch im Dezember" and that its own figures are based on the consultation draft [S28]. The values in the 2026-12-02 table stay **draft** values.
- **First operator start date (secondary, operator statement):** Wiener Netze (Netzbereich Wien) switches NE 7 to the capacity price **"Anfang 2028"** [S28], i.e. later than the default 2027-12-01 of SNE-G-V § 6 Abs. 3a (movable per § 6 Abs. 3b up to 2028-06-30). No exact day given, and no follow-up ordinance under § 135 Abs. 1 ElWG found that sets it. The same release says most operators have reported their date to E-Control, without naming them. Press coverage of the draft (2026-10-29) already said most operators plan the switch for 2028 [S30]. Not read in a primary legal text.
- **Default start confirmed by a second source:** an operator-group timetable (2026-10-21) gives 2027-12-01 as the NE 7 default, operator reports due 2026-11-11, and 2028-07-01 as the latest start [S29]; consistent with [S1].
- **Vorarlberg:** no start date and no 2027 price sheet from the operator found; the operator's site lists only 2026 price sheets.
- **Household example in [S28] (Wien, draft values):** 2,000 kWh/year, 3 kW peak: about 234 EUR/year in 2026, about 221 EUR in 2027 (old system), about 207.50 EUR with the capacity price. Not usable as tariff data.
- **Next check:** final SNE-T-V on RIS (still expected December 2026); exact start dates per Netzbereich, especially Vorarlberg.

### Update 2026-12-14

- **Final SNE-T-V 2027 still not published:** no RIS / BGBl. II entry found on 2026-12-14; the E-Control consultation page still shows only the draft [S22], and no E-Control press release on a decision was found (press list only partly read). Values in the 2026-12-02 table stay **draft** values.
- **First start dates per Netzbereich (secondary, press report on the draft):** NE 7 capacity price in Netzbereich **Kärnten from 2027-07-01**, **Salzburg from 2027-10-01**, most other operators "spätestens mit 1. Jänner 2028", **Kleinwalsertal from 2028-07-01** [S31]. A regional report says the separate Netzbereich Klagenfurt is excluded from the Kärnten July 2027 date [S32] (search excerpt only). All dates lie within SNE-G-V § 6 Abs. 3b / § 7 Abs. 4b (2027-01-01 → 2028-06-30 transition end) [S1]. [S31] calls its source a draft ordinance of the regulator; this points to the per-Netzbereich dates (the "XXX" in § 5 Abs. 2 of [S25]) being filled in the decided SNE-T-V, but no primary text with these dates was read. The article's date (2026-11-19) does not match the draft's publication (2026-10-29).
- **Vorarlberg (except Kleinwalsertal) and Wien:** no own date in [S31]; Wien stays "Anfang 2028" by the operator [S28], Vorarlberg presumably 2028-01-01 as part of "most operators" (inference, not stated). Still no 2027 price sheet on the Vorarlberg operator's site.
- **Consequence:** the start date is a real per-Netzbereich parameter with values from 2027-07-01 to 2028-07-01, not one national default; enter dates in the catalog only from the final SNE-T-V or an operator announcement.
- **Next check:** final SNE-T-V on RIS with the per-Netzbereich dates in § 5 Abs. 2; confirmation for Salzburg and Vorarlberg.

### Update 2026-12-21

- **Start dates per Netzbereich read in a primary draft text** [S33]: draft amendment of the SNE-G-V (V SNE 02/26, "Entwurf", 5 pages, signed 2026-11-17), based on § 135 Abs. 1 ElWG and on the operators' readiness reports due 2026-11-11. It replaces § 6 Abs. 3a and § 7 Abs. 4a with one transition period per Netzbereich, the same in both paragraphs. The tiered NE 7 capacity price applies from the day after:

  | Netzbereich | Transition ends | Tiered capacity price from (draft) |
  |---|---|---|
  | Kärnten | 2027-06-30 | 2027-07-01 |
  | Salzburg | 2027-09-30 | 2027-10-01 |
  | Burgenland, Klagenfurt, Niederösterreich, Oberösterreich, Linz, Steiermark, Graz, Tirol, Innsbruck, **Vorarlberg**, Wien | 2027-12-31 | **2028-01-01** |
  | Kleinwalsertal | 2028-06-30 | 2028-07-01 |

- **Corrects the 2026-12-14 section:** the dates come from this SNE-G-V amendment, not from the SNE-T-V, and the article date of [S31] fits it. Vorarlberg 2028-01-01 is no longer an inference; it is in the draft text. The default 2027-12-01 of the SNE-G-V in force [S1] applies to no Netzbereich once the amendment is final.
- **Other changes in the amendment draft:** § 9 Abs. 2: for shared energy use in the local area (§ 70 Abs. 6 Z 1–4 ElWG), the quarter-hour power that sets the capacity price is reduced by the shared energy assigned to the user in that quarter hour; the minimum of § 6 Abs. 3 still applies (Erläuterungen). § 14 Abs. 3 and § 18 Abs. 2 are clarifications on the connection fee. § 33 Abs. 3 (new): the transition rules expire on 2028-06-30.
- **Not final yet:** neither the SNE-T-V 2027 nor the amendment is in the federal gazette. All BGBl. II entries from Nr. 330 (2026-11-24) to Nr. 371 (2026-12-18, the newest on RIS on 2026-12-21) were checked by title. Prices and dates stay **draft** values.
- **Consequence:** a household in Vorarlberg pays no peak-based grid fee before 2028-01-01 under the draft. The quarter-hour reduction in § 9 Abs. 2 is not in the MILP model; it matters only for members of a local energy community.
- **E-Control's FAQ confirms the dates [S34]:** Kärnten 2027-07-01, Salzburg 2027-10-01, all others 2028-01-01, Kleinwalsertal 2028-07-01. It describes them as already set by the amendment ("festgelegt"), but the amendment is not promulgated (see above), so they stay draft in the legal sense. The FAQ expects the SNE-T-V to be decided and published in mid-December.
- **§ 34 Abs. 1, existing connections (FAQ [S34]):** 10 kW of netzwirksame Leistung is assigned to every existing customer; higher peaks measured in 2026 (example 15 kW) are granted free of charge, with no back-billing. The FAQ treats this under the connection fee (Netzanschlussentgelt), which supports the reading in section 2 that § 34 does not set the monthly billing base. It is an FAQ, not the Erläuterungen.
- **Not clarified:** neither the FAQ nor the draft amendment addresses the billing month or the quarter-hour alignment of the meter.
- **Next check:** SNE-T-V 2027 and the SNE-G-V amendment in BGBl. II from Nr. 372 on (both are needed by 2027-01-01).

### Update 2026-12-26

- **SNE-T-V 2027 is final:** BGBl. II Nr. 381/2026, issued 2026-12-22, in force 2027-01-01 (§ 17 Abs. 1), replaces the SNE-V 2018 [S35]. The amendment of the SNE-G-V with the start dates per Netzbereich is final as BGBl. II Nr. 372/2026, issued 2026-12-21 [S36]. All tables above that say "draft" are superseded by this section.
- **Netzebene 7 from 2027-01-01** (§ 5 Abs. 1 Z 6 and § 11 lit. b, net; 2026 value → 2027 value, taken from the gazette text by script):

  | Netzbereich | Work price, not measured (ct/kWh) | Work price, measured (ct/kWh) | Capacity price, measured (ct/kW per month) | Grid loss (ct/kWh) |
  |---|---|---|---|---|
  | Burgenland | 8.46 → **8.43** | 5.83 → **5.82** | 637 | 0.000 → **0.000** |
  | Kärnten | 9.67 → **10.52** | 5.47 → **5.95** | 975 | 0.368 → **0.667** |
  | Klagenfurt | 6.90 → **6.26** | 4.36 → **4.05** | 736 | 0.578 → **0.629** |
  | Niederösterreich | 8.79 → **7.52** | 6.65 → **5.96** | 418 | 0.384 → **0.269** |
  | Oberösterreich | 6.29 → **6.42** | 4.68 → **4.75** | 445 | 0.528 → **0.559** |
  | Linz | 5.57 → **5.96** | 3.26 → **3.44** | 572 | 0.487 → **0.306** |
  | Salzburg | 6.59 → **6.40** | 3.91 → **3.81** | 582 | 0.357 → **0.494** |
  | Steiermark | 8.82 → **8.29** | 6.78 → **6.44** | 544 | 0.336 → **0.346** |
  | Graz | 5.17 → **5.36** | 4.23 → **4.32** | 400 | 0.658 → **0.707** |
  | Tirol | 6.81 → **6.66** | 3.66 → **3.59** | 579 | 0.293 → **0.514** |
  | Innsbruck | 8.03 → **8.31** | 5.72 → **5.90** | 723 | 0.453 → **0.612** |
  | Vorarlberg | 4.96 → **4.21** | 2.84 → **2.57** | 481 | 0.393 → **0.487** |
  | Wien | 6.98 → **6.58** | 4.21 → **4.03** | 661 | 0.700 → **0.588** |
  | Kleinwalsertal | 17.73 → **16.67** | 11.40 → **10.72** | 1431 | 0.401 → **0.350** |

- **Flat amount, not measured:** 690 ct per month in every Netzbereich = 82.80 EUR/year (2026: 54.00). The Erläuterungen of the decision name the end of the separate metering fee as the reason.
- **SNAP and WiNAP:** 80 % of the work price in every row (checked by script against the rounded table values). Windows by SNE-G-V § 7 Abs. 3 and 4 [S1]: SNAP 1 April to 30 September 10:00–16:00, WiNAP 1 October to 31 March 23:00–05:00. WiNAP applies from 2027-10-01 (§ 17 Abs. 2 SNE-T-V, § 32 Abs. 4 SNE-G-V). The catalog's WiNAP rule still has the draft's window (22:00–04:00), start 2027-01-01 and no value.
- **Tiered capacity price in 2027** (§ 5 Abs. 2 SNE-T-V): only three Netzbereiche.

  | Netzbereich | From | Up to 10 kW (ct/kW per month) | Above 10 kW | Work price (ct/kWh) | SNAP / WiNAP |
  |---|---|---|---|---|---|
  | Kärnten | 2027-07-01 | 351 | 527 | 7.79 | 6.23 |
  | Klagenfurt | 2027-07-01 | 250 | 375 | 5.68 | 4.54 |
  | Salzburg | 2027-10-01 | 210 | 315 | 5.18 | 4.14 |

- **Other Netzbereiche** (SNE-G-V § 6 Abs. 3a as amended): transition until 2027-12-31, Kleinwalsertal until 2028-06-30. Their prices for the tiered structure are not in this ordinance. Klagenfurt switches with Kärnten, unlike in the draft of 2026-11-17.
- **Consequence for the catalog:** an area holds one work price without a validity date. The change on 2027-01-01 can replace the values; the change within the year in Kärnten, Klagenfurt and Salzburg needs either a second catalog update or dated area prices in the tariff format.

## 3a. Does the meter count on whole quarter hours? (research 2026-11-07)

Question: can Earnie measure in step with the official meter, without reading it?

| Region | Finding | Source | Level |
|---|---|---|---|
| AT | The value is the average power over a 15-minute market interval (SNE-G-V § 2 Abs. 1 Z 17). No statement on start times. Market interval not looked up in the ElWG. | [S1] | law, read |
| AT | The meter has an internal clock and calendar, remote synchronisation is provided for, values carry a timestamp (IMA-VO § 3 Z 2, Z 9). No alignment, no limit for the deviation, no synchronisation interval. | [S16] | law, read through a fetch summary |
| AT | Quarter-hour values may be meter readings, energy or average power depending on the meter type; meter readings "at the 15th minute". | [S17] p. 6 ff. | code of conduct, read |
| AT | Market rules chapter 6, V3.8: time zones and daylight saving of the data format; a text search finds no clock accuracy limit. Newer versions of the rules exist and were not read. | [S18] | market rules, searched |
| AT | Customer interface in Styria: push every 10 s, meter time with seconds and a summer-time flag, import and export counters in Wh. The example telegram has no running-average or peak register. | [S19] | operator document, 2024, one example |
| BE-VL | Fixed windows xxh00–xxh15 and so on, on the meter's internal clock. Import direction only, phases added first. The meter clock can be several seconds off the home system's, and it alone counts. P1 exposes the running average and the month peak. | [S20] | operator application note |
| DE | Time of a meter reading against legal time within ±27 s (3 % of 15 min), spacing of readings within ±9 s (PTB-A 50.8, as quoted in a talk). | [S21] | PTB talk 2016, not the rule itself |

**Conclusion:** clock-aligned quarter hours are the working assumption for Austria, supported by the market interval and by Flanders, but no Austrian text read states them, and none gives a tolerance. An answer would have to come from E-Control, an operator or a meter data sheet. A field comparison with the operator's quarter-hour export tests it in practice. Earnie's error from a clock offset is at most step of import power × offset / 900 s, for example 0.30 kW at 10 kW and 27 s. Consequences: `docs/dev/max-power-tariff-plan.md`, section **Meter timing**.

## 4. Consequences for the backlog items

- The MILP design (peak variable, convex two-segment ladder, 2 kW minimum, monthly reset) matches the final text. No model change needed.
- Prices, start date, minimum and segment slopes are **parameters per grid area supplied by Earnie-TarEd**, never hardcoded in Earnie; this lets *Leistungstarif part 2* ship before the SNE-T-V values are published.
- The 2 kW floor means a household peak budget below 2 kW buys nothing; the budget loop should treat 2 kW as the lower bound.
- The 10 kW split applies to the **measured** peak on Netzebene 7 regardless of § 34; the § 34 value only matters if a Netzbereich bills a contracted-power component — keep a hook, do not model it until the SNE-T-V shows such a line.

## 5. Sources

Primary:

- [S1] RIS, BGBl. II Nr. 299/2026 — Systemnutzungsentgelte-Grundsatzverordnung (full text): <https://www.ris.bka.gv.at/Dokumente/BgblAuth/BGBLA_2026_II_299/BGBLA_2026_II_299.html>
- [S2] E-Control, "Neue Regeln für die Energiewende" (SNE-G-V landing page, decided version plus Erläuterungen, 2026-10-12): <https://www.e-control.at/marktteilnehmer/strom/sne-g-v/neue-regeln-fuer-die-energiewende>
- [S3] E-Control, Karin Emberger, Fachveranstaltung Grundsatzverordnung 2026-07-14 (slides with indicative end-state prices): <https://www.e-control.at/documents/1785851/1811582/03-Karin-Emberger-FachVA-GrundsatzVO-14072026.pdf/ea12f281-8d5e-3724-9869-b9014f0fab92?t=1784034800793>
- [S4] E-Control, SNE-G-V Begutachtungsentwurf samt Erläuterungen (V SNE 01/26): <https://www.e-control.at/documents/1785851/0/V+SNE+01_26+SNE-G-V+Begutachtungsentwurf+samt+Erl%C3%A4uterungen.pdf>
- [S5] E-Control, Marktkonsultation SNE-G-V Teil 1, 2026-02-19: <https://www.e-control.at/documents/1785851/0/Marktkonsultation+SNE-GV+Teil+1_20260219_1v0.pdf/c37b0eeb-080d-fd5c-9c4a-86b75b5f2051?t=1771832185841>
- [S6] Oesterreichs Energie, Stellungnahme zur SNE-G-V (Netz), 2026: <https://oesterreichsenergie.at/fileadmin/user_upload/Oesterreichs_Energie/Publikationsdatenbank/Stellungnahmen/Stellungnahmen_2026/OE-STN-SNE-G-V_Netz_u.pdf>

Secondary (operator / industry / press, for timelines and examples only):

- [S7] Energie NÖ, "Neue Netzentgelte ab 2027: Was die SNE-G-V für Haushalte bedeutet" (introduction window 2027-01-01 → 2028-07-01, SNE-T-V consultation end of October 2026): <https://www.energie-noe.at/neue-netzentgelte-ab-2027>
- [S8] pvrechner24, "Netzentgelt-Reform 2027" (status September 2026, SNE-T-V expected end of 2026): <https://www.pvrechner24.at/blog/netzentgelt-reform-2027-pv-speicher-eauto>
- [S9] ebz-photovoltaik, ElWG-Beschluss (Nationalrat / Bundesrat dates, BGBl. I Nr. 91/2025): <https://ebz-photovoltaik.at/elwg-beschluss-oesterreich/>
- [S10] ORF Kärnten, "Leistungsorientierte Netztarife ab 2027": <https://kaernten.orf.at/stories/3350801/>
- [S11] Wiener Stadtwerke, SNE-G-V Begutachtung (consultation until 2026-07-24, 8 → 10 kW change): <https://positionen.wienerstadtwerke.at/aktuelles/systemnutzungsentgelte-grundsatz-verordnung-begutachtung>
- [S12] stromliste.at, "Leistungstarif 2027" (overview, 60:40 start ratio claim, unverified): <https://stromliste.at/strompreis/zusammensetzung/netzentgelte/leistungstarif>
- [S13] Oesterreichs Energie, FAQ Systemnutzungsentgelte-Grundsatzverordnung (PDF, not machine-readable in this research; open manually): <https://oesterreichsenergie.at/fileadmin/user_upload/FAQ_Systemnutzungsentgelte-Grundsatzverordnung.pdf>
- [S14] HLK, "Strom-Kunden sollten ab 2027 auf ihr Nutzungsverhalten achten": <https://hlk.co.at/heizung/strom-kunden-sollten-ab-2027-auf-ihr-nutzungsverhalten-achten/>
- [S15] photovoltaik-service.at, "Was das SNE-G-V bedeutet" (E-Control household example: 7,000 kWh, 11 kW peak, +21 % / −8.5 %, from the draft): <https://photovoltaik-service.at/was-das-sne-g-v-bedeutet>

Added 2026-11-07 for section 3a:

- [S16] RIS, BGBl. II Nr. 339/2011, Intelligente Messgeräte-Anforderungsverordnung (IMA-VO): <https://www.ris.bka.gv.at/Dokumente/BgblAuth/BGBLA_2011_II_339/BGBLA_2011_II_339.html>
- [S17] Oesterreichs Energie / VÖEW, Verhaltensregeln Smart Meter (version of 2021-07-27): <https://oesterreichsenergie.at/fileadmin/user_upload/Smart_Meter-Plattform/Verhaltensregeln_idF_27.7.2021.pdf>
- [S18] E-Control, Sonstige Marktregeln Strom Kapitel 6, Version 3.8: <https://www.e-control.at/documents/1785851/1811582/SoMa_6_V3.8_clean.pdf/7ce1ebeb-8b6a-e93e-4e0e-5bd72e643611?t=1631299918433>
- [S19] Energienetze Steiermark, Aktivierung und Nutzung der Kundenschnittstelle (03/2024): <https://www.e-netze.at/downloads-data/pdf.aspx?pdf=EN_Update+Kundenschnittstelle+Smart+Meter+%2803_2024%29_WEB_RGB.pdf>
- [S20] Fluvius, Application note: Usage of maximum demands, month peaks: <https://partner.fluvius.be/sites/fluvius/files/2025-11/usage-of-maximum-demands-month-peaks.pdf>
- [S21] PTB, C. Leicht and R. Cuerdo, Latenzzeitmesseinrichtung für moderne elektronische Zähler (2016-05-11): <https://www.ptb.de/cms/fileadmin/internet/Veranstaltungen/2016/02_Leicht_Cuerdo.pdf>

- [S22] E-Control, press release on the tariff consultation, 2026-10-29: <https://www.e-control.at/documents/d/guest/2026_10_28_stromnetzentgelte_begutachtung_final_final-pdf>; consultation page: <https://www.e-control.at/begutachtungsentwurf-systemnutzungstarife-verordnung-2027>
- [S23] E-Control, chart of household grid fees from 2027, new system (consultation draft): <https://www.e-control.at/documents/d/guest/stromnetzengelte-darstellung-neue-systematik-1-jpg>
- [S24] Wiener Stadtwerke, "Systemnutzungsentgelte neu geregelt", 2026-10-14: <https://positionen.wienerstadtwerke.at/aktuelles/sne-g-vo>

Added 2026-12-02:

- [S25] E-Control, SNE-T-V 2027 Begutachtungsentwurf (26 pages, text extracted from the PDF): <https://www.e-control.at/documents/d/guest/snt-v-2027-begutachtungsentwurf-pdf>
- [S26] Haslinger / Nagele, "E-Control erlässt Netzentgelte-Verordnung", 2026-10-14 (final SNE-G-V vs. draft: WiNAP 23–5 h, seasonal storage > 10 h): <https://www.haslinger-nagele.com/e-control-erlaesst-netzentgelte-verordnung/>
- [S27] RIS, Systemnutzungsentgelte-Verordnung 2018 (SNE-V 2018), consolidated version of 2026-05-08, as a PDF copy from an operator site (text extracted): <https://www.bg-energie.at/media/pages/downloads/b24faa1df2-1784710478/sne-v2018-fassung-vom-08.05.2026.pdf>

Added 2026-12-08:

- [S28] Wiener Netze via APA-OTS, "Was bedeuten die neuen Stromnetzentgelte konkret?", 2026-12-03 (switch "Anfang 2028", SNE-T-V expected in December): <https://www.ots.at/presseaussendung/OTS_20261203_OTS0101/was-bedeuten-die-neuen-stromnetzentgelte-konkret>
- [S29] Wiener Stadtwerke, "Zeitplan Umsetzung neues Tarifsystem", 2026-10-21: <https://positionen.wienerstadtwerke.at/wissenshub/grafiken/zeitplan-tarifsystem-stromnetzentgelte>
- [S30] ORF, "Netzentgelte für Strom sinken 2027 im Großteil des Landes", 2026-10-29: <https://orf.at/stories/3446525/>

Added 2026-12-14:

- [S31] ORF, "Umstellung der Netzgebühren: Leistungspreise ab 2028", dated 2026-11-19 (start dates Kärnten, Salzburg, Kleinwalsertal): <https://orf.at/stories/3448651/>
- [S32] weekend.at, Kärnten, "Stromrechnung 2027: neue Netztarife" (Klagenfurt excluded from July 2027; search excerpt only): <https://www.weekend.at/bundesland/kaernten/stromrechnung-2027-neue-netztarife>

Added 2026-12-21:

- [S33] E-Control, draft amendment of the SNE-G-V (V SNE 02/26, Begutachtungsversion, signed 2026-11-17, text extracted from the PDF): <https://www.e-control.at/documents/d/guest/v-sne-02_26-novelle-der-sne-g-v-begutachtungsversion-pdf>
- [S34] E-Control, FAQ "Neue Tarifstruktur" (undated, read 2026-12-21): <https://www.e-control.at/marktteilnehmer/strom/sne-g-v/faq-neue-tarifstruktur>

Added 2026-12-26:

- [S35] BGBl. II Nr. 381/2026, SNE-T-V 2027 (§§ 5, 11, 17 read): <https://www.ris.bka.gv.at/eli/bgbl/II/2026/381/20261222>
- [S36] BGBl. II Nr. 372/2026, amendment of the SNE-G-V: <https://www.ris.bka.gv.at/eli/bgbl/II/2026/372/20261221>

Verification level: [S1] read in full; [S2] read as summary only; [S3]–[S6] located, key figures taken from search excerpts; secondary sources not independently verified. Re-check [S2] and the SNE-T-V when the consultation draft is published.
