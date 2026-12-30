# Backlog — current sprint

This file holds the work of the running sprint: what changes for users and how to see that it is done. Designs, measurements and decisions on the method are kept in the internal docs under the same titles. The goals of the running increment and the themes after it are in the [roadmap](../ROADMAP.md).

Completed items → [Backlog-Erledigt.md](Backlog-Erledigt.md)

Open bugfixes → [Backlog-Bugfixes.md](Backlog-Bugfixes.md)

## Sprint 2027/1 S1 (2027-01-04 to 2027-01-17)

- [ ] **Grid catalog upkeep** `[chore]` *(2026-11-07)*: grid fees and levies for 2027. **Done when:** the levy set holds the 2027 rates and the earnie-server file matches the seed.
  - [ ] **Levy set 2027:** the electricity levy (1.5 ct/kWh), the Förderpauschale (0 for 2027) and all grid fees are final; the ordinance for the Förderbeitrag 2027 is missing.
  - [ ] **Grid fees 2027 in the catalog:** together with the levy set. Existing installs get them through the config migration, which asks before it replaces values the user changed. The step is built and tested, but not switched on; not in a release before 2027-01-01.
  - [x] **earnie-server grid file:** both levies added, equal to the seed (2026-12-26).
  - [x] **Study packs:** checked 2026-12-26.
- [ ] **MILP time limits per device** `[feat]` *(2026-12-18, maintainer)*: the time Earnie takes for a plan fits the speed of the device, and the plan is ready on time on slow devices too.
  - [x] **Done 2026-12-18 (`main`):** limits per device, shown on the page Optimierer-Dienst.
  - [ ] **Check on devices:** NAS and Raspberry Pi over a week.
- [ ] **HeatControl P6 — Building as a store** `[feat]`: inside a comfort band the user sets, Earnie may heat the house a little ahead of time when electricity is cheap. Default: off. Writes `set_temperature_room_offset`, reads `sens_temperature_room`.
  - [x] **Build** (done 2026-12-16): Szenarien-Explorer with and without a store, Live with a store, user docs.
  - [ ] **Check on the reference plant** and in the simulated house.
  - **Done when:** the Szenarien-Explorer plans the house inside its band, and the reference plant runs a week without leaving the band.
  - **Tracker:** check one week in the band on the reference plant (first full day 2026-12-27): room temperature inside the band and following the plan.

- [ ] **Epic SetupAssistant — smart assistant for the first-time setup** `[feat]` *(epic **SetupAssistant**; decided 2026-12-11, maintainer; needed for the user tests from 2027-01-14)*: the assistant leads through the first setup and asks in terms the user knows (devices on hand, efficiency class, persons in the house, distances driven). Everything it derives is shown as a proposal the user confirms; nothing is written silently.
  - **Status (2026-12-29):** P0–P5 and P8 (test environment) are done, see [Erledigt](Backlog-Erledigt.md).
  - **Decision (2026-12-30, maintainer):** not part of the user test of 2027-01-14, the time is too short; a new date is open.
  - **Tracker:** set a date for the user test of the assistant.
  - **Done when:** a test user without prior knowledge reaches a working Live plan through the assistant alone; German user docs describe the assistant.
- [ ] **Epic DatedGrid — grid prices and levies with a validity date** `[feat]` *(epic **DatedGrid**; decided 2026-12-26, maintainer; ships before 2027-07-01)*: decided grid prices are stored ahead and apply from their date. P1 is in the Earnie-TarEd backlog, P2 on the server.
  - **Status (2026-12-26):** P3 (Earnie reads versions) is done, see [Erledigt](Backlog-Erledigt.md).
  - [ ] **DatedGrid P4 — Catalog and migration:** the changes within 2027 in Kärnten, Klagenfurt (1 July) and Salzburg (1 October). **Done when:** an install with the 2027 catalog gets the versions through the wizard; user docs and release notes are updated.
    - **Status (2026-12-27):** the migration step is built and tested, but not switched on; it waits for the Förderbeitrag 2027 ordinance, like the 2027 catalog (**Grid catalog upkeep**).
- [ ] **Open-Meteo — fewer forecast requests** `[qual]` *(2026-12-21, planned for 2.9, maintainer)*: far fewer requests to the weather service at the same forecast quality.
  - **Status (2026-12-25):** P1 (one request per site) is done, see [Erledigt](Backlog-Erledigt.md).
  - [ ] **P2 — fetch by model run:** request only when a new forecast can exist; a failed request falls back to the stored forecast for at most 6 h, with a warning. Implemented 2026-12-27.
    - **Live check:** count the weather requests of a normal day on the production install (at most 35). First full day on one version: 2026-12-30.
  - [ ] **P3 — 60 min against 3 h:** compare forecast and measured yield over 2–3 weeks; may end after the 2.9 release.
  - **Done when:** at most 35 weather requests on a normal day and an unchanged PV forecast.
