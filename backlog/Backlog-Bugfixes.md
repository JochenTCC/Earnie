# Open Bugs

Completed items → [Backlog-Erledigt.md](Backlog-Erledigt.md) (sections `### Bugfix …` / `### Document Review …` / regressions)

Feature roadmap → [Backlog.md](Backlog.md)

## Classification

**Here:** Prod deviation, regression (`xfail`), known misbehavior, review with clear fix/remove outcome; plus `## Document Review Findings` (docs corrections).
**Not here:** New behavior, UX, models, research — see feature backlog in `Backlog.md`.
**Versioning:** completed bugfixes → **PATCH** only in `version.py` (no minor bump). Docs-only findings: no version bump unless asked.
**Document Review Findings:** After the agent corrects the docs → move straight to `Backlog-Erledigt.md` (skip Verifications Pending). See skill `doc-review-findings`.

### `## Bugfix Verifications Pending`

Fix is **implemented** (code + tests + optional PATCH in `version.py`), but **prod/live acceptance** is still pending.

- Move item from the thematic bugfix chapter here once the fix is committed — **not** directly to `Backlog-Erledigt.md`.
- Briefly note what changed (commit/version) if helpful.
- After successful verification: remove from this chapter → `Backlog-Erledigt.md` (`### Bugfix …`) with `- [x]`.
- If verification fails: return to open bugfix chapter or formulate follow-up; document PATCH if applicable, but do not archive as done.

## Bugfix Verifications Pending (Do not remove this chapter — even if empty) + Testing Todos

- [ ] **Bugfix — Chart 1 showed the planned SoC far below the reserve floor it marks** *(found by the maintainer 2026-12-26 on the production install, 2.9.0-dev.13; fixed 2026-12-26, live check open)*: the plan held the battery at the reserve, but the SoC line fell below it and was then force-charged. Display and expected costs of the plan only; the control was not affected.
  - **Live check:** with a virtual reserve in standby the SoC line of the next night stays at or above the floor where the band is drawn, and no band lies on a forced charge.
- [ ] **Bugfix — Cockpit picture shows a held battery as discharging** *(found 2026-12-26 in the Cockpit; fixed 2026-12-26, live check open)*: the status said „Earnie hält die Batterie für später voll“, the battery tile showed a small discharge.
  - **Live check:** Cockpit during a discharge block: status „hält die Batterie …“ and tile „wartet“.
- [ ] **Bugfix — the tariff page saves a monthly feed-in rate that Earnie rejects** *(found 2026-12-25 in the code review, reproduced; fixed 2026-12-26, waits for the Earnie-TarEd release, live check open)*: a monthly table with 0.0 or a negative rate was saved, and then Szenarienkonfigurator and Scenario Explorer did not load until it was corrected. The page now refuses it. Takes effect with the next Earnie-TarEd release.
  - **Live check:** after the pin raise, create a monthly feed-in tariff and leave 0.0: no save button, the message names the month.
- [ ] **Bugfix — the invoice check ignores time windows of the grid fee**: in areas with the reduced summer midday rate a correct invoice from April to September showed a deviation. Takes effect with the next Earnie-TarEd release.
  - **Live check:** after the pin raise, a real summer invoice from an area with the midday rate shows no deviation.
- [ ] **Bugfix — a quarter-hourly tariff kept hourly prices for a day, without a notice** *(found 2026-12-26 on the reference plant; fixed 2026-12-26, live check open)*: after an outage of the price sources hourly prices stayed until noon of the next day. They are now asked again, and the cockpit warns about hourly or missing prices.
  - **Live check:** at the next source outage the cockpit shows the warning; it disappears once quarter-hour prices are there, on the same day.
- [ ] **Bugfix — add-on options: a power cut can leave a truncated `config.json`** *(found 2026-12-25 in the code review, from reading; small time window; fixed 2026-12-26, live check open)*: the file is now replaced as a whole.
  - **Live check:** in the add-on, change `streamlit_port` in the options and restart: Earnie starts with the new port.
- [ ] **Bugfix — invoices of the Scenario Explorer overwrite each other or stay from old runs** *(found 2026-12-25 in the code review; name collision reproduced, missing cleanup from reading; fixed 2026-12-26, live check open)*: two scenarios with similar names shared one invoice file and one bar in the monthly chart; invoices of deleted scenarios stayed.
  - **Live check:** run the Scenario Explorer with two scenarios of the same name: two invoices, two bars per month, no invoice of a deleted scenario.
- [ ] **Bugfix — LoxBerry never removes old Earnie images** *(found 2026-12-25 in the code review, from reading; fixed 2026-12-26, live check open)*: after a successful update the replaced Earnie image is removed, never another image. Needs a new plugin version.
  - **Live check:** needs a new plugin version (`plugin.cfg`, `release.cfg`, not bumped yet). On a LoxBerry: after an image update `docker image ls` shows one Earnie image and the images of other plugins are still there; a plugin upgrade starts Earnie.
- [ ] **Bugfix — a window computed on demand is not the window the run booked** *(found 2026-12-25 in the code review, from reading, size not measured; display only; fixed 2026-12-26, live check open)*: such a chart can differ from the booked costs; it now carries the note „Nachrechnung“.
  - **Live check:** Scenario Explorer, deviation list: a day without a stored plan shows the note, a stored one does not.
- [ ] **Bugfix — battery efficiency and standby recommendation use the first battery only** *(found 2026-12-25 in the code review; calculation reproduced; fixed 2026-12-26, live check open)*: with several house batteries the recommendation was wrong. It is now left out there, with a note; unchanged with one battery.
  - **Live check:** an install with two house batteries shows the note.
- [ ] **Bugfix — past energy of an appliance depends on today's start plans** *(found 2026-12-25 in the code review, from reading; fixed 2026-12-26, live check open)*: for appliances without own metering past hours changed when a start plan expired. They now stay in the base load.
  - **Live check:** plan a start for an appliance without a meter: the past hours of the page do not change.
- [ ] **Bugfix — "Trigger zurücksetzen" does nothing to a full or charging reserve** *(found 2026-12-25 in the code review, from reading; fixed 2026-12-26, live check open)*: the button is now disabled unless the reserve is released, and its help says why.
  - **Live check:** a full reserve on "Manuelle Geräte" shows the button greyed out; after "Gerät läuft jetzt" it is active.
- [ ] **Bugfix — air conditioning and an unplanned heat pump counted twice in the base load** *(found in the review of 2026-12-25; fixed 2026-12-26, live check open)*: the planned base load was too high in houses with cooling, and with a heat pump that Earnie does not plan.
  - **Live check:** an install with cooling on: the planned base load on a hot day matches the measured load without the controlled devices.
- [ ] **Bugfix — Home Assistant package: a forced charge ended after 20 minutes, and a dropout counted as "off"**: the inverter ended a constant forced charge after its set duration, and a short dropout of a signal counted as „off“. **Needs a new import of the package.**
  - **Live check:** Huawei with a constant forced charge over more than one duration: the inverter stays in forced mode.
- [ ] **Bugfix — the plan used the PV forecast for the current quarter hour, the control the measurement** *(found and fixed 2026-12-25 in the code review, live check open; same code in 2.8.0)*: battery decisions of the current quarter hour could differ from the real sun, mostly a needless discharge lock at dusk.
  - **Live check:** at dusk with a charged battery the mode stays Automatik; at a negative feed-in price the AC limit stays constant over several cycles.
- [ ] **Bugfix — „Jetzt laden“ and the immediate minimum charge do nothing for a car from the house profile** *(found 2026-12-21 in the live check with the car plugged in, 2.9.0-dev.6; fixed 2026-12-21, live check open)*: the Cockpit showed „Jetzt laden“ as on, but the car did not charge.
  - **Open:** a smarthome minimum above the SoC charges at once up to it. „Jetzt laden“ itself passed (2026-12-26).

- [ ] **Bugfix — the scenario explorer refused to run around the end of a month** *(found and fixed 2026-12-25)*
  - **Acceptance:** without explicit months, the explorer runs on the last day of a month and on the 1st.
- [ ] **Bugfix — a Cockpit exception ends at the old ready-by time** *(found 2026-12-21 in the live check, 2.9.0-dev.5; fixed 2026-12-21, live check open)*: charge limit and „Jetzt laden“ kept their old end when „Fertig um“ was changed afterwards. They now follow the ready-by time in force.
  - **Live check:** a charge limit set with a Cockpit time earlier than the smarthome's ends at the Cockpit time the next morning.

- [ ] **Bugfix — LoxBerry restarted Earnie every night** *(found and fixed 2026-12-25)*: the nightly image check restarted the container also without a new image. Now only a changed image replaces it.
  - **Acceptance:** on a LoxBerry, `docker ps` shows an uptime of more than a day without a new image.

- [ ] **Bugfix — AC limit of a hybrid inverter ignored the planned battery charge** *(found and fixed 2026-12-25)*: while the battery charged, the feed-in could exceed the export cap.
  - **Acceptance:** hybrid inverter with export cap at noon: the feed-in stays at the cap while the battery charges.
- [ ] **Bugfix — the whole optimization history was kept in memory** *(found 2026-12-18 in the RAM study for the Earnie box; fixed 2026-12-18, live check open)*: memory grew with every month of history; a device with 2 GB would have run out of it after some months.
  - **Live check:** on an install with several months of history, the memory of the daemon no longer grows from month to month, and "Analyse Verbrauch & Kosten" opens with the same values as before.

- [ ] **Bugfix — Live heating plan forgot the state of the house** *(found and fixed 2026-12-25)*: a house without a store could cool down when heating was put off to a cheaper evening.
  - **Acceptance:** house without a store on a cold day: the heat pump's daily energy is close to a normal day, also when prices fall towards the evening.
- [ ] **Bugfix — heat pump with a store dropped out of the plan in the evening** *(found and fixed 2026-12-25)*: after a warm-up during the day the plan ended the heating too early. The same held for a heating rod.
  - **Acceptance:** cold day before a mild one: the store stays in its band until midnight.
- [ ] **Bugfix — OpenEMS setpoints held only for the first minute of a cycle** *(found 2026-12-18 with OpenEMS 2026.12.0 and the device simulator; fixed 2026-12-18, live check open)*: for the rest of the quarter hour OpenEMS balanced self-consumption instead of following the plan.
  - **Live check:** the daemon with a live scenario on an OpenEMS install: battery power follows the plan for the whole quarter hour, and OpenEMS takes over about 60 s after the daemon stops.

- [ ] **Bugfix — OpenEMS with a hybrid inverter: wrong battery power, no Live power** *(found 2026-12-18 with OpenEMS 2026.12.0 and the simulated GEN24; fixed 2026-12-18)*: battery power and house load were wrong, or no live power was shown at all.
  - **Live check:** Live values on a real hybrid inverter with OpenEMS match its own display.

- [ ] **Bugfix — SD card: far too many small writes** *(found and fixed 2026-12-25)*: far fewer writes to the runtime folder; a power cut loses up to 5 minutes of samples.
  - **Acceptance:** 24 h on a Raspberry Pi with 1 GB RAM: written MB per day at most half of before, no out-of-memory stop, Cockpit and EHAL-Com show fresh values.

- [ ] **Bugfix — Docker: Earnie stayed down after a clean reboot or a Docker update** *(found, decided and fixed 2026-12-25)*: existing installs need the new `restart` line of the compose file.
  - **Acceptance:** reboot the host; Earnie starts by itself.
- [ ] **Bugfix — absent mode books the skipped consumers as base load** *(found 2026-12-11 from large unnamed „Grundlast“ bars in Chart 1 of the Monitor; fixed 2026-12-11, live check open)*: while absent mode was active, the skipped consumers were measured as base load, and later plans expected too much of it.
  - **Live check:** after the next absent period the base load of those days stays near the usual level.

- [ ] **Bugfix — weather reference year changed on 1 January** *(found and fixed 2026-12-25)*: the heat model used provisional weather values for the whole year. The reference year now changes on 8 January.
  - **Acceptance:** 1 to 7 January: the log names the same reference year as in December.

- [ ] **PV forecast comparison run** `[dev]`: compare the PV forecast sources with the measured yield over autumn and winter, repeat in March–May 2027, then decide the default source.

- [ ] **Bugfix — "Geräte" offered start times in the past when the plan was old** *(found 2026-12-25 in the code review; fixed 2026-12-26, live check open)*: after an outage of the optimizer the page recommended starts that were already over.
  - **Live check:** stop the daemon for more than an hour and open „Manuelle Geräte“: the first start is the current quarter hour.
- [ ] **Bugfix — old climate files were never deleted** *(found 2026-12-25 in the code review; fixed 2026-12-26, live check open)*: the cache of the weather archive grew every day.
  - **Live check:** the cache folder holds one file of the current year per site.
- [ ] **Bugfix — UI and daemon wrote the reserve file without a common lock** *(found 2026-12-25 in the code review; fixed 2026-12-26, live check open)*: „Gerät läuft jetzt“ could be lost when it was pressed at the wrong moment.
  - **Acceptance:** the log shows neither „Sperre … nicht innerhalb“ nor „Dateisperre nicht möglich“.

## New Bugs (Do not remove this chapter — even if empty)

- **Note (2026-11-30) — bug groups G1–G8 done** (one session per group, each in its own worktree and branch, merged into `main` 2026-11-30; see `Backlog-Erledigt.md`). The four open maintainer decisions were made on 2026-12-23 (see Verifications Pending).

- **Note (2026-12-26) — December code review:** all twelve small findings are fixed, see Verifications Pending; two of them wait for the next Earnie-TarEd release.

- [ ] **Bugfix — regenerated baseline has almost no base load** *(found 2026-11-22 after regenerating the baseline on the production install, 2.8.0-dev.34; code part fixed 2026-11-22, config step open)*: when the consumers of the house profile take nearly the whole annual consumption, the plan expects too little base load. Fixed: measured hours have priority, known consumers are no longer counted twice, and a warning names a fitting annual consumption.
  - **Open:** adjust the live house profile of the production install, then regenerate.

## Minor changes (no bugs but still not worth to put it in backlog.md - do not remove this chapter - even if empty)

- [ ] **Follow-up — repair the base load of hours recorded on Home Assistant before the double-count fix**: hours recorded before the fix (2026-12-25) keep the controlled consumer in the base load; repair them once before they are a year old. The fix itself is archived.

## Document Review Findings (Do not remove this chapter — even if empty)

Suspected wrong statements, found 2026-12-26 while the user docs were sorted; check each against the behaviour before changing it.

- [ ] **Battery page:** "Kein Nachladen dafür" (self-discharge) against the recharging inside the tolerance band of a virtual reserve.
- [ ] **Charts page, "Ist-Werte im grauen Bereich":** names Forecast.Solar, but the PV source can be chosen.
- [ ] **Prices page:** a missing `land` is described as "AT applies" and as "the fetch stops with an error"; the OeMAG formula names another field than the table. In `docs/referenz/tarife-quellen.md` section 2 the formula leaves out grid charges.
- [ ] **Operating modes page:** "nur Szenarien und Monate" is outdated; "Referenz ohne Speicher" and "bis auf den Standby" are imprecise.
- [ ] **Flexible consumers page:** the room temperature is "nur aufgezeichnet" in one place and the start value of the plan in another; its plausible range is 5–40 °C and 5–35 °C.
- [ ] **Loxone recipe for the battery:** the sign of the battery power (`+` = charge) contradicts `docs/referenz/ehal.md` (`+` = discharge).
- [ ] **Page name:** "Szenario-Explorer", "Szenarien-Explorer" and "Scenario Explorer" are mixed.
