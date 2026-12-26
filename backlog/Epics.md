# Epics and phases

Valid names of epics and their phases (rule `.claude/rules/roadmap-nomenclature.md`). Status and content are in [Backlog.md](Backlog.md) and [Backlog-Erledigt.md](Backlog-Erledigt.md).

* **UI Sunset-2-Sunset (`UI S-2`):** P1 (Navi/Mode), P2 (Data/Table), P3 (Charts/Markers/Steps 3a–3d), P4 (Docs/Tests)
* **Parameter Adaptation (`Adaptation`):** P1 (Skeleton), P2 (PV New), P3 (PV Pilot), P4 (UI Viz)
* **Generic Thermal Models (`Thermals`):** P1 (Single-Node), P2 (Coupled), P3 (Adaptation)
* **MILP Sunset Horizon (`MILP Horizon`):** Phases P1-P5
* **Release Regression Suite (`Regression`):** P1 (MVP: runner, cases, golden), P2 (customer data / private repo), P3 (CI gate + scrubber)
* **Inverter entity (`Inverter`, 2.7.l):** P1 (schema + resolution + migration), P2 (UI + docs), P3 (MILP clipping), P4 (EHAL role), P5 (follow-ups)
* **EHAL-Com signal contract (`Binding`):** P0 (spikes), P1 (qualified EHAL ID + parser), P2 (Signal list + match status), P3 (Loxone VO / VI export), P4 (import hardening + discovery), P5 (HA Weg B: HTTP contract + YAML package), P6 (Kennung as editable variable)
* **Plant topology (`Topology`, 2.7):** P1 (explicit root + regulator declaration + validation), P2 (live-balance coverage), P3 (per-ESS setpoint writes), P4 (reactive regulator in the MILP), P5 (balance nodes + attribution)
* **Session Conclusion:** Phases P1-P2
* **Migration (`docs/dev/done/MIGRATION.md`):** Phases P1-P7
* **Config migration (`ConfigMigration`, 2.7):** P0 (inventory + fixtures), P1 (step registry + planner/runner + CLI), P2 (startup gate), P3 (wizard UI), P4 (rule, release process, docs)
* **Early-start scheduling (`EarlyStart`, 2.7):** P0 (always-on duration, event + punctuality recording), P1 (early start on by default: lead estimator + split cycle, commit at tick)
* **Opt-in install counter (`UsagePing`, 2.7):** P1 (client + mock tests), P2 (daemon hook + milestones), P3 (consent UI), P4 (receiver + deployment), P5 (docs + privacy)
* **Thermal horizon simulation (`ThermalHorizon`, 2.7):** P1 (thermal parameters from one year sim), P2 (Live store context without year profile), P3 (collector irradiance forecast), P4 (house-only horizon without storage), P5 (guard test)
* **HouseSim exogenous series (`HouseSim Series`):** P1 (series format + driver + synthetic generators), P2 (HA history import / replay)
* **HA contract testbed (`HA Testbed`, 2.7):** P0 (baseline smoke with `evcc_en`), P1 (archetype generator), P2 (S4 external archetype dir + build/fill), P3 (compose + install script), P4 (automated check), P5 (docs + support playbook)
* **Planning calculator (`SUSI`, 2.8 + 2.9 + 2.+1):** P1 (heat sources + heating rod), P2 (solar + internal gains), P3a (horizon), P3b (PV temperature model), P4 (annuity), P5 (battery SOH), P6 (consumption reference values), P7 (COP curve); prototype steps Proto 1, 1b (sensitivity study), 2–7 on `feature/susi-prototyp`
* **Earnie-TarEd integration (`Earnie-TarEd`, 2.8):** P0 (packaging + license decision), P1 (data files + read-only coexistence), P2 (Netznutzung split + migration), P3a (engine parity harness), P3b (engine switch), P4a (market prices live), P4b (market prices SE / backtesting), P5 (forecast handover), P6 (shared weather access), P7 (editor embed), P8 (catalog decision)
* **Savings ledger (`Ledger`, 2.8):** P0 (method decisions), P1 (Chart 2 quarter-hour alignment), P2 (BL Ziel without fallback energy), P3 (shadow slot engine), P4 (day close + ledger files), P5 (daemon hook), P6 (backfill CLI), P7 (Chart 2 from the ledger), P8 (cockpit KPI + method note), P9–P10 (`savings_v: 2` flex re-timing, optional), P11 (Chart 1 baseline from the shadow chain)
* **SE rule-based reference (`RuleRef`, 2.8):** P0 (method decisions), P1 (L1 vendor-mode battery chain), P2 (L2 rule builder), P3 (ladder in the SE, L2 headline), P4 (UI ladder + docs), P5 (study export + sensitivity)
* **Virtual reserve (`Reserve`, 2.8):** P0 (field tests of the hold interface), P1 (prompt release on appliance start), P2 (price-aware floor per slot), P3 (tolerance at the floor), P4 (idle drain in the model)
* **Support upload (`SupportUpload`, 2.9):** P1 (smaller debug dump), P2 (upload with codes + contract), P3 (UI send + client encryption), P4 (fetch into intake + retention check), P5 (one-click registration + upload without code)
* **Predictive heat control (`HeatControl`, 2.+1):** P1 (feedback signals), P2 (operating state), P3 (store target), P4 (two leaky stores), P5 (COP by temperature), P6 (building as a store), P7 (scheduled demand study), P8 (ready-by temperature)
* **Parameter relevance (`ParamRelevance`, 2.+1):** P0 (inventory), P1 (sensitivity run + ranking), P2 (parameter metadata in the schema), P3 (self-identification candidates), P4 (tiered UI + wizards)
* **MQTT backend (`MQTT`, 2.9):** P0 (decisions), P1 (southbound read), P2 (southbound write), P3 (Signal list + topic export), P4 (northbound state + plan), P5 (northbound tariff prices), P6 (docs + lab)
* **Setup assistant (`SetupAssistant`, 2.9):** P0 (concept); build phases follow from P0
* **End-user cockpit (`Cockpit`, 2.9):** P1 (URL move + start page), P2 (status sentence), P3 (inputs E1–E4 + smarthome reconciliation), P4 (weekly calendar), P5 (prototype A), P6 (prototype B), P7 (demo mode), P8 (local usage log)
* **Dated grid prices (`DatedGrid`, 2.9):** P1 (Earnie-TarEd: format, engine, editor), P2 (earnie-server: package build), P3 (Earnie reads versions), P4 (catalog + migration)
