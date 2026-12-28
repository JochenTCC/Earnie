# Entwickler-Dokumentation

Diese Seiten gehören nicht zur [Anwender-Dokumentation](../README.md). Sie sind meist englisch und beschreiben, was für das Anbinden, Bauen, Testen und Veröffentlichen von Earnie nötig ist. Wie Earnie intern rechnet, ist nicht Teil dieses Repositorys.

## Anbinden

- [EHAL](../referenz/ehal.md) – Vertrag des Hardware Access Layer.
- [CONTRIBUTING.md](../../CONTRIBUTING.md) – Beiträge, neue Hub-Adapter, Hardware-Profile.

## Umgebungen und Labs

- [DEVELOPER.md](../../DEVELOPER.md) – Einrichtung, Tests, Images, Release.
- [Greenfield Dev-Stack](greenfield-dev-stack.md) – lokale Ersteinrichtung für Hauskonfigurator und Backtesting.
- [HA + evcc lab setup](ha-lab-setup.md) – Compose-Umgebung Earnie ↔ Home Assistant.
- [OpenEMS lab setup](openems-lab-setup.md) – Compose-Umgebung Earnie ↔ OpenEMS; Kurzfassung auf Deutsch: [OpenEMS-Lab](../einrichtung/openems-lab.md).
- [MQTT lab](mqtt-lab-setup.md) – simuliertes Haus, Mosquitto und ein eigenes Earnie mit dem Backend MQTT.

## Release und gesendete Daten

- [Branching & Hotfix Playbook](../workflow/branching-hotfix-playbook.md) – `main`, `release/x.y`, Tags und Hotfixes.
- [Release Checklist](../workflow/release-checklist.md) – Ablauf vom Kandidaten über den Test auf HA / LoxBerry bis zur Freigabe.
- [Usage ping](../workflow/usage-ping.md), [Feature review](../workflow/feature-review.md), [Earnie-Points](../workflow/earnie-points.md) – was gesendet wird und wie die Punkte zählen.
