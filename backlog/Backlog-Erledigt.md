# Completed Items

Completed work since version 2.8.0, newest on top. Earlier versions: [release notes](../.github/release-notes/). Open work → [Sprint.md](Sprint.md) · Bugfixes → [Backlog-Bugfixes.md](Backlog-Bugfixes.md).

### Bugfix — a run from a support package cannot be replayed (2027-01-02)

- [x] **Bugfix — a run from a support package cannot be replayed** *(found 2026-12-28 with a package from the production install, 2.9.0-dev.18; fixed 2026-12-28, checked live 2027-01-02)*: the replay stopped because the recorded outdoor forecast was one or two hours too short. Seen with a pool heated by its thermal model. Temperatures a smart home sends to Earnie for the heat plan could be missing as well. Control and plan are not affected, only the analysis of support packages. Packages recorded before the fix stay too short.

### Cockpit inputs in recorder, replay and debug dump (2027-01-02)

- [x] **Cockpit inputs in recorder, replay and debug dump** `[fix]` *(2027-01-02)*: a support package now contains the values set in the Cockpit, so support can reproduce a plan made with them. Checked on a real installation.

### Document Review — findings of the user docs review (2026-12-31)

- [x] **Battery page** `[dev]`: says when Earnie recharges because of self-discharge: only below the tolerance band of a virtual reserve.
- [x] **Charts page** `[dev]`: the yellow line is the forecast of the source in use, not always Forecast.Solar.
- [x] **Prices page** `[dev]`: a missing `land` counts as `AT`, an unknown one is rejected on loading; the OeMAG formula uses the real field names; the formula in `docs/referenz/tarife-quellen.md` section 2 contains the grid charges.
- [x] **Operating modes page** `[dev]`: names the choices on the page; the reference without storage keeps the standby of the battery; annual consumption against total consumption.
- [x] **Flexible consumers page** `[dev]`: the room temperature alone is the start value of the house temperature; both plausible ranges are named with their use.
- [x] **Loxone recipe for the battery** `[dev]`: the note now says `+` = discharge, as in `docs/referenz/ehal.md`.
- [x] **Page name** `[dev]`: "Szenario-Explorer" in all German docs and UI texts; English docs keep "Scenario Explorer".
- [x] **Hint on consumption more than 5 % off** `[dev]`: names support@earnie-hems.com as the address for the config ZIP, like the handbook.

### SupportUpload P2 to P5 — support packages uploaded instead of mailed (2026-12-30)

- [x] **SupportUpload P2 — Upload with codes (server + contract)** `[feat]` *(2026-12-30)*: a support package can be uploaded with a code from support, also on a web page. Contract: `docs/workflow/support-upload.md`. The web page has not been checked with the real server yet.
- [x] **SupportUpload P3 — "An Earnie senden" in the UI** `[feat]` *(2026-12-30)*: **Support-Paket (Debug-Dump)** sends the package directly, encrypted before it leaves the install; only support can read it.
- [x] **SupportUpload P4 — Fetch into intake + retention check** `[dev]` *(2026-12-30)*: uploads are deleted on the server once fetched, at the latest after 7 days.
- [x] **SupportUpload P5 — One-click registration + upload without code** `[feat]` *(2026-12-30)*: an installation is registered with one click in Info / Über instead of by mail and then uploads without a code. Registry files issued before are invalid.

### Tests: heating test on a busy machine (2026-12-29)

- [x] **One heating test failed on a busy machine** *(seen 2026-12-26, fixed 2026-12-29)*: it stopped at a time limit although nothing was wrong. It now takes under a second and still finds the same errors. The product was not affected.

### Version 2.8.1 — official release (2026-12-29)

- Official release from `release/2.8` (tag `v2.8.1`) for Docker, LoxBerry and Home Assistant. [Release notes](https://github.com/JochenTCC/Earnie/releases/tag/v2.8.1). Levies and grid fees stay at the 2026 values; the 2027 values follow in a later version.

### Setup assistant: annual consumption and times (2026-12-29)

- [x] **Setup assistant says what counts as annual consumption and that times are full hours** `[fix]` *(found and fixed 2026-12-29, walkthrough for the user test)*: the reference value left out heat pump and EV, so a matching entry could block „Übernehmen“; a typed „07:30“ disappeared without a reason. Both fields now explain it.

### Bugfix — MQTT prices after a stop with a stalled broker (2026-12-29)

- [x] **Bugfix — after a stop while the MQTT broker is stalled, one price can stay marked as valid** *(found and fixed 2026-12-29, checked with a real Mosquitto)*: only with „Preise veröffentlichen“ switched on, after an earlier disturbance of the connection. The feed-in price could stay `online` although the import price was already `offline`. Now both go `offline`. If the broker is stalled for longer than about 45 seconds, it drops the last messages of Earnie; then `earnie/status` alone is `offline`, and a price is valid only while both are `online`.

### Solar thermal signals (2026-12-29)

- [x] **Solar heat meter and collector temperature as optional signals** `[feat]` *(2026-12-29, maintainer)*: the smarthome can report total energy and present power of the solar heat meter and the collector temperature. Earnie records them; they have no effect on the plan yet.

### Cockpit input starts a run (2026-12-29)

- [x] **Cockpit input starts a run** `[feat]` *(found 2026-12-21 in the live check; built 2026-12-27)*: a change in the Cockpit takes effect about 10 s after the last input instead of at the next quarter hour, also for the weekly plan; when the optimizer service is stopped, the card says so.

### HouseSim MQTT P1 and P2 — simulated house on an MQTT broker (2026-12-29)

- [x] **HouseSim MQTT P2 — EV charger and heat pump** `[dev]` *(built 2026-12-29)*: the house also has a wallbox with a car and a heat pump with a store, and the lab check covers both. **Done when:** the setpoints and enables of both act in the simulated house.
- [x] **HouseSim MQTT P1 — PV, battery, load, grid and lab** `[dev]` *(built 2026-12-28)*: measured values, setpoints, the required fallback and faults, with a container lab of its own. **Done when:** Earnie runs Live against the simulated house over Mosquitto, and a hard stop of Earnie leads to the fallback in the documented time. Guide: `docs/entwicklung/mqtt-lab-setup.md`.

### MQTT P0–P6 — smarthome backend over MQTT only (2026-12-28)

- [x] **MQTT P0 — Decisions** `[dev]` *(2026-12-27)*: MQTT becomes a fourth `ehal.backend` in the same build; plain numbers in EHAL units, one topic per qualified EHAL ID; state, plan and prices only with this backend.
- [x] **MQTT P1 — Southbound read** `[feat]` *(built 2026-12-27)*: Earnie reads every activated signal from the broker; it sends no setpoints yet, the plant is not controlled. **Done when:** a Live cycle runs with all required signals over MQTT only. Setup: `docs/einrichtung/mqtt-broker.md`.
- [x] **MQTT P2 — Southbound write** `[feat]` *(built 2026-12-27)*: setpoints, enables and the heartbeat go to the broker, after the user has confirmed the fallback of the smarthome once. **Done when:** every `set_*` of the Schreibtest arrives in EHAL units. Setup: `docs/einrichtung/mqtt-broker.md`. **Live check** open: no plant runs MQTT yet.
- [x] **MQTT P3 — Signal list and export** `[feat]` *(built 2026-12-28)*: EHAL-Com shows the state of every signal at the broker and exports the topic contract as a file. **Done when:** every activated signal shows a correct state and is in the export. Setup: `docs/einrichtung/mqtt-broker.md`. **Live check** open: no plant runs MQTT yet.
- [x] **MQTT P4 — Northbound state and plan** `[feat]` *(built 2026-12-28)*: plan, current decisions, operating state and savings as retained topics, only when the user switches them on, with their own validity. **Done when:** with the switch on they are on the broker, valid against the documented schema and marked when they are outdated; with the switch off nothing of it is there. Setup: `docs/einrichtung/mqtt-broker.md`. **Live check** open: no plant runs MQTT yet.
- [x] **MQTT P5 — Northbound tariff prices** `[feat]` *(built 2026-12-28)*: import and export price of the active tariff as retained topics in the payloads of Earnie-TarEd, only when the user switches them on, with their own validity. **Done when:** with the switch on the prices of the plan are on the broker, valid against the documented schema and marked or removed when they are outdated; with the switch off nothing of it is there. Setup: `docs/einrichtung/mqtt-broker.md`. **Live check** open: no plant runs MQTT yet.
- [x] **MQTT P6 — Docs and lab** `[feat]` *(built 2026-12-28)*: the setup page leads from the broker to the controlled plant, the topic contract is complete, and one command checks Earnie against a real Mosquitto with a simulated house. The minimum charge level of the battery is now repeated for as long as Earnie controls it, so a smarthome gets it after any break. **Done when:** the pages match the code and the check is green. Guide: `docs/entwicklung/mqtt-lab-setup.md`. **Live check** open: a real smarthome product and a real plant.

### Tariff catalog and Swiss francs (2026-12-28)

- [x] **Tariff catalog at the state of 2026-12-28** `[fix]` *(2026-12-26 and 2026-12-28)*: prices, base fees and surcharges of several Austrian tariffs and of EKZ corrected after the suppliers' price sheets, smartTIMES with its three price zones, feed-in prices up to the end of 2026. New installations only: existing ones keep their own copy of the catalog.
- [x] **Tariffs in Swiss francs are shown in francs** `[fix]` *(2026-12-28)*: the tariff preview and the tariff table of the yearly invoice labelled monthly fees in euros; the preview left out the energy price of fixed tariffs.

### EHAL-Com: optional signals (2026-12-28)

- [x] **EHAL-Com: filter and sort the optional signals** `[feat]` *(2026-12-28)*: the switches of the signal list can be limited to one device and ordered by component, EHAL ID or meaning.

### Test queue: order and expected end (2026-12-28)

- [x] **Test queue: order, expected end and JSON status** `[dev]` *(2026-12-28)*: waiting test runs can be reordered, and the status names the session and the expected end.

### Bugfix — Loxone check script on other smarthome backends (2026-12-27)

- [x] **Bugfix — the Loxone check script writes wrong powers with Home Assistant** *(found and fixed 2026-12-27)*: `scripts.watch_loxone_states`, which is only started by hand, set battery limits a thousand times too small. It now does nothing unless the backend is Loxone.

### Cockpit picture „Energie gerade“ — power in W or kW and outdoor temperature (2026-12-27)

- [x] **Cockpit picture „Energie gerade“ shows power in W or kW** `[feat]` *(2026-12-27, maintainer)*: every power in the picture has at most three digits, in W below 1 kW and in kW from there on.
- [x] **Cockpit picture „Energie gerade“ shows the outdoor temperature** `[feat]` *(2026-12-27, maintainer)*: below the sun or moon, from the outdoor sensor or else from the weather forecast.

### Bugfix — end of a Cockpit exception accepted in production (2026-12-27)

- [x] **Bugfix — a Cockpit exception ends at the old ready-by time** *(found 2026-12-21 in the live check, 2.9.0-dev.5; fixed 2026-12-21)*: charge limit and „Jetzt laden“ kept their old end when „Fertig um“ was changed afterwards. They now follow the ready-by time in force.

### Bugfix — one default charging efficiency (2026-12-27)

- [x] **Bugfix — different default charging efficiencies of an EV** *(found and fixed 2026-12-27)*: house profiles, house configurator, planning and Loxone import used 0.95 when no value was named, one part of the control 0.90. Now it is 0.90 everywhere. Stored values stay as they are.

### Bugfix — second round of lab tests (2026-12-26)

- [x] **Bugfix — the tariff page saves a monthly feed-in rate that Earnie rejects** *(found 2026-12-25 in the code review; fixed 2026-12-26 with Earnie-TarEd `v0.1.21`)*: a monthly table with 0.0 or a negative rate was saved, and then Szenarienkonfigurator and Scenario Explorer did not load. The page now refuses it and names the month.
- [x] **Bugfix — invoices of the Scenario Explorer overwrite each other or stay from old runs** *(found 2026-12-25 in the code review; fixed 2026-12-26)*: two scenarios with similar names shared one invoice file and one bar in the monthly chart; invoices of deleted scenarios stayed.
- [x] **Bugfix — a window computed on demand is not the window the run booked** *(found 2026-12-25 in the code review; fixed 2026-12-26)*: such a chart can differ from the booked costs; it now carries the note „Nachrechnung“.
- [x] **Bugfix — battery efficiency and standby recommendation use the first battery only** *(found 2026-12-25 in the code review; fixed 2026-12-26)*: with several house batteries the recommendation was wrong. It is now left out there, with a note.
- [x] **Bugfix — past energy of an appliance depends on today's start plans** *(found 2026-12-25 in the code review; fixed 2026-12-26)*: for appliances without own metering past hours changed when a start plan expired. They now stay in the base load.
- [x] **Bugfix — "Geräte" offered start times in the past when the plan was old** *(found 2026-12-25 in the code review; fixed 2026-12-26)*: after an outage of the optimizer the page recommended starts that were already over.
- [x] **Bugfix — old climate files were never deleted** *(found 2026-12-25 in the code review; fixed 2026-12-26)*: the cache of the weather archive grew every day.
- [x] **Bugfix — regenerated baseline has almost no base load** *(found 2026-11-22; fixed 2026-11-22, warning added 2026-12-23)*: when the consumers of the house profile take nearly the whole annual consumption, the plan expected too little base load. Measured hours now have priority, and a warning names a fitting annual consumption.

### Bugfix — reserve file lock accepted in production (2026-12-26)

- [x] **Bugfix — UI and daemon wrote the reserve file without a common lock** *(found 2026-12-25 in the code review; fixed 2026-12-26)*: „Gerät läuft jetzt“ could be lost when it was pressed at the wrong moment.

### Bugfix — accepted in lab tests (2026-12-26)

- [x] **Bugfix — a physical powerstation as appliance reserve was charged without end** *(found and fixed 2026-12-25)*: its own state of charge now ends the charge, and its output releases the reserve.
- [x] **Bugfix — no plan at all in three situations** *(found and fixed 2026-12-25)*: the house ran without control when an uncontrolled battery was full with PV above the export cap, when two cars did not fit on the free wallboxes, or when a pool filter had only one free slot.
- [x] **Bugfix — an EV without a state of charge was charged past its target** *(found and fixed 2026-12-25)*: the energy already charged now counts.
- [x] **Bugfix — a car that stayed plugged in was not charged again** *(found and fixed 2026-12-25)*: after its target was reached, a raised limit, "Jetzt laden" and a used battery were ignored until the car was unplugged. They now start a new charge; a used battery from 5 points below the reached SoC.
- [x] **Bugfix — a plug signal without a value was shown as "not plugged in"** *(found in the review of 2026-12-25; fixed 2026-12-26)*: the plan and the log did not say that the plug signal of the wallbox had no value.
- [x] **Bugfix — an interrupted migration or pack import left a mixed config** *(found and fixed 2026-12-25)*: the backup is put back at the next start, with a notice; the import makes a backup first.
- [x] **Bugfix — thermal plan ignores the outdoor sensor when Open-Meteo fails** *(found 2026-11-29 in the PV snow switch review; fixed 2026-11-29)*: a failed weather fetch stopped the thermal plan although an outdoor sensor was mapped.
- [x] **Bugfix — the house profile's ready-by time changed at midnight between working days and weekend** *(found 2026-12-21 in the review of the Cockpit exceptions; fixed 2026-12-21)*: the plan now takes the ready-by time of the departure day; before, a long charge could come too late.
- [x] **Bugfix — a controlled consumer counted twice on Home Assistant** *(found and fixed 2026-12-25)*: PV surplus charging switched on and off every quarter hour. Every measured consumer now leaves the base load.
- [x] **Bugfix — Scenario Explorer run ignored the free memory** *(found, decided and fixed 2026-12-25)*: a run now also respects the free memory of the device.
- [x] **Bugfix — a numeric ready-by time in Loxone seconds gives no deadline** *(found 2026-12-23 in a code review; fixed 2026-12-24)*: such a value was dropped and the time of the house profile was used.
- [x] **Bugfix — no live power values on Home Assistant with a second house battery in `components.json`** *(found 2026-12-25 on a lab install; fixed 2026-12-25; since 9a765e1, only in 2.9.0-dev)*: no live values were shown although both batteries were mapped.
- [x] **Bugfix — the Loxone import failed for a house with a heating system** *(found and fixed 2026-12-25)*: the save stopped with „heating_power_kw fehlt“.
- [x] **Bugfix — after a Loxone import the optimizer did not start** *(found and fixed 2026-12-25)*: the import wrote signals of the wallbox that the start check refused.
- [x] **Bugfix — Home Assistant got a feed-in limit of a few watts, and Silent mode still controlled devices** *(found 2026-12-25 in the code review; fixed 2026-12-25; same code in 2.8.0)*: the export limit was sent in the wrong unit, so a 9 kW plant got 9 W; in Silent mode the planned values went out as well.
- [x] **Bugfix — config snapshots of the recorder held credentials** *(found and fixed 2026-12-25)*: passwords and user names, also inside URLs, are removed from new snapshots, and from older ones when a support package is built. Snapshots are now gzip files.
- [x] **Bugfix — HA add-on: two start problems** *(found and fixed 2026-12-25)*: an interrupted copy of the old config directory counted as complete; nginx did not start on a kernel without IPv6.
- [x] **Bugfix — the first log entry after a power loss was lost** *(found 2026-12-19 on the lab Raspberry Pi 5; fixed 2026-12-19)*: the entry was missing in the analysis; planning was not affected.

### Bugfix — live checks accepted by the maintainer (2026-12-26)

- [x] **Bugfix — the Schreibtest cannot send the heat pump's store target and other setpoints** *(found 2026-12-23 while forcing a heat pump run for a meter test, 2.9.0-dev.6; fixed 2026-12-23)*: all activated setpoints of the heat pump and the target SoC can be sent; a locked one says why.
- [x] **Bugfix — „Energie gerade“ and the status sentence of the Cockpit do not agree** *(found 2026-12-25 by the maintainer on the live site; fixed 2026-12-25)*: the figures in the picture did not add up to 0, and the sentence said „Die Sonne deckt den Hausverbrauch“ above 0.2 kW from the grid.
- [x] **Bugfix — „Energie gerade“ shows a house that produces power** *(found 2026-12-25 by the maintainer on the live site; decided and fixed 2026-12-25)*: −1.0 kW at the house while the car charged.
- [x] **Bugfix — Cockpit in Silent mode claimed actions** *(found, decided and fixed 2026-12-25)*: it now says that Earnie only observes.
- [x] **Bugfix — the Cockpit keeps the old alarm after the smarthome reports none** *(found 2026-12-23 in a code review, from reading the code; fixed 2026-12-24)*: after the alarm was switched off, the Cockpit still showed the old one „aus dem Smarthome“.
- [x] **Bugfix — the last setpoints stayed in place when nobody planned any more** *(found 2026-12-25 in the code review; decided and fixed 2026-12-25; same code in 2.8.0)*: after the switch to Silent, or while no plan was completed, a forced charge stayed active.
- [x] **Bugfix — setpoints of a battery Earnie no longer controls stayed active** *(found and fixed 2026-12-25)*: they are now released once.
- [x] **Bugfix — baselines hold the virtual reserve in every slot** *(found 2026-11-25; decided and fixed 2026-12-23)*: baselines and savings no longer contain the reserve; the savings calculation restarts once.
- [x] **Bugfix — a device named "Pool-Filter" stopped the optimizer** *(found and fixed 2026-12-25)*: the pool filter is an explicit choice in the house form.
- [x] **Bugfix — "Jahresverbrauch" on a CSV shorter than a year is a partial sum** *(found 2026-11-21; decided and fixed 2026-12-23)*: the figures are labelled with the dates the file covers, and the model shows the same period.
- [x] **Bugfix — Scenario Explorer: old results shown as current after a change of the house** *(found 2026-12-25; decided and fixed 2026-12-25)*: results are now marked as outdated after every change that affects them. Every stored result counts as outdated once.

### Bugfix — live checks passed on the production install (2026-12-26)

- [x] **Bugfix — start check of the live scenario never ran** *(found, decided and fixed 2026-12-25)*: a plant that breaks a live rule (two tariffs, two controllers on the grid meter, two grid-tied house batteries) no longer starts, as documented.
- [x] **Bugfix — the plan starts with a wrong base load while the grid meter is late** *(found 2026-12-25 with "„Energie gerade“ shows a house that produces power"; fixed 2026-12-25)*: the base load of the current quarter hour was wrong when a device had just started or stopped.
- [x] **Bugfix — the smarthome's ready-by time is lost when Loxone stops repeating it** *(found 2026-12-23 while preparing the midnight live check, 2.9.0-dev.8; fixed 2026-12-23)*: the last time sent stays valid while the smarthome is silent.
- [x] **Bugfix — `limits_from_live` can read back Earnie's own written limits** *(found 2026-11-25; decided and fixed 2026-12-23)*: a warning in the log and the live monitor names a limit signal that only repeats Earnie's own value.
- [x] **Bugfix — OpenEMS reads wait up to 5 s** *(found 2026-12-18 on a Raspberry Pi 5 with OpenEMS 2026.12.0; fixed 2026-12-18)*: each cycle lost about 10 s, so the setpoints came late.

### Bugfix — December code review, fixes covered by tests (2026-12-26)

- [x] **Bugfix — wrong slots in the night the clocks go back** *(found and fixed 2026-12-25)*: four quarter hours got the plan of another hour.
- [x] **Bugfix — several batteries in `components.json`: setpoints went to the first one** *(found and fixed 2026-12-25)*: the battery of the Live scenario counts as the primary one, for its state of charge, its limits and its setpoints.
- [x] **Bugfix — smaller findings in the daemon's cycle** *(found and fixed 2026-12-25)*: after an outage the old state of charge no longer overrides the sensor, and the retry of an aborted cycle plans for the same quarter hour.
- [x] **Bugfix — an EV without charging power migrated into a config that does not load** *(found and fixed 2026-12-25)*: the migration now asks for the power.
- [x] **Bugfix — the page for a config that does not load had no upload** *(found and fixed 2026-12-25)*: it shows the pack import, also for invalid JSON.
- [x] **Bugfix — smaller migration findings** *(found and fixed 2026-12-25)*: filter start 0:00 became 10:00; a plant binding was dropped when the battery held an empty or different one.
- [x] **Bugfix — state files after a power cut** *(found and fixed 2026-12-25)*: a damaged file no longer stops planning; one torn entry no longer drops the whole recording from the support package.
- [x] **Bugfix — memory grew while cycles kept failing** *(found and fixed 2026-12-25)*
- [x] **Bugfix — Loxone: a PV meter a few watts below 0 at night stopped the live reading** *(found and fixed 2026-12-25)*: a small negative value counts as 0, a larger one stays an error.
- [x] **Bugfix — Loxone: smaller findings** *(found and fixed 2026-12-25)*: the signal list shows W for the charge power reported by the car; the import takes "Netzwerkschrank" / "Netzteil …" as consumers; a push at the same time no longer loses the time of the last `status.json` fetch.
- [x] **Bugfix — ready-by time in the night of a clock change** *(found and fixed 2026-12-25)*: it was one hour off.
- [x] **Bugfix — stars of the start recommendation at negative prices** *(found and fixed 2026-12-25)*: every start had one star, also the cheapest.
- [x] **Bugfix — `cons_data` took the new setpoint for a power measured before it** *(found and fixed 2026-12-25)*: for a Loxone consumer without a meter the first and last sample of a run was wrong.
- [x] **Bugfix — battery used to burn PV that has to be curtailed** *(found and fixed 2026-12-25)*: with battery wear off and an export cap, the plan could charge and discharge at once.
- [x] **Bugfix — charging planned for a car that is away** *(found and fixed 2026-12-25)*: at negative prices or with PV above the export cap, the plan could charge before the arrival or after the deadline.
- [x] **Bugfix — pool filter program shorter than its whole hours** *(found and fixed 2026-12-25)*: a program of 1.5 h blocked 2 h, one of 0.25 h blocked 1 h.
- [x] **Bugfix — house without a heat store cooled down while prices kept falling** *(found, decided and fixed 2026-12-25)*: with falling prices the heating moved to the evening every day. Far below the comfort band the heat pump now runs at once, whatever the price.
- [x] **Bugfix — impossible store temperature was used** *(found and fixed 2026-12-25)*: a broken sensor (-127 °C, 200 °C) heated all day or not at all. It now counts as missing, with a warning.
- [x] **Bugfix — fuel cost and heating rod in the Scenario Explorer: wrong house in the current year** *(found and fixed 2026-12-25)*: results that reach into the current year were wrong for houses with a fuel heating or a heating rod.
- [x] **Bugfix — limits of the heat pump** *(found and fixed 2026-12-25)*: time window, longest run and starts per day hold at negative prices too; a small heat pump no longer stops the year profile with an error.
- [x] **Bugfix — weather of the wrong hour around a clock change** *(found and fixed 2026-12-25)*: temperature and irradiance were one hour off after the change (PV only with Open-Meteo as source or substitute).
- [x] **Bugfix — Scenario Explorer: changed levies did not renew stored results** *(found and fixed 2026-12-25)*: results of houses with a levy set are computed once more.
- [x] **Bugfix — price forecast with gaps in the EU data** *(found and fixed 2026-12-25)*: missing values distorted the forecast.
- [x] **Bugfix — editing a battery changed which one is controlled** *(found and fixed 2026-12-25)*: a saved battery moved to the end of the list, so another house battery, also one used only for comparison, became the first and got the setpoints.
- [x] **Bugfix — "Übernehmen" pressed again in the setup assistant** *(found and fixed 2026-12-25)*: it overwrote changes made in the forms without showing the list.
- [x] **Bugfix — CSV import** *(found and fixed 2026-12-25)*: a rejected battery or grid file replaced the stored one; a corrected file of the same name was not used in the balance; with counter and power in one file the power column was read as a counter; energy per interval under a `[kWh]` header was read as a meter reading and is now refused; an upload in a new profile could replace a file of the profile shown before.
- [x] **Bugfix — smaller UI faults** *(found and fixed 2026-12-25)*: "Jetzt laden" kept the old target after the charge limit was raised; a stored 0 for tolerance or heat loss came back as the default; the battery level in the energy flow stood still between page runs; the Monitor took longer with every month of log.
- [x] **Bugfix — container health check with another UI port** *(found and fixed 2026-12-25)*: it always asked 8501.
- [x] **Bugfix — climate cache after a power cut** *(found and fixed 2026-12-25)*: a cut-off file stopped heat pump planning until it was deleted; files are now replaced as a whole, and at most 16 stay in memory.
- [x] **Bugfix — Scenario Explorer run** *(found and fixed 2026-12-25)*: a failing scenario was reported only after all others were done; the progress file was written 35,000 times per reference; an interrupted save mixed two runs; the note on load shifting counted quarter-hour kW as kWh.
- [x] **Bugfix — "Historisch" paid the fee of the feed-in supplier** *(found, decided and fixed 2026-12-25)*: a scenario without PV and without a battery has no contract for feed-in. Savings against "Historisch" get smaller by that fee if import and export are at different suppliers.
- [x] **Bugfix — one-time UI simulation replaced the plan of the service** *(found, decided and fixed 2026-12-25)*: Cockpit and devices showed it as a running plan. It now stays in the browser session.
- [x] **Bugfix — HA add-on: option `ehal_http_port` cut Home Assistant off** *(found, decided and fixed 2026-12-25)*: only container port 8541 is mapped, so Earnie now always listens there and the option is informational.

### Weather and market data credit in the UI and docs (2026-12-26)

- [x] **Weather data credit in the UI and docs** `[fix]` *(found 2026-12-23)*: the UI and the user docs credit Open-Meteo with link and licence.

### DatedGrid P3 — Earnie reads versions (2026-12-26)

- [x] **DatedGrid P3 — Earnie reads versions** `[feat]` *(2026-12-26)*: a scenario across a price date shows both prices in invoice and plan, a later price change marks stored results as outdated, and the house profile names the next change and prices that need a new check.

### Monitor — two expanders removed (2026-12-25)

- [x] **Monitor: expanders „Simulations-Details“ and „Energievergleich Baseline vs. Optimierung“ removed**: without replacement (maintainer's decision).

### Bugfix — Cockpit follows the house, charge limit off the step grid (2026-12-25)

- [x] **Bugfix — „Energie gerade“ in the Cockpit is out of step with the house** *(found 2026-12-21 by the maintainer on the live site, 2.9.0-dev.6; fixed 2026-12-21, verified live 2026-12-25)*: an open Cockpit page kept the live figures of its last load or click.
- [x] **Bugfix — the charge limit slider shows 99 % as 100 %** *(found 2026-12-22 in the live check, 2.9.0-dev.6; fixed 2026-12-24, verified live 2026-12-25)*

### Dependency reduction — PyYAML only for tests (2026-12-25)

- [x] **PyYAML → `[dev]`** `[qual]` *(part of Dependency reduction — direct dependencies, library review 2026-10-29)*

### Bugfix — EU archive and site weather fetched at the right time (2026-12-25)

- [x] **Bugfix — EU power archive is downloaded inside the cycle, setpoints come late** *(found 2026-12-18 on the lab Raspberry Pi 5, 2.9.0-dev.3; fixed 2026-12-21, verified live 2026-12-25)*: the setpoints of single quarter hours came up to a minute late.
- [x] **Bugfix — the site weather is fetched in every cycle instead of every 30 min** *(found 2026-12-22 in the live check of Open-Meteo P1, 2.9.0-dev.6; fixed 2026-12-23, verified live 2026-12-25)*: far fewer requests to the weather service.

### Open-Meteo P1 — one request per site (2026-12-25)

- [x] **Open-Meteo P1 — one request per site** `[qual]` *(2026-12-21)*: one weather request per site instead of one per roof surface, about 50 a day instead of more than 300; same PV forecast.

### Pool filter: remaining-hours counter (2026-12-25)

- [x] **Pool filter: counter with the remaining hours only** `[feat]` *(2026-12-25)*: a switch in the house configurator for smarthomes whose counter holds only the hours Earnie has to add; the pool's own filter runs are then not subtracted again.

### Bugfix — Cockpit „Fertig um“ across midnight (2026-12-24)

- [x] **Bugfix — a Cockpit „Fertig um“ is no longer used for the plan from midnight** *(found 2026-12-22 in the live check, 2.9.0-dev.6; fixed 2026-12-23)*: from midnight on the plan used the smarthome's time instead of the one set in the Cockpit.

### Bugfix — Forecast saving negative in the evening (2026-12-24)

- [x] **Bugfix — the forecast saving turns negative in the evening** *(found 2026-12-23 in the live check of 2.9.0-dev.9; fixed 2026-12-23)*: forecast only; control and the savings ledger were not affected.

### Daemon without Streamlit and Plotly (2026-12-21)

- [x] **Daemon no longer loads Streamlit and Plotly** `[qual]` *(2026-12-21)*: the service needs less memory; no change in plans or setpoints.

### Bugfix — Ready-by time at a half or quarter hour (2026-12-21)

- [x] **Bugfix — a ready-by time at a half or quarter hour is read as a full hour** *(found 2026-12-20 while building the example house of the Cockpit demo; fixed 2026-12-20)*: with a deadline of 06:30 the slots until 07:00 stayed allowed, so the car could be ready too late.

### Live checks on 2.9.0-dev.5 (2026-12-21)

- [x] **Bugfix — „Tagesziel“ in the Cockpit's weekly plan means the opposite of its label** *(found and fixed 2026-12-20)*: the field held the charge left on arrival, not a target. It is only in the house configurator now, as „Rest-SOC“.
- [x] **Bugfix — generated consumption data put every PV system on one roof** *(found and fixed 2026-12-20)*: PV systems with several roofs are now modelled per roof; existing data is reported as outdated once.
- [x] **Signal thread — field check of the gapless samples** `[dev]` *(2026-12-10)*

### Cockpit P6 — Prototype B „Mein Tag“ (2026-12-21)

- [x] **Cockpit P6 — Prototype B „Mein Tag“** `[dev]` *(implemented 2026-12-12)*: a second page with a time axis of the day; merged into the Cockpit afterwards.

### Bugfix — Setup assistant: no way from „Übernehmen“ to a result (2026-12-21)

- [x] **Setup assistant: three defects between „Übernehmen“ and the first result** `[fix]` *(found 2026-12-21 while checking the assistant for SetupAssistant P8)*: the way from „Übernehmen“ to the first result works again.

### Bugfix — Cockpit „Fertig um“ in the repeated autumn DST hour (2026-12-21)

- [x] **Cockpit „Fertig um“ in the repeated autumn DST hour** `[fix]` *(found in the review of 2026-12-12)*: in the night the clocks go back, such a time could be lost without a message.

### SetupAssistant P8 — Test environment for user tests (2026-12-21)

- [x] **SetupAssistant P8 — Test environment for user tests** `[dev]` *(2026-12-19, maintainer)*: a test person goes through the assistant alone, and the result is kept with their consent. Built 2026-12-21, two runs in a row went through.

### Cockpit P7b — Time lapse of the example house (2026-12-20)

- [x] **Cockpit P7b — Time lapse of the example house** `[dev]` *(2026-12-20, maintainer; for the Cockpit user test of April 2027)*: the demo mode shows a fictional day in fast motion.

### Cockpit — „Jetzt laden“ shown on for a low smarthome minimum (2026-12-20)

- [x] **Cockpit — „Jetzt laden“ wrongly on** `[bug]` *(found 2026-12-20 on the live site, 2.9.0-dev.4)*: display only: the plan was correct.

### SetupAssistant P4 — First result (2026-12-19)

- [x] **SetupAssistant P4 — First result** `[feat]`: from the interview to the first result in the Scenario Explorer, with comparison scenarios and a list „So wird das Ergebnis genauer“.

### SetupAssistant — changes after the first test on an installed image (2026-12-19)

- [x] **SetupAssistant — map, PV fields, clock times** `[feat]` *(maintainer's test of the page „Einrichtung“, 2026-12-19)*: the exact place is marked on a map, several PV fields can be entered, times are chosen as HH:MM.

### Bugfix: Docker image with the setup assistant verified in production (2026-12-19)

- [x] **Bugfix — Docker image without `setup_assistant/`** *(found 2026-12-11: the `2.9.0-dev.1` image failed at app start with `ModuleNotFoundError`; fixed 2026-12-11)*: the image started with an error.

### Chart 1: reserve band on the SoC line (2026-12-19)

- [x] **Chart 1: band where the plan keeps a reserve in the battery** `[feat]` *(2026-12-19)*: a yellow-orange band on the SoC line marks the quarter hours in which the plan raises the lowest charge level for the reserve.

### Thermal PWM profile — full-power day refused after rounding (2026-12-14)

- [x] **Day at full heat pump power refused** `[bug]`: a day on which the heat pump runs at full power all day was refused with an error.

### Viability study — pack template refused since the wallbox key check (2026-12-13)

- [x] **Study build stopped at import** `[bug]`

### Reference ladder — L2 heat pump rules inside the store (2026-12-13)

- [x] **L2 heat pump rules ignored the store** `[bug]`: the rule-based reference of the Scenario Explorer now respects the heat store, so the savings of houses with heat pump and store are higher than before.

### House profile layout, stage 2 (2026-12-13)

- [x] **House profile layout, stage 2** `[feat]`: consumers come before the heating, and switching „Heizung betrachten“ on creates the heating system.

### Soll-Ist — Heat pump runs without enable (2026-12-13)

- [x] **Soll-Ist — Heat pump runs without enable** `[feature]`: Chart 1 shows a yellow warning when the heat pump draws energy in a slot for which Earnie planned no enable; counterpart of the green hint „Freigabe, aber nicht angesprungen“.

### Cockpit P7 — Demo mode (2026-12-12)

- [x] **Cockpit P7 — Demo mode** `[dev]`: the Cockpit runs with an example house, without a real install.

### Cockpit P4 — Weekly calendar (2026-12-12)

- [x] **Cockpit P4 — Weekly calendar** `[feat]`: ready-by time for working days and weekend, stored in the house profile; „nur morgen“ and „jede Woche“ are clearly apart.

### Cockpit P3 — Inputs E1–E4 with smarthome reconciliation (2026-12-12)

- [x] **Cockpit P3 — Inputs E1–E4 with smarthome reconciliation** `[feat]`: ready-by time, charge limit, „Jetzt laden“ and absence can be set in the Cockpit and in the smarthome; the most recent change wins, its origin is shown.

### Cockpit P2 — Status sentence (2026-12-12)

- [x] **Cockpit P2 — Status sentence** `[feat]`: one sentence says what Earnie does now and why.

### Cockpit P1 — URL move and start page (2026-12-12)

- [x] **Cockpit P1 — URL move and start page** `[feat]`: the Cockpit is a page of its own next to the Monitor; the start page is a setting.

### SUSI P7 — Temperature-dependent COP and heat-load sizing (2026-12-11)

- [x] **SUSI P7 — Temperature-dependent COP and heat-load sizing** `[feat]`: the efficiency of a heat pump follows the outdoor temperature, in the Scenario Explorer and in Live; a hint proposes the size of the heat pump.

### SE forecast mode: PV forecast one hour late (2026-12-11)

- [x] **SE forecast mode planned the PV forecast one hour late** `[bug]`: the Scenario Explorer planned with a PV forecast that was one hour late.

### SUSI P3b — PV temperature model (2026-12-11)

- [x] **SUSI P3b — PV temperature model** `[feat]`: PV yield takes the module temperature into account, in planning and in Live.

### Counter check: a mean with a sample gap no longer rejects a counter (2026-12-11)

- [x] **False "Zähler passt nicht zur Leistung" after restarts** `[bug]` *(production 2026-12-11, maintainer's house)*: EHAL-Com warned about a counter that was correct.

### SetupAssistant P5a — Source for the heating full-load hours (2026-12-11)

- [x] **SetupAssistant P5a — Source for the heating full-load hours** `[docs]`

### SetupAssistant P5 — Heating (2026-12-11)

- [x] **SetupAssistant P5 — Heating** `[feat]`: heat pump or other heat source from living area, building age and persons.

### SetupAssistant P3 — EV from distances (2026-12-11)

- [x] **SetupAssistant P3 — EV from distances** `[feat]`: the electric car is set up from the distances driven, the size class and the wallbox power.

### SetupAssistant P2a — Sources for the appliance type defaults (2026-12-11)

- [x] **SetupAssistant P2a — Sources for the appliance type defaults** `[docs]`

### SetupAssistant P2 — Appliances (2026-12-11)

- [x] **SetupAssistant P2 — Appliances** `[feat]`: washing machine, dryer and dishwasher are set up from efficiency class or age and the number of persons.

### SetupAssistant P1 — Frame (2026-12-11)

- [x] **SetupAssistant P1 — Frame** `[feat]`: page „Einrichtung“ with the interview, the proposal and „Übernehmen“.

### Heating rod hint in the Hauskonfigurator (2026-12-11)

- [x] **Heating rod hint in the Hauskonfigurator** `[feat]`: a hint under the rod fields says that the rod has no fixed consumption and is planned by Earnie.

### Monitor Sankey height by total power flow (2026-12-11)

- [x] **Monitor Sankey — height follows the total power flow** `[feat]`: the height of the energy flow picture grows with the power that flows.

### Rename „Live-Szenario“ (2026-12-11)

- [x] **Rename „Live-Szenario“ to „Ist-Szenario“ / „Referenz-Szenario“** `[feat]` *(decided 2026-11-03, from the heating-system variants discussion; planned for 2.9 on 2026-12-11)*: the scenario Earnie runs live is called **Ist-Szenario**, in the Scenario Explorer **Referenz-Szenario**.

### PV power plausibility check (2026-12-11)

- [x] **PV power plausibility check (kWp)** `[feat]`: one array above 100 kWp, or a sum far above the inverter's PV input, gives a warning that names the mix-up of Wp and kWp.

### SetupAssistant P0 — Concept (2026-12-11)

- [x] **SetupAssistant P0 — Concept** `[dev]`

### HeatControl starts per day as a metric (2026-12-11)

- [x] **HeatControl — starts per day as a metric** `[qual]`: starts and median run length per heat pump are recorded every day.

### Doc review checklist since v2.3.2 closed (2026-12-11)

- [x] **Doc review checklist (since `v2.3.2`)** `[dev]`

### Items found done in the future-backlog check (2026-12-11)

- [x] **Tariff library renamed Edibert -> Earnie-TarEd** `[dev]` *(decided 2026-12-02)*
- [x] **Study: heat store sized per heating system** `[chore]` *(decided 2026-11-07, maintainer: in place before the next study run; moved from 2.8 on 2026-11-09)*
- [x] **HeatControl P2–P5 — Live code** `[feat]`: the store target and its feedback signals, shipped with 2.8.0.
- [x] **Reverse Shadow — switch-over procedure** `[dev]`
- [x] **HouseSim Series P1 — EV SoC model in the core** `[dev]`

### Cognitive complexity: gate value 15 reached (2026-12-11)

- [x] **Lower the gate value towards 15** `[qual]`

### Snow switch panel: side by side, shown only with frost (2026-12-10)

- [x] **Snow switch: checkboxes side by side, shown only when relevant** `[feat]` *(2026-11-30, maintainer)*: the panel shows only with frost in the forecast or while a plane is marked.

### Split of the daemon cycle (2026-12-10)

- [x] **Split of the daemon cycle** `[qual]`

### SonarCloud code smells: mechanical cleanup and complexity splits (2026-12-10)

- [x] **SonarCloud code smells — triage and mechanical cleanup** `[qual]` *(snapshot 2026-11-26, `main`)*

### Grid counter mean check: the grid is judged like PV (2026-12-10)

- [x] **Grid counter mean check — evaluate with gapless samples** `[dev]` *(2026-12-10, left from the signal thread)*

### Signal thread: gapless live samples beside the cycle (2026-12-10)

- [x] **Signal thread — sample live inputs without the cycle gap** `[dev]`: live values are sampled without gaps while a plan is calculated.

### Inverter form: own control labels, type help, PV form hint (2026-12-10)

- [x] **Inverter form: control labels and type hints read like battery settings**: the control options say whether Earnie sets the AC limit, and the type help names the battery inverter without PV.

### Bugfix: EHAL-Com min-SoC and battery metrics verified in production (2026-12-10)

- [x] **Bugfix — EHAL-Com hides the held `set_ess_min_soc` and calls the written value held** *(found 2026-11-29 on the production install, 2.8.0-dev.46; fixed 2026-11-29)*
- [x] **Bugfix — battery η and standby in "Analyse Verbrauch & Kosten" far off** *(found 2026-11-29 on the production install, 2.8.0-dev.44; fixed 2026-11-29)*: efficiency and standby recommendation were wrong for short windows.

### Bugfix: reserve release and min-SoC write fixes verified in production (2026-12-10)

- [x] **Bugfix — a single power reading of a switched-off appliance releases its reserve** *(found 2026-11-30 on the production install, 2.8.0-dev.50; fixed 2026-11-30)*: a short spike no longer releases the reserve.
- [x] **Bugfix — an interval program counts as several appliance runs** *(found 2026-11-30 on the production install, 2.8.0-dev.48; fixed 2026-11-30)*: a washing or dishwasher program with pauses was taken for several runs, so the reserve was charged again during the program.
- [x] **Bugfix — restart during an appliance run writes `set_ess_min_soc` twice** *(found 2026-11-30 on the production install, 2.8.0-dev.49; fixed 2026-11-30)*

### Bugfix: demo checks of the house configurator fixes (2026-12-10)

- [x] **Bugfix — inverter for a new PV field is missing from the inverter list** *(found 2026-12-09 by hand on the Community Cloud demo 2.8.0-rc.4; fixed 2026-12-09)*: in a house without an inverter the new PV field stayed unsaved.
- [x] **Bugfix — house configurator jumps to the Szenario-Explorer once planning is ready** *(found 2026-12-08 by the browser journey test, seen again on 2.8.0-rc.3; fixed 2026-12-08)*: a session keeps its start page.

### Code review by package closed (2026-12-10)

- [x] **Code review by package: remaining order** `[dev]`

### Version 2.8.0 released (2026-12-09)

- [x] **2.8 RC hardening** `[qual]` *(left from the beta checklist and the 2.8 quality gate, 2026-11-25)*
