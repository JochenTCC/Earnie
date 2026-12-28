# Epics and phases

Valid names of epics and their phases (rule `.claude/rules/roadmap-nomenclature.md`). Status and content are in [Backlog.md](Backlog.md) and [Backlog-Erledigt.md](Backlog-Erledigt.md). Epics without a line here, and the content of closed phases, are in the internal registry of the same name.

* **EHAL-Com signal contract (`Binding`):** P1 (qualified EHAL ID), P2 (Signal list + match status), P3 (Loxone VO / VI export), P4 (import hardening + discovery), P5 (HA: HTTP contract + YAML package), P6 (Kennung as editable variable)
* **Plant topology (`Topology`, 2.7):** Phases P1–P5
* **Inverter entity (`Inverter`, 2.7.l):** Phases P1–P5
* **Config migration (`ConfigMigration`, 2.7):** P1 (steps + CLI), P2 (startup gate), P3 (wizard UI), P4 (rule, release process, docs)
* **Early-start scheduling (`EarlyStart`, 2.7):** Phases P0, P1
* **Opt-in install counter (`UsagePing`, 2.7):** P1 (client), P2 (milestones), P3 (consent UI), P4 (receiver + deployment), P5 (docs + privacy)
* **HA contract testbed (`HA Testbed`, 2.7):** Phases P0–P5
* **HouseSim exogenous series (`HouseSim Series`):** P1 (series format), P2 (HA history import / replay)
* **HouseSim on MQTT (`HouseSim MQTT`, 2.9):** P1 (PV, battery, load, grid + lab), P2 (EV charger + heat pump), P3 (permanent test stack)
* **Release Regression Suite (`Regression`):** Phases P1–P3
* **Planning calculator (`SUSI`, 2.8 + 2.9 + 2.+1):** P1 (heat sources + heating rod), P2 (solar + internal gains), P3a (horizon), P3b (PV temperature), P4 (annuity), P5 (battery ageing), P6 (consumption reference values), P7 (heat pump efficiency by temperature)
* **Earnie-TarEd integration (`Earnie-TarEd`, 2.8):** Phases P0–P8
* **Savings ledger (`Ledger`, 2.8):** Phases P0–P11
* **SE rule-based reference (`RuleRef`, 2.8):** Phases P0–P5
* **Virtual reserve (`Reserve`, 2.8):** Phases P0–P4
* **Support upload (`SupportUpload`, 2.9):** P1 (smaller debug dump), P2 (upload with codes + contract), P3 (UI send + client encryption), P4 (fetch into intake + retention check), P5 (one-click registration + upload without code)
* **Heat control (`HeatControl`, 2.8 + 2.9 + 2.+1):** P1 (feedback signals), P2 (operating state), P3 (store target), P4, P5 (efficiency by temperature), P6 (building as a store), P7, P8 (ready-by temperature)
* **MQTT backend (`MQTT`, 2.9):** P0 (decisions), P1 (southbound read), P2 (southbound write), P3 (Signal list + topic export), P4 (northbound state + plan), P5 (northbound tariff prices), P6 (docs + lab)
* **Setup assistant (`SetupAssistant`, 2.9):** P0 (concept), P1 (frame), P2 (appliances), P3 (EV from distances), P4 (first result), P5 (heating), P6 (absences), P7 (path to Live), P8 (test environment)
* **End-user cockpit (`Cockpit`, 2.9):** P1 (URL move + start page), P2 (status sentence), P3 (inputs + smarthome reconciliation), P4 (weekly calendar), P5 (cards), P5b (nudges), P6 (time axis), P7 (demo mode), P7b (time lapse), P8 (local usage log)
* **Dated grid prices (`DatedGrid`, 2.9):** P1 (Earnie-TarEd: format, engine, editor), P2 (earnie-server: package build), P3 (Earnie reads versions), P4 (catalog + migration)
