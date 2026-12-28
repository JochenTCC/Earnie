# Smarthome-Backend wählen

Earnie spricht die Anlage über den **EHAL** (Earnie Hardware Access Layer) an. Die Optimierung bleibt dabei immer dieselbe. Beim Wechsel ändern sich nur drei Dinge: das **Smarthome-Backend** (`ehal.backend`), die zugehörigen Zugangsdaten und die Feld-Mappings.

Wie Earnie Backends erkennt und wie die Auswahl funktioniert, beschreibt die Seite [Smarthome-Backend](../ui/smarthome-backend.md). Den Überblick und die Live-Diagnose danach liefert [EHAL-Com](../ui/ehal-com.md).

## Welches Backend passt?

| Backend                   | `ehal.backend`       | Typischer Einsatz                                              | Detail                                  |
| ------------------------- | -------------------- | -------------------------------------------------------------- | --------------------------------------- |
| **Loxone** (Standard)     | `loxone` (oder leer) | Bestehende Loxone-Anlage; Produktivbetrieb über Loxone-EHAL    | [Loxone-Anbindung](loxone-anbindung.md) |
| **Home Assistant + evcc** | `ha`                 | Breites Geräteangebot im DACH-Raum; neues oder bestehendes HA  | [Home Assistant + evcc](ha-evcc.md)     |
| **MQTT**                  | `mqtt`               | Beliebiges Smarthome mit MQTT-Broker; der Rückfall bei einem Ausfall ist im Smarthome einzurichten | [MQTT-Broker](mqtt-broker.md)           |
| **OpenEMS**               | `openems`            | Lab- bzw. Industrie-Prototyp, kein Standard für Privathaushalte | [OpenEMS-Lab](openems-lab.md)           |

Für neue Setups ohne bestehende Loxone-Anlage lautet die offizielle Empfehlung für den DACH-Raum **HA + evcc**. OpenEMS bleibt ein dokumentierter Validierungspfad.

## Umschalten

### Über die Oberfläche (empfohlen)

1. In der Oberfläche die Seite **Daemon Control → Smarthome-Backend** öffnen.
2. Das Backend wählen. Dafür gibt es zwei Wege:
   - **Automatische Suche:** per mDNS/SSDP; findet sie nichts, optional erweiterte Suche mit OpenEMS-Portscan.
   - **Manuelle Auswahl:** Loxone, Home Assistant, OpenEMS oder MQTT. Einen MQTT-Broker findet die Suche nicht.
3. Bei Loxone, OpenEMS und MQTT die Zugangsdaten speichern, bei Home Assistant die Auswahl mit **Speichern** bestätigen (keine Zugangsdaten nötig). Danach folgt die Anbindung auf **EHAL-Com** über die **Signalliste**:
   - **Home Assistant:** Signale aktivieren und das **YAML-Paket** herunterladen; die echten Entities trägt man in Home Assistant ein (siehe [Home Assistant + evcc](ha-evcc.md#entity-mapping-human-in-the-loop)).
   - **Loxone:** Signale aktivieren und die Vorlagen für Virtual Inputs/Outputs exportieren.
   - **MQTT:** Signale aktivieren, den Topic-Vertrag herunterladen, Messwerte im Smarthome unter den vorgegebenen Topics senden, Sollwerte übernehmen und den Rückfall einrichten (siehe [MQTT-Broker](mqtt-broker.md#einrichtung)).

Die Auswahl schreibt `ehal.backend` und `adapter_id` in `config.json` und leert dabei den Adapter-Cache.

### Manuell in `config.json` / `.env`

Für Home Assistant und OpenEMS liegen passende Snippets unter `share/config/`:

- **HA:** [ehal.ha.snippet.json](../../share/config/ehal.ha.snippet.json) enthält `ehal.backend`, `adapter_id` sowie die optionalen Feldlisten `ha.sign` und `ha.boolean_invert`.
- **OpenEMS:** [ehal.openems.snippet.json](../../share/config/ehal.openems.snippet.json).

Die Zugangsdaten für Loxone liegen in `earnie_env/config/.env`: `LOXONE_IP` / `LOXONE_USER` / `LOXONE_PASS`. Bei MQTT stehen dort `EARNIE_MQTT_USER` / `EARNIE_MQTT_PASSWORD`, die Adresse des Brokers steht unter `ehal.mqtt` in `config.json` ([Einstellungen](mqtt-broker.md#einstellungen)).

`plant.ehal_bindings` / `consumers[].ehal_bindings` (Hausprofil) und `batteries[]` / `inverters[]` / `pv_systems[]` / `wallboxes[].ehal_bindings` (`components.json`) enthalten bei Loxone, Home Assistant und MQTT nur Aktivierungsschlüssel ohne Wert; bei OpenEMS steht im Binding der Kanal (`Komponente/Kanal`). Merker- bzw. Entity-Namen stehen in den Loxone-Vorlagen bzw. im HA-YAML-Paket. Details: [Loxone-Signale](../referenz/loxone-signals.md) (auf Englisch), [Home Assistant + evcc](ha-evcc.md).

> **Hinweis:** Nach jedem Wechsel die Verbindung auf **EHAL-Com** prüfen (Live-Lesen bzw. Verbindungstest), bevor der Silent-Modus ausgeschaltet wird.

## Was bleibt gleich, was wird neu zugeordnet?

Beim Wechsel bleibt alles Übrige unverändert. Optimierung (MILP), Charts, die Betriebsmodi Silent / Loud und die Hausprofil-Szenarien funktionieren ohne Umbau weiter.

Neu zugeordnet werden je Backend folgende Mappings:

| Backend | Mapping                                                              |
| ------- | -------------------------------------------------------------------- |
| Loxone  | Merker ↔ EHAL-Felder (`plant` / `batteries[]` / `consumers[].ehal_bindings`; Merker-Namen aus den VI/VO-Vorlagen der Signalliste auf EHAL-Com) |
| HA      | Aktivierte Signale ↔ HA-Entities im YAML-Paket (`ehal_bindings` nur als Aktivierungsschlüssel; optional `sign` / `boolean_invert` in `ehal.ha`) |
| MQTT    | Aktivierte Signale ↔ Topics `<Präfix>/telemetry/<EHAL-ID>` (lesen) und `<Präfix>/set/<EHAL-ID>` (schreiben) im Smarthome |
| OpenEMS | REST-Komponenten (`ess0` u. a. in `ehal.openems`; je Wallbox die EVCS-Komponente im Binding `set_evcs_max_current`, z.B. `evcs0/SetChargePowerLimit`) |

## Weiterlesen

- [Smarthome-Backend](../ui/smarthome-backend.md) – Erkennung und Auswahl
- [EHAL-Com](../ui/ehal-com.md) – Signalliste, Live-Lesen und -Schreiben
- [Loxone-Anbindung](loxone-anbindung.md)
- [Home Assistant + evcc](ha-evcc.md)
- [MQTT-Broker](mqtt-broker.md)
- [EHAL-Referenz](../referenz/ehal.md) (Entwickler-Doku auf Englisch)
