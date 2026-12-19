# Setup assistant — concept (SetupAssistant P0)

Dec 11, 2026 · **Concept decided by the maintainer 2026-12-11; P1 built 2026-12-11** · Backlog: `backlog/Backlog.md`, **Epic SetupAssistant** (Version 2.9)

Marks: **[Decided]** (maintainer, with date), **[Proposal]**, **[Open]**, **[Finding]**.

## 1. Goal and decisions so far

A new user reaches a first meaningful result without knowing Earnie's data model. The assistant asks in
terms the user knows, derives the model values, shows them as a proposal and writes only what the user
confirms. It is not a wizard over today's forms: it has its own questions, and the forms stay as the
expert view of the same data.

**[Decided 2026-12-11]**

| No. | Topic | Decision |
| --- | --- | --- |
| D1 | Target users of the tests from 2027-01-14 | Users **without a backend**: online demo / planning only. The path ends at the first result in the Szenarien-Explorer, not at a Live plan. |
| D2 | Kind of assistant | **Rule-based interview**: deterministic, works offline, testable. No LLM. |
| D3 | Derivations needed for the tests | **Household from persons and appliances**, **EV from distances**. |
| D4 | Device catalog | **Type defaults** in one maintained JSON file (appliances per efficiency class, EV classes, battery / inverter rules of thumb). No product list. |
| D5 | Heating | **Not before the tests** (P5). The proposal says visibly that heating is not considered yet. |
| D6 | Place search | **Geocoder**: address / place search like the location input of Home Assistant (type an address, pick a hit, see and correct the position). Service: Open-Meteo geocoding; without internet the step shows the error and takes coordinates by hand. |
| D7 | Comparison scenarios | What the user marked „planen“, plus „mit dynamischem Tarif“ for users with a fixed tariff. |
| D8 | Phases | P1–P4 for the tests of 2027-01-14, P5–P7 after them (section 9). |

Later phases (after the tests): heating from building data, absences with templates, the path to Live
(find the backend, read devices, propose bindings).

## 2. Today's path (finding)

**[Finding]** Survey of `main`, 2026-12-11:

- An empty install starts with an empty house profile list, empty components and one scenario `live`
  without references (`runtime_store/bootstrap.py`). The online demo shows a welcome text that sends the
  user to three pages (`runtime_store/cloud_demo.py`).
- To get a first Explorer result the user fills in: Hausprofil (label, Jahresverbrauch, Personen,
  coordinates, country, grid area), then each consumer field by field (generic about 10 inputs, EV about
  18 with the schedule, heating about 18), then on other tabs inverter (about 9), PV array (about 5) and
  battery (about 22), then in the Szenarienkonfigurator the references and both tariffs, then the
  Szenarien-Explorer. That is five places and more than 60 inputs for a house with PV, battery, one EV
  and two appliances.
- `ui/setup_progress.py` / `ui/setup_readiness.py` list what is missing, but do not help to fill it in.
  The notice demands a battery although a plant without one is valid.
- There is no device catalog: one inverter preset, type defaults for heat sources
  (`share/config/heat_source_defaults.json`) and hard-coded stub values in the Loxone import (EV 50 kWh,
  heat pump 3.5 kW).
- There is no standard load profile. Without a CSV the hourly data are built from the modelled consumers
  plus the base load (`data/cons_data_house_profile.py`); the base load is Jahresverbrauch minus the
  modelled consumers (`house_config/baseload.py`). So the consumers the assistant creates shape the load
  curve directly.
- A reference value per household size exists (`house_config/household_reference.py`: 1,700 / 3,400 /
  4,200 / 4,700 kWh/a for 1 / 2 / 3 / 4+ persons), used only for a warning.
- Absences are one switch („Abwesend / Urlaub“) plus per-consumer opt-ins; there are no dated periods.
- Only the Loxone import reads devices from a backend; it does not read PV power or battery capacity.

## 3. Principles

1. **Ask what the user knows.** Persons, appliances on hand, kilometres driven, the electricity bill.
   Never a model term (rest SoC, runs per week, kW per K).
2. **Derive, show, confirm.** Every derived value appears in a proposal with its origin: *your answer*,
   *type default*, *calculated* (with the inputs). Nothing is written before „Übernehmen“
   (`no-implicit-fallbacks.mdc`).
3. **Few questions, each optional where a default exists.** A skipped optional question shows up in the
   proposal as a type default, visibly, not silently.
4. **The answers are kept.** They are stored apart from the configuration, so the assistant can be
   opened again, changed and re-applied, and so later phases (absences, heating, Live) continue from
   them.
5. **The forms stay the truth for experts.** The assistant writes ordinary profile, component and
   scenario objects through the existing stores. Whatever it wrote can be edited in the forms.
6. **Question list as data.** Until the epic ParamRelevance ranks the inputs, the questions are chosen by
   judgement; they live in one module so they are cheap to change.

## 4. The interview

One page „Einrichtung“, landing page while no house profile exists. One topic per step, a progress row
on top, „Zurück“ / „Weiter“, the step can be left and resumed. Seven steps, about 3 minutes for a simple
house.

| Step | Questions (user terms) | Required |
| --- | --- | --- |
| 1 Haus | Place (search by name or postcode) → coordinates, country, time zone; grid operator (list filtered by country / region) | place, grid operator |
| 2 Haushalt | Persons; somebody at home during the day on workdays (yes / no / partly); Jahresverbrauch from the bill (optional, „weiß ich nicht“) | persons |
| 3 Geräte | Tick what is there: Waschmaschine, Trockner, Geschirrspüler; per appliance the efficiency class (A–G, or „weiß ich nicht“ → age: new / up to 10 years / older) | none |
| 4 E-Auto | Number of cars. Per car: size (Kleinwagen / Kompakt / SUV, Limousine / Transporter) or own consumption and battery; km on a workday, km on a weekend day; leaves at / back at on workdays; wallbox power (3.7 / 11 / 22 kW) | per car: size, km |
| 5 PV und Batterie | PV: yes / no / „planen“; power in kWp, direction (compass rose with 8 points), roof pitch (flat / normal / steep or degrees). Battery: yes / no / „planen“; usable capacity in kWh | kWp, kWh when „yes“ |
| 6 Strom | Import: supplier tariff from the list, or own fixed price in ct/kWh; export: tariff from the list or own price | both |
| 7 Vorschlag | Proposal cards (section 6), „Übernehmen“, then „Jetzt rechnen“ | |

Notes:

- Step 3 lists only appliances Earnie can shift. Fridge, cooking, lighting stay in the base load and are
  not asked.
- „Planen“ in step 5 means the user has no PV / battery and wants to know what one would bring: the
  assistant creates comparison scenarios (section 5.5) instead of a component of the reference.
- Heating is not asked before the tests (D5). A tester with a heat pump enters the
  Jahresverbrauch including heating; the proposal says that heating is not modelled yet.

## 5. Derivations

All derivations are pure functions `answers + type defaults → proposal`. The type defaults live in
`share/config/setup_type_defaults.json` with a source note per block (same style as
`heat_source_defaults.json`); the values in this section are examples to be fixed in P1–P3 with their
sources.

### 5.1 Haus

Place search → `latitude`, `longitude`, `land`, `region`, `timezone_name`; grid operator →
`netznutzung.area_id`. The place search is a geocoder (D6): the user types an address or place, picks
one of the hits and sees the position on a small map; the coordinates stay editable. Earnie has no
geocoder today; P1 adds a client for the Open-Meteo geocoding API (place names and postcodes; whether
street addresses resolve well enough is checked in P1, otherwise the hit is the place and the user
moves the position). Only the typed search text leaves the machine; the user docs say so. No answer
from the service is an error on the step with the manual coordinate fields, never a default position.

### 5.2 Haushalt and Jahresverbrauch

- With a bill value: `annual_kwh` = the bill value. The proposal compares it with the reference per
  household size plus the derived large consumers (EV) and says when it is far off.
- Without: `annual_kwh` = reference per household size (`household_reference_kwh`) + EV energy from
  5.4. Origin „calculated“, shown with both terms.
- `persons` as answered. „At home during the day“ selects the start-hour column of the appliance
  defaults (5.3) and nothing else in the first build.

### 5.3 Appliances → `generic` consumers

Per ticked appliance one consumer of type `generic`:

| Model value | From |
| --- | --- |
| energy per run, run length → `nominal_power_kw`, `schedule.duration_h` | type default by appliance and efficiency class (EU label: kWh per cycle / per 100 cycles); age band maps to a class |
| `schedule.runs_per_week` | type default by appliance × persons (e.g. washing machine: 1 person 2, 2 persons 3, 3 persons 4.5, 4+ persons 6) |
| `schedule.start_hour`, `start_shift_h` | type default by appliance × „at home during the day“ (e.g. dishwasher after dinner, may shift until the morning) |
| `annual_kwh` | calculated: energy per run × runs per week × 52 |

The consumers are created without bindings (planning only). The sum of the appliances must stay below
the household share of `annual_kwh`; if not, the proposal shows the conflict and the user corrects an
answer (no silent trimming).

### 5.4 EV from distances

Per car one `ev` consumer and, when a wallbox power is given, one wallbox component:

| Model value | From |
| --- | --- |
| `battery_capacity_kwh`, consumption in kWh/100 km | type default by size, or the user's own values |
| `charging_schedule.weekday.daily_rest_soc` | calculated: target SoC − km workday × consumption / capacity |
| `charging_schedule.weekend.daily_rest_soc` | same with km weekend day |
| `car_available_from_hour`, `ready_by_hour` (weekday) | „back at“ / „leaves at“ |
| weekend hours | type default (car at home, ready in the morning), shown as such |
| `target_soc_percent`, `charging_efficiency` | type default |
| `phases`, `min_current_a`, `max_current_a`, wallbox | from the wallbox power (3.7 kW → 1 phase 16 A; 11 kW → 3 phases 16 A; 22 kW → 3 phases 32 A) |

A distance that needs more than the usable band (rest SoC below the minimum) is an error on the step,
with the numbers („120 km brauchen 22 kWh, das Auto hat 18 kWh nutzbar“).

### 5.5 PV, battery, scenarios

- PV „yes“: one inverter and one PV array (`kwp`, azimuth from the compass point, tilt from the pitch
  choice). The inverter's `max_pv_input_kw` and AC power come from a rule of thumb on kWp (type
  default), efficiency from the type default.
- Battery „yes“: one battery with the capacity; charge / discharge power from a rule of thumb
  (type default, e.g. 0.5 C), efficiency, SoC band and wear from type defaults.
- The scenario `live` becomes the reference: house profile, the components the user has, both tariffs.
- „Planen“: additional scenarios next to the reference, e.g. „mit Batterie 10 kWh“ or „mit PV 8 kWp“,
  sized by a rule of thumb from `annual_kwh` (type default) and named so that the Explorer table reads
  by itself.
- If the user has a fixed tariff, one more scenario „mit dynamischem Tarif“ with the default dynamic
  tariff of the country (type default), because that comparison is what most testers come for (D7).

### 5.6 Strom

Tariff ids from the seeded catalog, or user-fixed tariffs with the entered cent values.

## 6. Proposal and confirmation

The last step shows one card per topic. Each card has a headline in user terms, the derived values with
their origin, and a link „Antworten ändern“ back to the step.

```
┌ Einrichtung ─ 1 Haus ✓ ─ 2 Haushalt ✓ ─ 3 Geräte ✓ ─ 4 E-Auto ✓ ─ 5 PV ✓ ─ 6 Strom ✓ ─ 7 Vorschlag ┐
│                                                                                                      │
│  Haushalt                                                           [Antworten ändern]               │
│  3 Personen, tagsüber teilweise zu Hause                                                             │
│  Jahresverbrauch        6.050 kWh   berechnet: 4.200 (3 Personen) + 1.850 (E-Auto)                   │
│                                                                                                      │
│  Geräte                                                             [Antworten ändern]               │
│  Waschmaschine  Klasse C    0,6 kWh je Lauf · 4,5 Läufe/Woche · 140 kWh/Jahr     Typ-Vorgabe         │
│  Geschirrspüler Klasse D    0,85 kWh je Lauf · 5 Läufe/Woche · 220 kWh/Jahr      Typ-Vorgabe         │
│  Start meist abends, Earnie darf bis zum Morgen verschieben                                          │
│                                                                                                      │
│  E-Auto „Kompakt“                                                   [Antworten ändern]               │
│  58 kWh Akku · 17 kWh/100 km                                                     Typ-Vorgabe         │
│  Werktag 40 km  → kommt mit 68 % zurück        berechnet: 80 % − 40 km × 17 / 58                     │
│  Wochenende 15 km → kommt mit 76 % zurück      berechnet                                             │
│  weg 7:00, zurück 17:30 · Wallbox 11 kW                              Ihre Angabe                     │
│                                                                                                      │
│  PV und Batterie                                                    [Antworten ändern]               │
│  PV 8,2 kWp, Süd-West, normale Dachneigung (35°)                     Ihre Angabe                     │
│  Batterie: keine. Earnie rechnet zum Vergleich „mit Batterie 10 kWh“            Typ-Vorgabe          │
│                                                                                                      │
│  Szenarien                                                                                           │
│  Referenz (Ihr Haus heute) · mit Batterie 10 kWh · mit dynamischem Tarif                             │
│                                                                                                      │
│  ⚠ Heizung ist noch nicht berücksichtigt. …                                                          │
│                                                                                                      │
│                                        [ Übernehmen ]                                                │
└──────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

Step mock-up (E-Auto):

```
┌ Einrichtung ─ 1 Haus ✓ ─ 2 Haushalt ✓ ─ 3 Geräte ✓ ─ [4 E-Auto] ─ 5 PV ─ 6 Strom ─ 7 Vorschlag ┐
│                                                                                                  │
│  Wie viele E-Autos laden zu Hause?      ( ) keines   (•) 1   ( ) 2   ( ) 3                       │
│                                                                                                  │
│  Auto 1                                                                                          │
│  Größe            ( ) Kleinwagen  (•) Kompakt  ( ) SUV / Limousine  ( ) Transporter              │
│                   ▸ Ich kenne Akku und Verbrauch                                                 │
│  An einem Werktag fahre ich etwa        [  40 ] km                                               │
│  An einem Wochenendtag etwa             [  15 ] km                                               │
│  Werktags weg um  [ 07:00 ]   zurück um [ 17:30 ]                                                │
│  Wallbox          ( ) 3,7 kW  (•) 11 kW  ( ) 22 kW                                               │
│                                                                                                  │
│  → Das Auto braucht etwa 6,8 kWh je Werktag, rund 1.850 kWh im Jahr.                             │
│                                                                                                  │
│  [ Zurück ]                                                                   [ Weiter ]         │
└──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

After „Übernehmen“:

- The objects are written in one step; on a validation error nothing is written and the card shows the
  message.
- The page shows „Jetzt rechnen“ (starts the Explorer run for the created scenarios over the default
  period) and, after the run, links to the result and a short list „So wird das Ergebnis genauer“
  (upload consumption CSV, horizon, battery details, heating) that points into the expert forms.
- Opening the assistant again shows the stored answers. Re-applying shows per object what would change
  against the current configuration (the user may have edited the forms since) and asks per card;
  objects the assistant did not create are never touched.

## 7. What stays in the expert forms

Everything not asked above: horizon and shading, base-load distribution, consumption and PV CSVs,
battery wear and inverter details, thermal consumers (heating, pool, cooling), heating systems,
powerstations, absence switches, all bindings and the whole Daemon Control area. The setup notice in the
sidebar (`ui/setup_progress.py`) points to the assistant while no profile exists.

## 8. Architecture

| Part | Where | Content |
| --- | --- | --- |
| Answers | `setup_assistant/answers.py`, file `setup_assistant.json` in the config folder (part of the config pack) | typed answers with a format version; no model values |
| Type defaults | `share/config/setup_type_defaults.json` + schema, loader `setup_assistant/type_defaults.py` | appliances, EV classes, battery / inverter / sizing rules, each block with its source; a missing key is an error, not a fallback |
| Questions | `setup_assistant/questions.py` | step and question list as data (id, step, kind, choices, required) |
| Derivation | `setup_assistant/derive_*.py` | pure functions → `Proposal` (objects to create, each value with origin and explanation) |
| Apply | `setup_assistant/apply.py` | writes through the existing stores (`house_config`, components store, scenarios); all-or-nothing; diff against the current configuration |
| UI | `ui/pages/page_setup_assistant.py` + `ui/setup_assistant_*.py` | steps, proposal cards, navigation entry; widget state per `streamlit-ui-state.mdc` |

The derivations have no Streamlit import and are unit-tested with tables; the page gets AppTests for the
step flow, the proposal and the apply.

## 9. Phases

| Phase | Content | Done |
| --- | --- | --- |
| **P1 — Frame** | Answers store, type-defaults file and loader, question list; steps Haus, Haushalt, PV und Batterie, Strom; proposal page, apply (profile, components, reference scenario); landing page for an empty configuration, replaces the long welcome text of the online demo | an empty session reaches a runnable reference scenario through the assistant; unit tests + AppTest |
| **P2 — Appliances** | Step Geräte, derivation 5.3, type defaults with sources | consumers and schedules from ticks, class and persons; conflict with the Jahresverbrauch shown |
| **P3 — EV from distances** | Step E-Auto, derivation 5.4, wallbox component | rest SoC, hours and currents derived; impossible distance is an error |
| **P4 — First result** | „Planen“ comparison scenarios, „Jetzt rechnen“, list „So wird das Ergebnis genauer“, re-open and re-apply with diff; German user docs; dry run with a person who does not know Earnie | usable for the tests of 2027-01-14 |
| **P5 — Heating** *(after the tests)* | Heat pump / other heat source from living area, building age, persons (hot water) | |
| **P6 — Absences** *(after the tests)* | Dated absences from templates (takes in the former item **Absence templates**; needs a list of periods in the house profile first) | |
| **P7 — Path to Live** *(after the tests)* | Find the backend, read devices and meters, propose bindings, connection check; takes in the Loxone import | the epic's „Done when“ |
| **P8 — Test environment** | Greenfield start, the person builds the configuration, simulation present tariff vs. dynamic vkw tariffs, results stored as `Testkandidat-<date>-<number>`, reset to greenfield; concept first | user test from 2027-01-14 (about five persons) |

The epic's „Done when“ (a Live plan through the assistant alone) is reached with P7; P1–P4 cover the
planning-only testers.

## 10. P1 as built (2026-12-11)

**[Finding]** / **[Decided]** while building P1 (`setup_assistant/`, `ui/pages/page_setup_assistant.py`,
`ui/setup_assistant_steps.py`):

- **Steps in P1:** Haus, Haushalt, PV und Batterie, Strom, Vorschlag. „At home during the day“ moves to
  P2 (it only selects appliance start hours); „planen“ in step 5 moves to P4 with the comparison
  scenarios. Until then step 5 asks yes / no.
- **Geocoder:** Open-Meteo finds places and many postcodes (DE, CH), few Austrian postcodes and no street
  addresses. The search sends the text with the chosen country (`countryCode`); the hit sets
  coordinates, time zone and holiday region (`admin1` → region code); the coordinates stay editable.
  No answer is an error with the manual fields; no default position.
- **Grid areas:** the shipped catalog has Austrian areas only. Step Haus therefore offers „Eigenes
  Netzentgelt (Arbeitspreis)“ next to the catalog areas; apply writes the user grid area
  `user_<profile id>` like the house profile form (`house_config/own_grid_fee.py`). For DE / CH it is the
  only choice until the catalog has areas there. A region with two areas (Vorarlberg: VKW,
  Kleinwalsertal) is not preselected.
- **Answers file:** `setup_assistant.json` next to `house_profiles.json` (cloud sessions have their own),
  part of the config pack (`PACK_JSON_FILES`), so a tester keeps it through „Sichern & Übertragen“.
  It also stores `created` (ids of the objects the assistant wrote).
- **Apply rules:** all documents are built and validated first, then written; a failed write restores
  every file. The assistant replaces only its own objects (ids from `created`); an Ist-Szenario that
  already refers to other objects is an error. Re-applying with „Batterie: nein“ removes the
  assistant's battery (error if another scenario uses it). Until P4's per-object diff, re-applying
  overwrites edits made in the forms to the assistant's objects; the user docs say so.
- **Derived values (type defaults in `share/config/setup_type_defaults.json`):** tilt bands
  10 / 35 / 50°; battery 0.5 C, η 0.95, SoC 10–100 %; inverter η 0.97, AC power = max(kWp / 1.1,
  battery power), no `max_pv_input_kw` (no DC cap is modelled). Without PV the export side is a fixed
  0 ct/kWh, shown as „berechnet“. Without a bill value `annual_kwh` is the household reference
  (§ 5.2); a bill more than 40 % off the reference is noted, not changed.
- **Readiness:** the setup notice and `missing_house_config_items` no longer demand a battery (§ 2): a
  house without battery reaches the Explorer.
- **Start page:** while no house profile exists, „Einrichtung“ is the start page of a planning setup
  (also the online demo); with `live_environment` the start page stays Smarthome-Backend. The online
  demo's welcome text is shortened and points to the assistant.

### P2 as built (2026-12-11)

- Step **Geräte** after Haushalt (washing machine, dryer, dishwasher: tick, class A–G or „weiß ich nicht“
  → age band); question „tagsüber zu Hause“ (ja / teilweise / nein) in Haushalt, required once an
  appliance is ticked. Unticked or unanswered = not there; the step is optional.
- Consumers: `generic`, `earnie_role` `flex`, no bindings; `nominal_power_kw` = kWh per run / run length
  (mean power), `runs_per_week` whole runs (the store is integer, so the § 5.3 example „4.5“ became 4 / 5),
  start hour and `start_shift_h` by presence. Type defaults in `appliances` of
  `setup_type_defaults.json`. Sources checked in P2a (2026-12-11): washing machine and dishwasher from
  the EU label formulas (2019/2014, 2019/2017: class middle EEI × reference energy at 7 kg / 13 place
  settings); dryer from the class table of 2023/2534 anchored on the EU Commission's 1.0 / 2.7 kWh per
  cycle (its SEC formula was not readable); runs per week from IKW 2014 (washing, calibrated to the
  household mix) and EU stock averages (dishwasher 220, dryer 107 cycles a year). Unsourced and named
  as such: run length 2 h, age band → class, start hours, the dryer's class-B anchor.
- Conflict: Σ appliances > Jahresverbrauch × (1 − `BASELOAD_MIN_FRACTION`) is shown and blocks
  „Übernehmen“ (`Proposal.conflicts`); apply also runs `ensure_baseload_not_over_allocated`.
- Re-apply now merges: in its own profile the assistant replaces only its fields (label, place, persons,
  Jahresverbrauch, grid area) and its consumers (`created.consumer_ids`); consumers and settings added in
  the forms stay. A name clash with a form consumer is an error.

### P3 as built (2026-12-11)

- Step **E-Auto** between Geräte and PV (one car; a second one in the forms): yes / no, size class
  (small, compact, suv, van) or own usable kWh and kWh/100 km, km per workday and weekend day,
  leaves / back hour (weekday), connection (socket 2.3 kW, wallbox 3.7 / 11 / 22 kW).
- `setup_assistant/derive_ev.py` → `ev` consumer + wallbox component (`components.wallboxes`,
  `created.wallbox_id`, removed with the answer „nein“). Rest SoC on arrival = target − km ×
  consumption / capacity; weekday window back → leaves; weekend hours, target 80 %, min rest 10 %,
  car AC 3 × 16 A are type defaults. A distance beyond (target − min rest) × capacity is a
  `Proposal` conflict with the numbers, also shown on the step.
- Type defaults `ev`: size medians of the ADAC table „ADAC Tests ab 1/26“ (status 11/26; energy per
  full charge / range, so wallbox losses included; converted to battery side × 0.931), charging
  efficiency by connection from the ADAC charging-loss study (06.08.2026). Van rests on one model.
- Jahresverbrauch without a bill = household reference + EV energy per year
  (`estimate_ev_annual_kwh`); with a bill the bill contains it. The base-load conflict now sums
  appliances and EV (`baseload_conflicts`).
- Apply validates the profiles against the components about to be written (a new wallbox is not on
  disk yet) and points the EV to the wallbox id it writes.

### P4 as built (2026-12-11)

- „planen“ for PV and battery (`YES_NO_PLAN`): a planned component with its own id / label
  „… (geplant)“ (`created.pv_planned_id`, `battery_planned_id`), not in the Ist-Szenario. Size: the
  user's value, else type defaults `planning` (PV 1.5 kWp/MWh rounded up to 0.5, battery 1.0 kWh/MWh
  rounded down to 1 kWh, capped 1.5 kWh/kWp). Source: HTW Berlin (Orth et al. 2|2022) bounds, read in
  the PDF: PV ≥ 0.5 kW/MWh, battery ≤ 1.5 kWh/MWh and ≤ 1.5 kWh/kW; the factors are assumptions
  inside them. A planned PV system needs the export tariff (used in its scenario; the reference
  exports at 0 ct).
- Comparison scenarios (`setup_assistant/derive_scenarios.py`): „Mit PV …“, „Mit Batterie …“ (with the
  planned PV when both are planned) and „Mit dynamischem Tarif“ when the import tariff is not
  `spot_hourly` (own price or a fixed / monthly catalog tariff); dynamic tariff per country from
  `planning.dynamic_import_tariff_by_land`. Apply owns them through `created.scenario_ids`, maps the
  proposal's component ids to the written ones and refuses when a foreign scenario still uses a
  component it would remove.
- Re-apply diff: `apply.plan_apply` builds and checks all documents without writing;
  `setup_assistant/changes.py::preview_changes` lists per own object new / changed (field: old → new)
  / removed. The page shows it before „Übernehmen“ once something was applied. **Deviation from § 6:**
  one confirmation for all objects, no per-card choice; field names are the stored keys.
- „Jetzt rechnen“: the page sets a session request (`ui/setup_assistant_run.py`) and switches to the
  Explorer; there the cons data are generated when missing or stale and the run of the main button
  starts once with the page defaults (`ui/backtesting.py`, `ui/backtesting_run.py::_start_requested_first_result`).
  List „So wird das Ergebnis genauer“ (`MORE_PRECISE`) under the result.
- The dry run with a person who does not know Earnie was dropped on 2026-12-19; the test environment
  (P8) takes its place.

### P5 as built (2026-12-11, before the user tests at the maintainer's request)

- Step **Heizung** after E-Auto: heat source (3 heat pump types, direct electric, gas, oil, pellets,
  wood, district heat) or „nicht betrachten“; living area; building state (passive / new / existing /
  old → building class 1–4, type defaults `heating`); heating power optional.
- `setup_assistant/derive_heating.py` → heating system (`components.heating_systems`,
  `created.heating_system_id`), `thermal_annual` consumer, profile `heating_enabled` + `thermal`
  {living_area_m2, building_class}. Card estimate without weather: area × class kWh/m² + hot water
  2 kWh/person/day (Earnie's model values), electricity = heat / JAZ for electric sources; added to the
  household reference like the EV. Heating power without a value = space heat / full-load hours per
  class: 1,000 h (classes 1–2) / 1,800 h (3–4) after nPro (verbatim, citing Leitfaden
  Energienutzungsplan Bayern 2011 and Recknagel); sourced in P5a, first build used unsourced values.
- Apply: validates against the components about to be written (heating catalog too); the base-load
  check now needs the weather archive for a heating: unreachable → `ApplyError`, nothing written.
  A heating from the forms next to an assistant heating is an error; with „nicht betrachten“ the
  form heating stays and the switch is left on. No heating-area code or schema was changed.

### Changes after the first test on an installed image (2026-12-19)

- **Map** (`ui/position_map_component.py`): own tile map (`st.components.v2`, inline JS, no library)
  instead of `st.map`, which cannot return a click. Click = position, drag = move, +/−, Ctrl + wheel or
  two fingers = zoom. Width:height stays between 3:1 and 1:2 (CSS container units). Tiles from
  openstreetmap.org, loaded by the browser, attribution in the map. Without a position it shows the country.
- **PV fields**: numbered from the first one; a complete field offers the next. The first field stays flat
  in `pv_batterie`, further ones are `more_pv_fields` (a file with one field stays valid,
  `format_version` unchanged); `created` gets `more_pv_system_ids` / `more_pv_planned_ids`. All fields
  hang on the one inverter, sized by the summed kWp. Planned PV: the rule of thumb sizes a single
  field only, with several each needs its kWp.
- **Direction as an angle**: `direction: "custom"` + `azimuth_deg` (model convention, 0 = south).
- **Times as HH:MM**: `ui/form_layout.py::hour_select`, also for the EV day plans and the reference
  start in the house configurator. Full hours only: the model fields (`ready_by_hour`,
  `car_available_from_hour`, `schedule.start_hour`) are whole hours.

## 11. Open points

- **Explorer run from the assistant** („Jetzt rechnen“) and the list „So wird das Ergebnis genauer“:
  P4. After P1 the user generates the consumption data in the Szenario-Explorer as before.
- **Grid areas for DE / CH** in the catalog (Earnie-TarEd), so testers there need not type the grid fee.
