# Changelog — Earnie (Vorabversion) Home Assistant Add-on

Same image family as `earnie/`. Pre-releases and official releases both bump this tree (`version:` = newest including alpha/rc on pre-release tags; matches stable on official tags).

## 2.8.1

- Pins Earnie `2.8.1` (`ghcr.io/jochentcc/earnie-energy:2.8.1`).
- Earnie release: [2.8.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.8.1)

## 2.8.0

- Earnie 2.8 plant mehrere E-Autos und Wallboxen, kennt Brennstoff-Heizungen mit Heizstab, rechnet mit einem genaueren, thermischen Hausmodell, bringt einen Tarif-Editor, berücksichtigt die leistungsabhängigen Netzentgelte in Österreich ab 2027 und zeigt die Ersparnis aus echten Messwerten.
  - Loxone-Vorlagen und Home-Assistant-Paket neu erzeugen und importieren
  - Mehrere E-Autos und Wallboxen, auch dynamisch zugeordnet
  - Öl, Gas, Pellets und Fernwärme mit optionalem Heizstab. Verschiedene Heizsysteme können verglichen werden
  - Genaueres thermisches Hausmodell und Editor für Verschattung von PV und Fenster
  - Neu: Tarif-Editor für eigene Tarife
  - Optimierung für leistungsabhängige Netzentgelte (Österreich ab 2027) vorbereitet
  - Chart „Mit Earnie gespart“ aus gemessenen Werten
- Earnie release: [2.8.0](https://github.com/JochenTCC/Earnie/releases/tag/v2.8.0)

## 2.8.0-rc.5

- Pins Earnie `2.8.0-rc.5` (`ghcr.io/jochentcc/earnie-energy:2.8.0-rc.5`).
- Earnie release: [2.8.0-rc.5](https://github.com/JochenTCC/Earnie/releases/tag/v2.8.0-rc.5)

## 2.8.0-rc.1

- Release-Kandidat für Earnie 2.8: mehrere E-Autos und Wallboxen, Brennstoff-Heizungen mit Heizstab, ein genaueres, thermisches Hausmodell, ein Tarif-Editor, Vorbereitung auf die leistungsabhängigen Netzentgelte in Österreich ab 2027 und die Ersparnis aus echten Messwerten.
  - Nach dem Update: Konfigurationsmigration per Assistent, mit Backup
  - Loxone-Vorlagen und Home-Assistant-Paket neu erzeugen und importieren
  - Mehrere E-Autos und Wallboxen, auch dynamisch zugeordnet
  - Öl, Gas, Pellets und Fernwärme mit optionalem Heizstab
  - Genaueres thermisches Hausmodell und Editor für die Verschattung
  - Neu: Tarif-Editor für eigene Tarife
  - Chart „Mit Earnie gespart“ aus gemessenen Werten
- Earnie release: [2.8.0-rc.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.8.0-rc.1)

## 2.8.0-beta.1

- Erste Beta der Linie 2.8: mehrere E-Autos und Wallboxen, Brennstoff-Heizungen mit Heizstab und Heizsystem-Vergleich, ein genaueres Hausmodell, ein Tarif-Editor, Leistungspreis und Bezugsgrenze sowie eine Ersparnis-Kachel mit echten Messwerten.
  - Nach dem Update: Konfigurationsmigration per Assistent, mit Backup
  - Loxone-Vorlagen und Home-Assistant-Paket neu erzeugen und importieren
  - Mehrere E-Autos und Wallboxen, auch dynamisch zugeordnet
  - Öl, Gas, Pellets und Fernwärme mit optionalem Heizstab, Heizsysteme vergleichen
  - Genaueres Hausmodell und Editor für die Verschattung
  - Eigene Tarife im neuen Tarif-Editor
  - Leistungspreis und Bezugsgrenze, zuerst nur beobachten
  - Kachel „Mit Earnie gespart“ aus gemessenen Werten
  - Virtuelle Reserve nur noch, wenn sie sich lohnt
- Earnie release: [2.8.0-beta.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.8.0-beta.1)

## 2.7.2

- Pins Earnie `2.7.2` (`ghcr.io/jochentcc/earnie-energy:2.7.2`).
- Earnie release: [2.7.2](https://github.com/JochenTCC/Earnie/releases/tag/v2.7.2)

## 2.7.1

- Pins Earnie `2.7.1` (`ghcr.io/jochentcc/earnie-energy:2.7.1`).
- Earnie release: [2.7.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.7.1)

## 2.7.0

- Pins Earnie `2.7.0` (`ghcr.io/jochentcc/earnie-energy:2.7.0`).
- Earnie release: [2.7.0](https://github.com/JochenTCC/Earnie/releases/tag/v2.7.0)

## 2.7.0-beta.1

- Pins Earnie `2.7.0-beta.1` (`ghcr.io/jochentcc/earnie-energy:2.7.0-beta.1`).
- Earnie release: [2.7.0-beta.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.7.0-beta.1)

## 2.7.0-alpha.9

- Community-Vorabversion der Linie 2.7: mehrere Speicher und Wechselrichter, Push-only-Anbindung, Migrationsassistent – plus HTTPS für Nutzungsstatistik/Feedback, zuverlässigere Szenario-Explorer-Buchung, die Bezeichnung „PV-Feld“ und ein LoxBerry-Update-Hinweis, der die echte Image-Version auf GHCR liest.
  - Nach dem Update: Konfigurationsmigration per Assistent, mit automatischem Backup
  - Alte Konfigurationen (z. B. mit `ehal.ha.transport`) starten jetzt in den Migrationsassistenten statt mit „Abbruch“
  - Mehrere Batterien / Powerstations und Wechselrichter als eigene Einheit
  - Home Assistant und Loxone: nur noch Push; Batterieleistung beim Entladen positiv
  - Nutzungsstatistik und SE-Sterne-Feedback über HTTPS (fester Server, kein Port 8787)
  - Szenario-Explorer: zusammenhängende Sunrise-Buchung und gebuchter Verbrauch
  - LoxBerry: Update-Hinweis aus GHCR-Image-Version (`:latest` / `:next`)
  - UI: „PV-Feld“ / „PV-Felder“ statt „PV-Anlage“
- Earnie release: [2.7.0-alpha.9](https://github.com/JochenTCC/Earnie/releases/tag/v2.7.0-alpha.9)

## 2.6.2

- Pins Earnie `2.6.2` (`ghcr.io/jochentcc/earnie-energy:2.6.2`).
- Earnie release: [2.6.2](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.2)

## 2.6.1-beta.2

- Pins Earnie `2.6.1-beta.2` (`ghcr.io/jochentcc/earnie-energy:2.6.1-beta.2`).
- Earnie release: [2.6.1-beta.2](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.1-beta.2)

## 2.6.1-beta.1

- Pins Earnie `2.6.1-beta.1` (`ghcr.io/jochentcc/earnie-energy:2.6.1-beta.1`).
- Earnie release: [2.6.1-beta.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.1-beta.1)

## 2.6.0

- Official **MINOR** after **2.5.3**. Focus: Home Assistant coupling (EHAL Pattern B), add-on channels, Shadow Mode S1 recorder, and quality hardening through the `2.6.0-alpha.*` community line.
- Earnie release: [2.6.0](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.0)

## 2.6.0-alpha.12

- Community **pre-release** of the **2.6** line. Pin this tag — **no** `:latest`.
- Earnie release: [2.6.0-alpha.12](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.0-alpha.12)

## 2.6.0-alpha.6

- Pins Earnie `2.6.0-alpha.6` (`ghcr.io/jochentcc/earnie-energy:2.6.0-alpha.6`).
- Earnie release: [2.6.0-alpha.6](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.0-alpha.6)

## 2.6.0-alpha.5

- Community **pre-release** of the **2.6** line (supersedes incomplete `2.6.0-alpha.4`). Same **2.6.r re-check** remediations plus HA add-on Dockerfile fix. Pin this tag — **no** `:latest`.
- Earnie release: [2.6.0-alpha.5](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.0-alpha.5)

## 2.6.0-alpha.3

- Community **pre-release** of the **2.6** line (follows `2.6.0-alpha.2`). Closes the remaining **2.6** feature letters (**2.6.e** / **2.6.m** / **2.6.n**) plus H0/H11 closure. Pin this tag — **no** `:latest`.
- Earnie release: [2.6.0-alpha.3](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.0-alpha.3)

## 2.6.0-alpha.2

- Community **pre-release** of the **2.6** line (follows `2.6.0-alpha.1`). Includes installation-hardening Sprint 1–3 code on `main` (**2.6.j** / **2.6.k** / **2.6.l**). Pin this tag — **no** `:latest`.
- Earnie release: [2.6.0-alpha.2](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.0-alpha.2)

## 2.6.0-alpha.1

- First community **pre-release** of the **2.6** HA-coupling line (follows official **2.5.3**). Do **not** continue `2.5.3-alpha.N` — pin this tag.
- Earnie release: [2.6.0-alpha.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.6.0-alpha.1)

## Unreleased

- **Start-Preflight (H1):** `docker/preflight.sh` (CPU x86-64-v2, beschreibbare Config/Runtime, Uhr vs. Build-Datum; Warnung bei wenig RAM/Speicher).
- **HEALTHCHECK (H4):** Image-`HEALTHCHECK` (`/_stcore/health` + Daemon-Heartbeat in `runtime/daemon_heartbeat.json`). Kein `config.yaml` `watchdog:` (addon-linter: obsolete).
- **x86-64-v2 preflight (H0):** image entrypoint (`docker/entrypoint.sh` → `docker/preflight.sh`; `run.sh` only sets the add-on docs link) checks `/proc/cpuinfo` on `x86_64` and exits with an actionable German message (Proxmox CPU type `host`) instead of a NumPy `RuntimeError` / pyarrow SIGILL traceback loop.
- **`startup: application`:** start after Home Assistant Core; daemon waits for Supervisor Core API (`wait_for_supervisor_core`) before auto-starting `main` (H7).
- **H12 stopgap:** pre-release tags no longer bump public `ha-addon-earnie` / `earnie` (official tags only).
- **`ehal_loxone_http_port`:** `run.sh` exports `EARNIE_EHAL_LOXONE_HTTP_PORT` (runtime env precedence over `config.json`, same pattern as Streamlit port).

## 2.5.3

- Official **PATCH** after **2.5.2**. HA add-on Ingress: nginx path re-inject, start-fix (broken `sed`), cold-start page „Earnie startet noch“ (HTTP 200 while Streamlit boots).
- Earnie release: [2.5.3](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.3)

## 2.5.3-alpha.6

- **Ingress start fix:** `run.sh` no longer uses a broken GNU `sed` escape (`s/[&|]/g` → unterminated `s` command) that aborted add-on start when `ingress_entry` was present. Nginx conf is rendered with Python `str.replace`.
- Earnie release: [2.5.3-alpha.6](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.3-alpha.6)

## 2.5.3-alpha.5

- **Ingress fix:** nginx on `:8501` re-attaches Supervisor `ingress_entry` and proxies to Streamlit on `:8502` with `baseUrlPath` (native Streamlit-only path caused "Not found" for Ingress and bare host:8501).
- Earnie release: [2.5.3-alpha.5](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.3-alpha.5)

## 2.5.3-alpha.4

- **Ingress:** `ingress: true` / `ingress_port: 8501` — primary UI via HA sidebar / OPEN WEB UI (no `homeassistant.local:8501` lookup). Streamlit `baseUrlPath` from Supervisor `ingress_entry`.
- **Options → config.json:** fresh install seeds `ehal.backend=ha`; `streamlit_port` / `ehal_loxone_http_port` merge into `config.json` each start.
- Host port `8501` remains optional for advanced/direct LAN access.
- Earnie release: [2.5.3-alpha.4](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.3-alpha.4)

## 2.5.3-alpha.3

- Community **pre-release** of the **2.5.3** line (follow-up to `2.5.3-alpha.2`). Focus: Home Assistant add-on Phase 1 installation blockers (Supervisor HA discovery/auth).
- Earnie release: [2.5.3-alpha.3](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.3-alpha.3)

## 2.5.3-alpha.2

- Community **pre-release** of the **2.5.3** line (follow-up to `2.5.3-alpha.1`). Focus: EV EHAL binding safety, EHAL-Com mapping UX, and SonarCloud leak-period remediations.
- Earnie release: [2.5.3-alpha.2](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.3-alpha.2)

## 2.5.3-alpha.1

- Pins Earnie `2.5.3-alpha.1` (`ghcr.io/jochentcc/earnie-energy:2.5.3-alpha.1`).
- Earnie release: [2.5.3-alpha.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.3-alpha.1)

## 2.5.2

- Official **PATCH** after **2.5.1**. Focus: Analyse period navigation and Chart 1 Ist↔SoC consistency.
- Earnie release: [2.5.2](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.2)

## 2.5.1

- Official **PATCH** after **2.5.0**. Focus: live telemetry robustness, Chart 1 / SoC consistency, and Loxone auth recovery.
- Earnie release: [2.5.1](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.1)

## 2.5.0

- Official **2.5.0** after the community alpha line (`2.5.0-alpha.*`). Focus: **15‑minute MILP horizon**, tariff settlement fidelity, Hauskonfigurator / Smarthome-Backend UX, and release hardening.
- Earnie release: [2.5.0](https://github.com/JochenTCC/Earnie/releases/tag/v2.5.0)

## 0.1.0

- Erste Version (MVP): Add-on-Wrapper um `ghcr.io/jochentcc/earnie-energy`, dateibasierte Konfiguration unter `/data/earnie_env`, optionales Options-Mapping für Loxone-Zugangsdaten, Streamlit-Port, UI-Modi, Auto-Start und Zeitzone.
- Kein Ingress, keine Add-on-Options-UI-Erzeugung von `config.json`, keine MQTT-Discovery (siehe Roadmap in der Entwicklungsplan-Doku).
- Ab dem nächsten automatischen Release: Add-on-Version = Earnie-App-Version (kein separates SemVer mehr).
