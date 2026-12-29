# Backlog — current version

This file holds the open work of the version in progress: what changes for users and how to see that it is done. Designs, measurements and decisions on the method are kept in the internal docs under the same titles. What comes after this version is outlined in the [roadmap](../ROADMAP.md).

Completed items → [Backlog-Erledigt.md](Backlog-Erledigt.md)

Open bugfixes → [Backlog-Bugfixes.md](Backlog-Bugfixes.md)

## Feature Backlog

### Version 2.8.1

- **Note (2026-11-18, maintainer):** **Grid catalog upkeep** moved here from Version 2.8; 2.8 ships with the 2026 levy set.
- **Note (2026-12-10, maintainer):** the inverter form labels are done on `main` (`0ebf599a`) and picked to `release/2.8` for 2.8.1 on 2026-12-25 (`dae2f7cc`).
- **Note (2026-12-26):** the fixes of the December code review for 2.8.1 are on `release/2.8` since 2026-12-25 (PRs #130 and #131); the version there is still 2.8.0.

- [ ] **Grid catalog upkeep** `[chore]` *(2026-11-07)*: grid fees and levies for 2027. **Done when:** the levy set holds the 2027 rates and the earnie-server file matches the seed.
  - [ ] **Levy set 2027:** the electricity levy (1.5 ct/kWh), the Förderpauschale (0 for 2027) and all grid fees are final; the ordinance for the Förderbeitrag 2027 is missing.
  - [ ] **Grid fees 2027 in the catalog:** together with the levy set. Existing installs get them through the config migration, which asks before it replaces values the user changed. The step is built and tested, but not switched on; not in a release before 2027-01-01.
  - [x] **earnie-server grid file:** both levies added, equal to the seed (2026-12-26).
  - [x] **Study packs:** checked 2026-12-26.
- [ ] **SonarCloud code smells — the daemon cycle and the gate value** `[qual]`: what is left of the Sonar triage after the cleanup; smaller groups are fixed when a file is touched.
- [ ] **Grid import measurement: push lag as offset** `[qual]`: **Parked (2026-11-30, maintainer)** until users report quarter-hour peaks that do not match their operator's bill.

### Version 2.9

- [ ] **MILP time limits per device** `[feat]` *(2026-12-18, maintainer)*: the time Earnie takes for a plan fits the speed of the device, and the plan is ready on time on slow devices too.
  - [x] **Done 2026-12-18 (`main`):** limits per device, shown on the page Optimierer-Dienst.
  - [ ] **Check on devices:** NAS and Raspberry Pi over a week.
- [ ] **HeatControl — heat pump may stop inside its last slot** `[fix]` *(found 2026-11-16)*: a run ends when the store has reached its target, not at the end of the planned quarter hour; fewer and longer runs. Implemented 2026-12-11, live check on the reference plant running.
  - **Tracker:** one to two weeks after 2026-12-21 check whether a minimum run of 30 min is too long: store temperature below its maximum, no heat pump fault, about 5 starts per day or fewer, median run about 30 min.
  - **Done when:** on the reference plant the starts per day drop back to the level of 2.7 or below, the median run is longer than a quarter hour, and most planned runs reach their target.
- [ ] **HeatControl — charge above the setpoint only when it pays** `[fix]` *(2026-12-11; HeatControl P5)*: the store is heated above its setpoint only when the lower price outweighs the lower efficiency. Implemented 2026-12-26.
  - **Open:** check on the reference plant that such charges reach their target and that plans stay on time.
- [ ] **HeatControl — A/B check whether the store target pays** `[dev]` *(2026-12-11)*: compare similarly cold days with and without the store target. **Done when:** a note with the result and the decision whether the target stays on by default.
  - **Tracker:** run some similarly cold days alternately with and without the store target, then compare electricity per heating degree day and starts per day.
- [ ] **HeatControl P6 — Building as a store** `[feat]`: inside a comfort band the user sets, Earnie may heat the house a little ahead of time when electricity is cheap. Default: off. Writes `set_temperature_room_offset`, reads `sens_temperature_room`.
  - [ ] **Build** (2026-12-15): Szenarien-Explorer with and without a store, Live with a store, user docs.
  - [ ] **Check on the reference plant** and in the simulated house.
  - **Done when:** the Szenarien-Explorer plans the house inside its band, and the reference plant runs a week without leaving the band.
  - **Tracker:** check one week in the band on the reference plant (first full day 2026-12-27): room temperature inside the band and following the plan.

- [ ] **MQTT — Earnie talks to the smarthome backend over MQTT only** `[feat]` *(epic **MQTT**; planned for 2.9 on 2026-12-11, maintainer)*: a variant of Earnie that needs nothing but an MQTT broker, whatever smarthome sits on the other side: signals in, setpoints out, and Earnie's own state, plan and prices. No discovery formats or dashboards of one smarthome product. **Done when:** a plant with `ehal.backend=mqtt` runs Live against a plain Mosquitto broker only, and the user docs describe the topic contract.
  - **Note:** the contract stays Earnie's (epic **Binding**): topics carry the qualified EHAL IDs in canonical EHAL units (`docs/referenz/ehal.md` § Transport).
  - [x] **MQTT P0 — Decisions** *(2026-12-27)*: MQTT becomes a fourth `ehal.backend` in the same build; plain numbers in EHAL units, one topic per qualified EHAL ID; state, plan and prices only with this backend.
  - [x] **MQTT P1 — Southbound read** *(built 2026-12-27)*: Earnie reads every activated signal from the broker; it sends no setpoints yet, the plant is not controlled. **Done when:** a Live cycle runs with all required signals over MQTT only. Setup: `docs/einrichtung/mqtt-broker.md`.
  - [x] **MQTT P2 — Southbound write** *(built 2026-12-27)*: setpoints, enables and the heartbeat go to the broker, after the user has confirmed the fallback of the smarthome once. **Done when:** every `set_*` of the Schreibtest arrives in EHAL units. Setup: `docs/einrichtung/mqtt-broker.md`. **Live check** open: no plant runs MQTT yet.
  - [x] **MQTT P3 — Signal list and export** *(built 2026-12-28)*: EHAL-Com shows the state of every signal at the broker and exports the topic contract as a file. **Done when:** every activated signal shows a correct state and is in the export. Setup: `docs/einrichtung/mqtt-broker.md`. **Live check** open: no plant runs MQTT yet.
  - [x] **MQTT P4 — Northbound state and plan** *(built 2026-12-28)*: plan, current decisions, operating state and savings as retained topics, only when the user switches them on, with their own validity. **Done when:** with the switch on they are on the broker, valid against the documented schema and marked when they are outdated; with the switch off nothing of it is there. Setup: `docs/einrichtung/mqtt-broker.md`. **Live check** open: no plant runs MQTT yet.
  - [x] **MQTT P5 — Northbound tariff prices** *(built 2026-12-28)*: import and export price of the active tariff as retained topics in the payloads of Earnie-TarEd, only when the user switches them on, with their own validity. **Done when:** with the switch on the prices of the plan are on the broker, valid against the documented schema and marked or removed when they are outdated; with the switch off nothing of it is there. Setup: `docs/einrichtung/mqtt-broker.md`. **Live check** open: no plant runs MQTT yet.
  - [x] **MQTT P6 — Docs and lab** *(built 2026-12-28)*: the setup page leads from the broker to the controlled plant, the topic contract is complete, and one command checks Earnie against a real Mosquitto with a simulated house. The minimum charge level of the battery is now repeated for as long as Earnie controls it, so a smarthome gets it after any break. **Done when:** the pages match the code and the check is green. Guide: `docs/entwicklung/mqtt-lab-setup.md`. **Live check** open: a real smarthome product and a real plant.

- [ ] **HouseSim MQTT — simulated smarthome on an MQTT broker** `[dev]` *(epic **HouseSim MQTT**; decided 2026-12-27, maintainer: before MQTT P3 to P6)*: a simulated house plays the smarthome on a plain broker, so that the MQTT backend can be tried without a real plant.
  - [x] **HouseSim MQTT P1 — PV, battery, load, grid and lab** *(built 2026-12-28)*: measured values, setpoints, the required fallback and faults, with a container lab of its own. **Done when:** Earnie runs Live against the simulated house over Mosquitto, and a hard stop of Earnie leads to the fallback in the documented time. Guide: `docs/entwicklung/mqtt-lab-setup.md`.
  - [x] **HouseSim MQTT P2 — EV charger and heat pump** *(built 2026-12-29)*: the house also has a wallbox with a car and a heat pump with a store, and the lab check covers both. **Done when:** the setpoints and enables of both act in the simulated house.
  - [ ] **HouseSim MQTT P3 — Permanent test stack:** the lab runs all the time in containers of its own, apart from every productive Earnie. **Done when:** it has run for a week without intervention.

- [ ] **Epic SupportUpload — debug dumps uploaded instead of mailed** `[feat]` *(epic **SupportUpload**; decided 2026-11-18, maintainer; P1 shipped with 2.8.0)*: customers upload a debug dump to the earnie-server instead of mailing it, with a code from the maintainer or, once registered, without one. Registration is an advantage, never a precondition. Order P2 → P3 → P4 → P5. **Done when:** a dump sent from the UI arrives encrypted, the maintainer fetches it, and the server deletes it.
  - **Note:** the privacy statement needs a section on uploads (purpose, 7 days on the server, revocation); part of the legal review before the release.
  - [ ] **SupportUpload P2 — Upload with codes (server + contract)** `[feat]`: contract page in `docs/workflow/` and the upload page of the server. **Done:** the web page accepts a dump with a valid code. **Status (2026-12-27):** built, contract `docs/workflow/support-upload.md`; open: public key, deployment, live check.
  - [ ] **SupportUpload P3 — "An Earnie senden" in the UI** `[feat]`: upload from **Support-Paket (Debug-Dump)** with consent text and progress; the dump is encrypted before it leaves the install. Errors are shown. **Done:** a dump sent from the UI can be read by the maintainer only. **Status (2026-12-27):** built; the section stays hidden until the version carries the public key. **Live check:** send a support package with a code and compare the upload ID.
  - [ ] **SupportUpload P4 — Fetch into intake + retention check** `[dev]`: uploads are fetched and deleted when their retention ends. **Status (2026-12-27):** built (`python -m scripts.intake_retention --due`); open: live check with a real upload.
  - [ ] **SupportUpload P5 — One-click registration + upload without code** `[feat]`: Info / Über gets "Registrieren"; replaces the registration by mail. The server stores alias and public key only, no mail address. **Done:** registration without mail exchange; a revoked install is refused.

- [ ] **Epic SetupAssistant — smart assistant for the first-time setup** `[feat]` *(epic **SetupAssistant**; decided 2026-12-11, maintainer; needed for the user tests from 2027-01-14)*: the assistant leads through the first setup and asks in terms the user knows (devices on hand, efficiency class, persons in the house, distances driven). Everything it derives is shown as a proposal the user confirms; nothing is written silently.
  - [ ] **SetupAssistant P8 — Test environment for user tests** `[feat]` *(2026-12-19, maintainer)*: a test person goes through the assistant alone, and the result is kept with their consent. Built 2026-12-21, two runs in a row went through.
    - **Tracker:** user test from 2027-01-14.
  - [ ] **SetupAssistant P6 — Absences** `[feat]` *(after the user tests)*: dated absences from templates (summer holiday, Easter holiday, skiing holiday) with an editable length, in the interview and in the house profile. **Done:** periods in both places, German user docs.
  - [ ] **SetupAssistant P7 — Path to Live** `[feat]` *(after the user tests)*: find the backend, read devices and meters, propose bindings, check the connection; takes in the Loxone import.
  - **Done when:** a test user without prior knowledge reaches a working Live plan through the assistant alone; German user docs describe the assistant.
- [ ] **Epic Cockpit — everyday page for households without smarthome knowledge** `[feat]` *(epic **Cockpit**; decided 2026-12-12, maintainer; ships with 2.9, user test from 2027-01-14)*: the Monitor stays the expert view. The page **Cockpit** answers in plain words: what is Earnie doing now and why, what does it plan, what did it save, and what can I set. P1–P4, P6, P7 and P7b are done, see [Erledigt](Backlog-Erledigt.md). **Done when:** P1–P8 done and the user test has run on the Cockpit page.
  - **Decision (2026-12-21, maintainer):** one view, the Cockpit; the time axis of „Mein Tag“ is a collapsible part of the card „So plant Earnie“. 2.9 ships it even if it is not perfect yet. The user test asks how understandable each tile is and in which order the test persons would put the tiles.
  - **Note:** savings shown in the Cockpit come only from the savings ledger, never from plan values; expected values are labelled as expected. No comparison with other households, no badges.
  - **Open:** German user docs on a page of its own (`docs/ui/cockpit.md`) before the release; live check of the device names in the picture „Energie gerade“.
  - [ ] **Cockpit P5 — Prototype A „Auf einen Blick“** `[dev]`: status, energy now, savings, battery, EV with its inputs, next steps, price and sun, absence as cards, mobile first. Implemented 2026-12-12, live checks passed except the one below.
    - **Tracker:** with the car plugged in, set the smarthome's immediate minimum above its SoC and check that it charges at once up to it; after the next dev build, switch „Jetzt laden“ off and check that the car stops at once.
  - [ ] **Cockpit P5b — Nudges for the user test** `[dev]` *(after the user test of 2027-01-14)*: „Jetzt laden“ shows beforehand what it costs compared with „Earnie entscheidet“; short feedback after an input.
  - [ ] **Cockpit P8 — Local usage log** `[dev]`: usage events of the Cockpit in a local file; nothing leaves the install. **Done when:** events are logged with a fixed format; a test shows that no network call happens.
  - [ ] **Cockpit inputs in recorder, replay and debug dump** `[fix]` *(found in the review of 2026-12-12)*: a support package does not contain the Cockpit inputs, so a cycle with an active exception cannot be reproduced.
    - **Status (2026-12-27):** implemented. **Live check:** create a support package while „Jetzt laden“ or an own „Fertig um“ is active; it contains the Cockpit inputs.
  - [ ] **Cockpit input starts a run** `[feat]` *(found 2026-12-21 in the live check)*: a change in the Cockpit takes effect shortly after the last input instead of at the next quarter hour; an unreachable service is shown on the card.
    - **Status (2026-12-27):** implemented, about 10 s after the last input, also for the weekly plan. **Live check:** change two values within a few seconds, one early run follows; with the optimizer service stopped, the card says so.
- [ ] **Chart legends — rework the concept** `[feat]` *(2026-11-17; planned for 2.9 on 2026-12-11)*: the legends take too much room; one concept for all charts, on phone and desktop. **Done:** applied to the cockpit charts first, `docs/ui/charts.md` updated.
- [ ] **Scenario editor usability — activation in the Explorer** `[feat]` *(proposal 2026-11-22; planned for 2.9 on 2026-12-11)*: scenarios can be switched on and off in the Szenarien-Explorer itself; stale results are marked.
- [ ] **Epic DatedGrid — grid prices and levies with a validity date** `[feat]` *(epic **DatedGrid**; decided 2026-12-26, maintainer; ships before 2027-07-01)*: decided grid prices are stored ahead and apply from their date. P1 is in the Earnie-TarEd backlog, P2 on the server.
  - [x] **DatedGrid P3 — Earnie reads versions** *(2026-12-26)*: a scenario across a price date shows both prices in invoice and plan, a later price change marks stored results as outdated, and the house profile names the next change and prices that need a new check.
  - [ ] **DatedGrid P4 — Catalog and migration:** the changes within 2027 in Kärnten, Klagenfurt (1 July) and Salzburg (1 October). **Done when:** an install with the 2027 catalog gets the versions through the wizard; user docs and release notes are updated.
    - **Status (2026-12-27):** the migration step is built and tested, but not switched on; it waits for the Förderbeitrag 2027 ordinance, like the 2027 catalog (**Grid catalog upkeep**).
- [ ] **Open-Meteo — fewer forecast requests** `[qual]` *(2026-12-21, planned for 2.9, maintainer)*: far fewer requests to the weather service at the same forecast quality.
  - [x] **P1 — one request per site** *(2026-12-21)*
  - [ ] **P2 — fetch by model run:** request only when a new forecast can exist; a failed request falls back to the stored forecast for at most 6 h, with a warning. Implemented 2026-12-27.
    - **Live check:** count the weather requests of a normal day on the production install (at most 35).
  - [ ] **P3 — 60 min against 3 h:** compare forecast and measured yield over 2–3 weeks; may end after the 2.9 release.
  - **Done when:** at most 35 weather requests on a normal day and an unchanged PV forecast.
- [ ] **Smarthome templates — outage fail-safe for modes and complete Loxone export** `[feat]` *(2026-12-15; due 2027-01-31)*: the HA YAML package and the Loxone VI/VO templates can be imported without hand edits and bring the hub back to a defined state when Earnie is unreachable.
  - [x] **HA watchdog for modes and switches**, **Loxone export carries the push token**, **Loxone export fails loud for a required signal that is not activated**, **Docs** *(2026-12-15)*
  - [x] **Push token** *(2026-12-28)*: the format the Loxone export needs is documented; the Home Assistant package accepts tokens with special characters.
  - [x] **Live check HA** *(2026-12-28)*: in the simulated lab all modes, enables and limits reached their fail-safe state after 300 s without Earnie, and Earnie's values returned after the restart.
  - [ ] **Live check Loxone:** import the exported VI/VO templates into Loxone Config without edits (with a push token set) and check that pushes are accepted and the VIs read `status.json`.
  - [x] **Smaller points** *(2026-12-28)*: units for the inverter AC limit and the battery charge levels in the VI templates (storage target and room offset still show none); the inverter AC limit has a default value of 22 kW instead of 0; the VO command line tool uses port 8541 and writes `VO_Earnie_Status.xml`.
