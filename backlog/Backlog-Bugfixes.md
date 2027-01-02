# Open Bugs

Completed items → [Backlog-Erledigt.md](Backlog-Erledigt.md) (sections `### Bugfix …` / `### Document Review …` / regressions)

Work of the running sprint → [Sprint.md](Sprint.md)

## Classification

**Here:** Prod deviation, regression (`xfail`), known misbehavior, review with clear fix/remove outcome; plus `## Document Review Findings` (docs corrections).
**Not here:** New behavior, UX, models, research — see `Sprint.md`.
**Versioning:** completed bugfixes → **PATCH** only in `version.py` (no minor bump). Docs-only findings: no version bump unless asked.
**Document Review Findings:** After the agent corrects the docs → move straight to `Backlog-Erledigt.md` (skip Verifications Pending). See skill `doc-review-findings`.

### `## Bugfix Verifications Pending`

Fix is **implemented** (code + tests + optional PATCH in `version.py`), but **prod/live acceptance** is still pending.

- Move item from the thematic bugfix chapter here once the fix is committed — **not** directly to `Backlog-Erledigt.md`.
- Briefly note what changed (commit/version) if helpful.
- After successful verification: remove from this chapter → `Backlog-Erledigt.md` (`### Bugfix …`) with `- [x]`.
- If verification fails: return to open bugfix chapter or formulate follow-up; document PATCH if applicable, but do not archive as done.

## Bugfix Verifications Pending (Do not remove this chapter — even if empty) + Testing Todos

- [ ] **Bugfix — a pool filter counter at 0 fills the log with warnings** *(found 2027-01-02 in the log of the production install, 2.9.0-dev.24; fixed 2027-01-02, live check open)*: once no filter hours were left, every run logged the same warning many times. Logging only; the control was not affected.
  - **Live check:** with the counter at 0 for a day, `earnie.log` has no warning about the filter hours.
- [ ] **Bugfix — a run can hang when the electricity price is the same all day and a power station backs up devices** *(found and fixed 2026-12-31, live check open)*: the planning of a physical power station in standby backup did not end when many quarter hours cost the same, for example with a fixed tariff. It now usually ends within a fraction of a second, at the latest after 5 s.
  - **Live check:** with a fixed tariff and such a power station the runs no longer hang; a single calculation takes at most 5 s.
- [ ] **Bugfix — Scenario Explorer: two scenarios with the same name look the same in the detail selection** *(found 2026-12-26 in a lab test; fixed 2026-12-31, live check open)*: the monthly chart added the ID, the selection above the detail view did not. Names that occur once stay as they are.
  - **Live check:** two active scenarios with the same name: the selection and the line above the detail view show the ID behind the name.
- [ ] **Bugfix — the Cockpit explains the heat pump with grid prices although no grid power is used** *(found and fixed 2026-12-30, live check open)*: the sentence at the top compared the price now with a later one while sun and battery covered everything; the same for a charging car. It now names where the power comes from. A later price is given as a reason only if it clearly differs. Display only, the control was not affected.
  - **Live check:** the heat pump runs on sun and battery without grid import: the sentence names them and no price.
- [ ] **Bugfix — a run from a support package cannot be replayed** *(found 2026-12-28 with a package from the production install, 2.9.0-dev.18; fixed 2026-12-28, live check open)*: the replay stopped because the recorded outdoor forecast was one or two hours too short. Seen with a pool heated by its thermal model. Temperatures a smart home sends to Earnie for the heat plan could be missing as well. Control and plan are not affected, only the analysis of support packages. Packages recorded before the fix stay too short.
  - **Live check:** a run of a support package recorded with the new version replays without changes to the package.

- [ ] **Bugfix — the plan expects too much heat from the solar collector in winter** *(found 2026-12-29 on the reference plant, compared with its solar heat meter; fixed 2026-12-29, live check open)*: on dull days the plan counted on collector heat that does not arrive, on sunny days it expected it over too many hours. The store then cooled faster than planned. Affects houses with a solar collector. The annual calculation of the scenario explorer is unchanged.
  - **Live check:** on a dull winter day the plan shows no noticeable collector heat; on a sunny day the planned heat roughly matches the solar heat meter.
- [ ] **Bugfix — a filled powerstation switches its charger on and off near 100 %** *(found 2026-12-28 in a code review; fixed 2026-12-28, live check open)*: it happened when the appliance reserve needs almost the whole usable capacity.
  - **Live check:** once full, the charger stays off until about 3 % are missing.
- [ ] **Bugfix — the smarthome switch „Sofort laden“ had no effect on the plan for a car from the house profile** *(found and fixed 2026-12-29, live check open)*: the plan treated the car as if the switch were off and Earnie kept sending its own charging current. Now the plan takes over the charging power as fixed, and until the charge limit is reached Earnie leaves the wallbox to Loxone, or sends the highest current with Home Assistant, MQTT and OpenEMS (before, an old 0 A could have kept the car from charging). Without a readable state of charge, the planned rest shrinks with the measured energy. The two fixes to immediate charging of 2026-12-28 had no effect for these cars before. „Jetzt laden“ in the Cockpit was not affected.
  - **Live check:** switch on „Sofort laden“ with a car plugged in, also after a phase in which Earnie sent 0 A: the wallbox charges, and the plan shows the car until about the time it is full.
- [ ] **Bugfix — immediate charging is planned for only a quarter of its time** *(found 2026-12-28 while building MQTT P4; fixed 2026-12-28, live check open)*: with 2 hours left the plan expected the car for 30 minutes, so battery and other devices were planned with too little consumption. The charging itself was not affected. Backtesting no longer takes over a car that charges immediately right now.
  - **Live check:** switch on „Sofort laden“ with a car that needs more than an hour: the plan shows the car until about the time it is really full, with the power it draws now.
- [ ] **Bugfix — while a car charges immediately, the running quarter hour of the plan shows too little consumption** *(found 2026-12-28 in the review of MQTT P4; fixed 2026-12-28, live check open)*: house load and grid import of the current slot were too low by the charging power in the charts and the Cockpit. Display only; the control and the savings were not affected.
  - **Live check:** switch on „Sofort laden“ with a car plugged in: after the next cycle the running quarter hour in Chart 1 shows the normal house load, and grid import includes the car.
- [ ] **Bugfix — on Home Assistant a switched-off ready-by time still counts** *(found 2026-12-28 in a code review; fixed 2026-12-28, live check open)*: plan and Cockpit kept the old alarm until it was over. They now use the time of the house profile.
  - **Live check:** switch the alarm off so that its entity has no value: after 5 minutes at the latest, the next cycle plans with the house profile's time and the Cockpit shows it.
- [ ] **Bugfix — a powerstation without a state of charge counts as charged although nothing was sent** *(found 2026-12-28 in a code review; fixed 2026-12-28, live check open)*: in Silent mode or after a failed write.
  - **Live check:** in Silent mode the reserve of such a powerstation stays empty; after switching to live it is charged.
- [ ] **Bugfix — the AC limit of an inverter was never sent on Loxone, Home Assistant and MQTT** *(found 2026-12-28 while building the MQTT signal list; fixed 2026-12-28, live check open)*: the signal was activated, but only OpenEMS got it. Plants with the signal activated and the inverter set to „Earnie sendet ein AC-Limit“ now receive it: the rated power normally, less when the plan curtails PV. The smarthome has to pass it on to the inverter; where it cannot, set the inverter to „Kein AC-Limit senden“. While the inverter stays below the limit, the plan normally uses the measured PV.
  - **Live check:** with the signal activated, EHAL-Com shows it as sent. At a negative feed-in price with sun the limit falls and the inverter follows; afterwards it returns to the rated power.
- [ ] **Bugfix — without a maximum AC power Earnie limits a hybrid inverter to its PV size** *(found 2026-12-28 while fixing the AC limit; fixed 2026-12-28, live check open)*: it applied when the inverter had no `max_ac_power_kw` and its battery was not „Voll steuerbar“; the battery could then not discharge above the PV size.
  - **Live check:** hybrid inverter without `max_ac_power_kw`: while the plan curtails nothing, EHAL-Com shows a limit of at least PV size plus battery discharge power.
- [ ] **Bugfix — the inverter setting „Steuerbarkeit“ reads as if Earnie did not control the inverter at all** *(found by the maintainer 2026-12-28; fixed 2026-12-28, live check open)*: it only decides whether Earnie sends the AC limit; battery and feed-in limit are controlled either way. It is now called „AC-Limit durch Earnie“. Stored values do not change.
  - **Live check:** Hauskonfigurator → Wechselrichter shows „AC-Limit durch Earnie“ with the choice stored before.
- [ ] **Bugfix — a lowered AC limit stays when the inverter is no longer controlled** *(found 2026-12-28 while fixing the AC limit; fixed 2026-12-28, live check open)*: set to „Kein AC-Limit senden“ or deactivated during a curtailment, the inverter kept the low limit (Loxone, Home Assistant), also in Silent mode.
  - **Live check:** switch the inverter to „Kein AC-Limit senden“ during a curtailment: with the next cycle the limit returns to the rated power once and is then no longer sent.
- [ ] **Bugfix — an outage of the smart home counts as measured 0 kW** *(found by the maintainer 2026-12-28 on the production install; fixed 2026-12-28, live check open)*: when house, PV, grid and battery all read 0, „Analyse Verbrauch & Kosten“ showed these quarter hours as measured and the hourly consumption data got hours with 0 kW. They now count as missing, and the page names them.
  - **Live check:** after the next outage of the smart home, the page reports the affected quarter hours as missing and the consumption data has no hour with 0 kW.
- [ ] **Bugfix — EHAL-Com shows no written values with OpenEMS** *(found 2026-12-26 in a lab test; fixed 2026-12-26, live check open)*: the page failed to load its tables and showed live values only, with or without written setpoints.
  - **Live check:** with OpenEMS and at least one written setpoint, open EHAL-Com: the table of written values appears.
- [ ] **Bugfix — the heat pump starts on its own because the plan expects the store to cool too slowly** *(found by the maintainer 2026-12-26 on the production install, 2.9.0-dev.14; fixed 2026-12-26, live check open)*: the control started the heat pump although Earnie had not planned a run. Earnie now expects a realistic cooling at the lowest sensor (new field, default as before) and recharges before the control does.
  - **Live check:** set „Wärmespeicher Anteil am untersten Fühler“ on the install (reference plant: 0.4), comfort band off. Over three days: planned and measured temperature of the lowest sensor differ by less than 2 K two hours ahead, and fewer than a third of the starts are the controller's own.
  - **Note (2026-12-31):** checked over four days, not passed yet. The store now cools about as fast as planned, and starts because it cooled down are rare. Most of the controller's own starts now have other reasons: hot water and times at which the controller raises its setpoint.
- [ ] **Bugfix — Chart 1 marks the reserve floor on almost the whole SoC line** *(found by the maintainer 2026-12-28 in the plan for 2026-12-29; fixed 2026-12-28, live check open)*: the yellow band also covered normal self-consumption far above the floor. It now appears only where the planned SoC is at the floor. Display only.
  - **Live check:** in the plan of Chart 1 the band lies only where the SoC line runs flat at the raised floor; the discharge down to it has no band except in its last quarter hour.
- [ ] **Bugfix — Chart 1 showed the planned SoC far below the reserve floor it marks** *(found by the maintainer 2026-12-26 on the production install, 2.9.0-dev.13; fixed 2026-12-26, live check open)*: the plan held the battery at the reserve, but the SoC line fell below it and was then force-charged. Display and expected costs of the plan only; the control was not affected.
  - **Live check:** with a virtual reserve in standby the SoC line of the next night stays at or above the floor where the band is drawn, and no band lies on a forced charge.
  - **Note (2026-12-26, production install):** no band on a forced charge; in five hold slots of the next evening the line still stood just below the marked floor (19.0 % against 19.2 to 19.7 %). Cause open.
- [ ] **Bugfix — Cockpit picture shows a held battery as discharging** *(found 2026-12-26 in the Cockpit; fixed 2026-12-26, live check open)*: the status said „Earnie hält die Batterie für später voll“, the battery tile showed a small discharge.
  - **Live check:** Cockpit during a discharge block: status „hält die Batterie …“ and tile „wartet“.
  - **Note (2026-12-26, production install):** passed at 0.0 kW; a small battery power up to 0.1 kW was not covered.
- [ ] **Bugfix — the invoice check ignores time windows of the grid fee**: in areas with the reduced summer midday rate a correct invoice from April to September showed a deviation. Fixed with Earnie-TarEd `v0.1.21`.
  - **Live check:** a real summer invoice from an area with the midday rate shows no deviation.
- [ ] **Bugfix — a quarter-hourly tariff kept hourly prices for a day, without a notice** *(found 2026-12-26 on the reference plant; fixed 2026-12-26, live check open)*: after an outage of the price sources hourly prices stayed until noon of the next day. They are now asked again, and the cockpit warns about hourly or missing prices.
  - **Live check:** at the next source outage the cockpit shows the warning; it disappears once quarter-hour prices are there, on the same day.
  - **Note (2026-12-26, lab, real source outage):** the plan ran on hourly prices and the live monitor showed the warning. Open: that it disappears on the same day.
- [ ] **Bugfix — the page "Cockpit" did not show the warning about exchange prices** *(found 2026-12-26 in a lab test; fixed 2026-12-26, live check open)*: only the live monitor showed it; now both pages do.
  - **Live check:** at the next source outage the Cockpit page shows the warning; it disappears without a click once the prices are back.
- [ ] **Bugfix — add-on options: a power cut can leave a truncated `config.json`** *(found 2026-12-25 in the code review, from reading; small time window; fixed 2026-12-26, live check open)*: the file is now replaced as a whole.
  - **Live check:** in the add-on, change `streamlit_port` in the options and restart: Earnie starts with the new port.
  - **Note (2026-12-26, lab):** passed with test files; the restart in a real add-on is open.
- [ ] **Bugfix — LoxBerry never removes old Earnie images** *(found 2026-12-25 in the code review, from reading; fixed 2026-12-26, live check open)*: after a successful update the replaced Earnie image is removed, never another image. Needs a new plugin version.
  - **Live check:** needs a new plugin version (`plugin.cfg`, `release.cfg`, not bumped yet). On a LoxBerry: after an image update `docker image ls` shows one Earnie image and the images of other plugins are still there; a plugin upgrade starts Earnie.
- [ ] **Bugfix — "Trigger zurücksetzen" does nothing to a full or charging reserve** *(found 2026-12-25 in the code review, from reading; fixed 2026-12-26, live check open)*: the button is now disabled unless the reserve is released, and its help says why.
  - **Live check:** a full reserve on "Manuelle Geräte" shows the button greyed out; after "Gerät läuft jetzt" it is active.
  - **Note (2026-12-26, production install):** greyed out for all four appliances; the active state after "Gerät läuft jetzt" is open.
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

## New Bugs (Do not remove this chapter — even if empty)

- [ ] **Bugfix — OpenEMS with a hybrid inverter: battery setpoints ignore the PV power** *(found 2026-12-31 by reading the code, open)*: Earnie sends the wanted battery power, but for a hybrid inverter OpenEMS takes the value as the power of the whole inverter including PV. With PV production the battery then charges more than planned, possibly from the grid, and a discharge lock keeps the PV away from the house. Loxone, Home Assistant and MQTT are not affected.
  - **Done:** with PV production the battery of a simulated hybrid inverter follows the planned power for charging, discharging and the discharge lock.
- [ ] **Bug — with the comfort band active the plan still expects the heat store to cool too slowly** *(found 2026-12-26 on the production install, first day with the comfort band)*: the heat pump can still start on its own then. Until this is fixed, switch the comfort band off if that happens.
  - **Acceptance:** with the comfort band active, over three days, the planned and measured temperature of the lowest sensor differ by less than 2 K two hours ahead.
- [ ] **Bug — a house heated well above its target is still planned with its full heat demand** *(found 2026-12-26 in the code review, from reading; size not measured)*: Live with a heat store. After a sunny day the store can be recharged earlier than needed.

- **Note (2026-11-30) — bug groups G1–G8 done** (one session per group, each in its own worktree and branch, merged into `main` 2026-11-30; see `Backlog-Erledigt.md`). The four open maintainer decisions were made on 2026-12-23 (see Verifications Pending).

- **Note (2026-12-26) — December code review:** all twelve small findings are fixed, see Verifications Pending.

## Minor changes (no bugs but still not worth to put it in backlog.md - do not remove this chapter - even if empty)

- [ ] **Follow-up — repair the base load of hours recorded on Home Assistant before the double-count fix**: hours recorded before the fix (2026-12-25) keep the controlled consumer in the base load; repair them once before they are a year old. The fix itself is archived.

## Document Review Findings (Do not remove this chapter — even if empty)
