# Loxone-Anbindung

Earnie kommuniziert mit dem Loxone Miniserver über **HTTP**:

- **Telemetrie:** Der Miniserver schickt Messwerte per Virtual Output (VO) in die Push-Inbox von Earnie.
- **Sollwerte und Freigaben:** Earnie legt sie in `status.json` ab. Der Miniserver liest sie per Virtual Input (VI) und fragt etwa alle 10 s ab.

Die eigentliche Schaltlogik (Wechselrichter, Wallbox, Pool, …) ist in Loxone implementiert und liegt damit außerhalb von Earnie.

Für andere Hubs (HA + evcc, OpenEMS) gilt: [Smarthome-Backend wählen](smarthome-backend-wahl.md).

Die **Einrichtung** beschreibt [Loxone-Signale und Vorlagen](../referenz/loxone-signals.md) (auf Englisch):

- **Zähler:** Zähler am EFM anlegen.
- **Vorlagen:** Virtual-In/Out-Vorlagen auf EHAL-Com aus der Signalliste exportieren und in Loxone Config einspielen. Earnie erzeugt sie passend zur aktuellen Konfiguration.
- **Rückfallebene und Import:** Verhalten bei ausgefallenem Earnie und Import der Struktur.

Beim Export aus der Signalliste stehen Adresse, Port und Push-Token schon in den Vorlagen; sie lassen sich ohne Nacharbeit importieren. Das Feld **Push-Token** ist mit `EARNIE_PUSH_TOKEN` vorbelegt, wenn der Token gesetzt ist. Für Loxone muss der Token aus mindestens 8 Zeichen bestehen und darf nur Buchstaben ohne Umlaute, Ziffern, `_` und `-` enthalten; bei jedem anderen Token stoppt der Export mit einer Meldung ([Token erzeugen](../referenz/loxone-signals.md#5-earnie-address-and-push-token), auf Englisch). Ist ein Pflichtsignal nicht aktiviert, bricht der Export „nur aktivierte“ mit einer Meldung ab, statt die Vorlage ohne das Signal zu erzeugen; dann Haus und Komponenten im Hauskonfigurator speichern oder den [Migrations-Assistenten](betrieb.md#update-und-migration) ausführen.

## Rückfallebene bei ausgefallenem Earnie

Virtual Inputs halten den letzten Wert. Fällt Earnie aus, bleiben dessen Sollwerte deshalb stehen, auch ein Zwangsladen oder eine Entladesperre. Die Vorlagen enthalten keine Logik; die Rückfallebene wird in Loxone Config gebaut. Empfehlung:

- **Auslöser:** Der Virtual Input `heartbeat_earnie` (Unix-Zeit) ändert sich länger als etwa 30 s nicht (2–3 × Abfragezeit).
- **Batterie:** Modus `0` (Automatik), Sollleistung ignorieren, Lade- und Entladegrenze auf das Gerätemaximum.
- **Wechselrichter:** AC-Limit auf die Nennleistung, sonst bleibt eine Abregelung bestehen.
- **Quellenwahl** der Powerstation: `0` (Netz).
- **Wärmepumpe:** SG-Ready `2` (Normalbetrieb), Speicher-Ladeziel `0`, Raum-Offset `0`, Freigabe meist `1`.
- **Heizstab, Pool-Heizung:** Freigabe `0`.
- **E-Auto:** je nach Anlage, z. B. der eigene PV- oder Standardmodus der Wallbox.
- **Min-SoC und Ziel-SoC:** unverändert lassen.

Unter Home Assistant setzt der Watchdog des YAML-Pakets Batteriemodus, Quellenwahl, SG-Ready, Ladeziel und Raum-Offset genauso; Grenzen, EV-Modus und Freigaben nur mit einem eingetragenen Fail-safe-Wert ([Home Assistant + evcc](ha-evcc.md#modi-und-schalter)). Die Schritte stehen in [Loxone-Signale, Abschnitt 7](../referenz/loxone-signals.md#earnie-dead-fallback-in-loxone-config) (auf Englisch).

## Zugangsdaten (`config/.env`)

| Variable      | Bedeutung                                                                                              |
| ------------- | ------------------------------------------------------------------------------------------------------ |
| `LOXONE_IP`   | IP-Adresse des Miniservers; optional mit HTTP-Port (`192.168.178.1:85`, Standard ohne Angabe: Port 80) |
| `LOXONE_USER` | Benutzername (HTTP Basic Auth)                                                                         |
| `LOXONE_PASS` | Passwort                                                                                               |

Earnie braucht die Zugangsdaten für den Loxone-Import (`LoxAPP3.json`), die Presence-Probe auf EHAL-Com und das Prüfskript `verify_loxone_setup`. Der Optimierer-Dienst plant und schreibt auch ohne sie, weil Telemetrie und Sollwerte nur über VO-Push und `status.json` laufen.

Im Produktivbetrieb (Docker) legt der Container-Start (Entrypoint) eine fehlende `config/.env` aus der Vorlage an. Die Werte werden danach unter **Smarthome-Backend → Anbindung** eingetragen oder direkt in der Datei gesetzt. Lokal ohne Container: [.env.example](../../.env.example) nach `earnie_env/config/.env` kopieren, sofern die Datei noch fehlt.

Lehnt der Miniserver die Zugangsdaten ab (HTTP **401** oder **403**), zeigt die Web-Oberfläche einen Fehlerhinweis. Betroffen sind nur Loxone-Import und Presence-Probe; der Optimierer-Dienst läuft weiter. Abhilfe: IP, Benutzer und Passwort unter **Smarthome-Backend → Anbindung** korrigieren und die Merker erneut testen.

## HTTP-Schnittstelle

- **Lesen (Live):** Loxone schickt Messwerte per Virtual Output an Earnie. Dazu ruft der Miniserver `GET /ehal/telemetry/<EHAL-ID>/<v>` auf dem Port des Optimierer-Dienstes auf (typisch **8541**).
- **Schreiben (Loud):** Sollwerte erscheinen in `status.json` unter qualifizierten EHAL-IDs. Der Miniserver liest sie per Virtual Input.
- **Import / Struktur:** `GET http://{LOXONE_IP}/data/LoxAPP3.json` liefert die sichtbaren Control-Namen. Earnie nutzt sie für den Loxone-Import (Greenfield inkl. EFM-Zähler) und für die Presence-Probe auf EHAL-Com. Live-Telemetrie und Sollwerte laufen nicht über diese Datei.

Aktivierte Signale stehen als Schlüssel in `plant.ehal_bindings` und `consumers[].ehal_bindings` (Hausprofil) sowie in `batteries[]`, `inverters[]`, `wallboxes[]` und `pv_systems[].ehal_bindings` (`components.json`). Die Werte zu den Schlüsseln bleiben leer, der Schlüssel dient nur als Aktivierungsflag. Die verbindliche Signalliste und den Match-Status zeigt die Seite **EHAL-Com → Signalliste**. Details: [Loxone-Signale](../referenz/loxone-signals.md) (auf Englisch).

## Was Earnie liest

| Bereich              | Konfiguration                                | Zweck                                             |
| -------------------- | -------------------------------------------- | ------------------------------------------------- |
| Anlage (Plant)       | `plant.ehal_bindings`                        | Netzleistung, Außentemperatur, Abwesenheit        |
| Wechselrichter       | `inverters[].ehal_bindings` (`inv.{id}.*`)   | PV-Leistung je Wechselrichter, AC-Leistung        |
| PV-Felder (optional) | `pv_systems[].ehal_bindings` (`pv.{id}.*`)   | PV-Leistung je PV-Feld                            |
| Speicher (ESS)       | `batteries[].ehal_bindings` (`ess.{slug}.*`) | SOC, ESS-Leistung, Grenzen und Sollwerte          |
| Steuer-Rückmeldung   | dieselben Soll-/Ist-Bindings (Live-Lesen)    | Prüfen, ob Schreiben ankommt                      |
| Flexible Verbraucher | `consumers[].ehal_bindings`                  | Live-Leistung / Freigaben für `cons_data`         |
| E-Auto-Status        | EVCS-Felder in `ehal_bindings` / Ladeplan    | Anschluss, Rest-SOC, Fertig-um, max. Ladeleistung |

Earnie leitet die PV-Leistung der Anlage aus den netzgekoppelten Wechselrichtern ab: Σ(`inv.{id}.sens_inv_power_pv` · Wirkungsgrad), Merker `Earnie_PV_Leistung`. Jeder Wechselrichter mit angeschlossenen PV-Feldern braucht dieses Signal (siehe [Batterie & PV](../konfiguration/batterie-pv.md)). Die PV-Energie je Intervall ergibt sich aus dem Integral über diese abgeleitete Leistung.

## Was Earnie schreibt

| Signal                              | Konfiguration                                                     | Wirkung (Schnittstelle)                                                                                                                             |
| ----------------------------------- | ----------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| ESS-Sollleistung                    | `batteries[].ehal_bindings.set_ess_active_power` (`ess.{slug}.*`) | kW; `+` = Entladung, `−` = Ladung; bei Automatik weglassen / 0                                                                                      |
| Ladegrenze                          | `batteries[].ehal_bindings.set_ess_charge_power_limit`            | kW; echte max. Ladeleistung                                                                                                                         |
| Entladegrenze                       | `batteries[].ehal_bindings.set_ess_discharge_power_limit`         | kW; echte max. Entladeleistung                                                                                                                      |
| Steuerbefehl / ESS-Modus            | `batteries[].ehal_bindings.set_ess_mode`                          | **Pflicht bei `control: full`**, Earnie schreibt ihn bei jedem Zyklus: `0` = Automatik (Sollleistung ignorieren), `1` = Zwangsladen/Entladesperre, `2` = Zwangs-Entladen (nur Batterie) |
| Ziel-SoC (optional)                 | `batteries[].ehal_bindings.set_ess_target_soc`                    | %; bei Entladesperre der Ist-SoC, bei Zwangsladen/-entladen der geplante SoC am Slot-Ende plus Puffer (1 % + ¼ der geplanten SoC-Änderung des Slots, Richtung Lade-/Entladeziel, begrenzt auf SoC-Min/-Max), in Automatik 99. Ein Huawei beendet den Zwangsbetrieb bei diesem SoC und meldet den SoC nur in ganzen Prozent; ohne Puffer endet der Slot zu früh |
| Min-SoC (optional)                  | `batteries[].ehal_bindings.set_ess_min_soc`                       | %, eine Nachkommastelle; Mindest-SoC (Entladeschluss) des Geräts, z. B. Huawei-Register 47082. Hält die virtuelle Reserve (siehe [Min-SoC des Geräts](#min-soc-des-geräts-set_ess_min_soc)); ändert sich nur wenige Male am Tag |
| Einspeisegrenze (outbound)          | `plant.ehal_bindings.set_grid_export_power_limit`                 | kW, Betrag ≥ 0; harte Obergrenze für die Netz-Einspeisung; `0` = keine Einspeisung; Wert ohne Begrenzung: siehe [Einspeisegrenze](../konfiguration/batterie-pv.md#einspeisegrenze) |
| Einspeisegrenze (inbound, optional) | `plant.ehal_bindings.get_grid_export_power_limit`                 | kW; variable Grenze vom Netz/HEMS an Earnie                                                                                                         |
| Verbraucher-Freigabe                | `consumers[].ehal_bindings` (Flex enable)                         | `0` = gesperrt, `1` = Freigabe (Pool, Wärmepumpe, Filter)                                                                                        |
| E-Auto Sollstrom                    | `ehal_bindings.set_evcs_max_current`                              | Ziel-Ladestrom / -leistung                                                                                                                          |
| E-Auto PV-Follow                    | `ehal_bindings` / `set_evcs_mode`                                 | `0`/`1` bzw. Modus                                                                                                                                  |

### Batteriesteuerung

- **Zwangsladen und -entladen:** Beides läuft über `set_ess_active_power`. Lade- und Entladegrenze sind echte Obergrenzen.
- **Automatik:** Virtual-In-Werte sind **sticky**, der letzte Wert bleibt am Miniserver stehen. Automatik bedeutet deshalb `set_ess_mode = 0`; eine weggelassene Sollleistung reicht dafür nicht. Loxone Config muss `Steuerbefehl = 0` als Freigabe bzw. Automatik behandeln, auch wenn der Virtual Input für `set_ess_active_power` (im optionalen Namenskatalog `Earnie_Batterie_Sollleistung`) noch einen alten Wert hält.
- **Pro Speicher:** Die ESS-Bindings liegen je Speicher entity-scoped unter `ess.{slug}.*` in `batteries[].ehal_bindings`. Der Steuerbefehl (`set_ess_mode`) gilt pro Batterie und signalisiert keine Einspeisebegrenzung.
- **Steuerbefehl als Pflichtsignal:** Bei einem Speicher mit `control: full` ist `ess.{slug}.set_ess_mode` ein Pflichtsignal. Der Hauskonfigurator aktiviert es beim Speichern, die Signalliste zeigt es als Pflicht, und die exportierte Virtual-In-Vorlage enthält es. Fehlt es in einer bestehenden Konfiguration, ergänzt es der [Migrations-Assistent](betrieb.md#update-und-migration); danach die Virtual-In-Vorlage neu exportieren und den Virtual Input in Loxone Config anlegen.
- **`status.json` ohne Steuerbefehl:** Ist bei keinem Speicher ein Steuerbefehl gemappt, enthält `status.json` keinen Schlüssel `set_ess_mode`. Ein Virtual Input dafür meldet dann keinen Wert, statt eine Automatik vorzutäuschen.

### Min-SoC des Geräts (`set_ess_min_soc`)

Mit diesem optionalen Signal hält der Wechselrichter die virtuelle Reserve selbst: Earnie schreibt den Floor der Reserve als Mindest-SoC (Entladeschluss) ins Gerät, statt die Reserve mit Entladesperre zu halten. Am eigenen Mindest-SoC geht ein Huawei in den Ruhezustand und braucht weniger Energie; in der Entladesperre bleibt er wach und nimmt laufend Energie aus der Batterie. Wie Earnie den Wert bildet, steht unter [Batterie & PV](../konfiguration/batterie-pv.md#reserve-über-den-min-soc-des-geräts).

Einrichtung in Loxone Config (Huawei SUN2000 mit LUNA2000, Modbus):

- Den Virtual Input `ess.<slug>.set_ess_min_soc` (Namensvorschlag `Earnie_Min_SOC`, Wert in %) auf einen Modbus-Aktor für das Register **47082** „Discharging cutoff SOC“ legen (U16, Faktor 10, also 12,4 % → 124).
- Der Aktor darf **nur bei einer Änderung** schreiben, nie zyklisch. Das Gerät speichert den Wert dauerhaft (Flash). Earnie ändert ihn höchstens `plant.ess_min_soc_max_writes_per_day` Mal am Tag (Standard 6) und zählt dabei nur seine eigenen Änderungen, nicht die Schreibvorgänge des Miniservers.
- Optional `get_ess_soc_min` auf dasselbe Register legen. Earnie plant dann mit dem Wert, den das Gerät meldet: Solange der Wechselrichter einen neuen Wert noch nicht übernommen hat, hält Earnie den Rest der Reserve mit Entladesperre. Weicht der gemeldete Wert 20 Minuten nach dem Schreiben noch mehr als 0,1 % ab, steht eine Warnung im Log (z. B. wenn das Gerät den Wert nicht annimmt oder ein Schreibvorgang verloren ging). Ohne dieses Signal prüft Earnie nicht, ob der Wert angekommen ist.
- Da der Aktor nur bei einer Änderung schreibt, holt niemand einen verlorenen Schreibvorgang nach; Earnie sendet denselben Wert nicht erneut. Empfehlung: In Loxone Config den Sollwert mit dem gelesenen Register vergleichen und bei einer Abweichung, die länger als etwa 15 Minuten besteht, den Wert einmal erneut schreiben (höchstens ein- bis zweimal pro Wert, wegen des Flash-Speichers).
- Den zulässigen Bereich des Geräts beachten: Einen Floor außerhalb des Bereichs, den der Wechselrichter für den Entladeschluss erlaubt, weist das Gerät ab; das zeigt nur die Kontrolle über `get_ess_soc_min`.
- Wird das Signal entfernt, hält Earnie die Reserve ab dem nächsten Lauf mit Entladesperre. Der zuletzt geschriebene Wert bleibt im Gerät; ihn in der Hersteller-App auf den gewünschten Entladeschluss stellen.

Unter Home Assistant gilt dasselbe für eine `number`-Entität auf dem Register (Modbus-Integration, Einheit `%`, Schrittweite 0,1). Das generierte HA-Paket schreibt den Wert nur, wenn Earnie einen neuen Wert veröffentlicht, und auch dann nur bei einer Abweichung von der Entität. Nach einem Neustart von Earnie oder Home Assistant oder einem Ausfall der Verbindung zu `status.json` kann der Status-Sensor den Wert neu melden; rundet die Entität den Wert oder nimmt sie ihn nicht an, schreibt das Paket deshalb höchstens einmal pro Neustart oder Ausfall erneut, ohne dass Earnie das zählt; als Fail-safe-Wert ist das Signal nicht wählbar, weil der letzte Wert im Gerät die Reserve weiter hält. OpenEMS hat für das Signal keinen Kanal.

### Einspeisegrenze in Loxone Config

In Loxone Config wird `set_grid_export_power_limit` als Abregelung (Curtailment) des Wechselrichters umgesetzt, am einfachsten als `MIN(Limit; WR-Nennleistung)`. Der Wert `0` bedeutet Einspeisesperre. Wie Earnie die wirksame Grenze und den Wert ohne Begrenzung berechnet, steht unter [Einspeisegrenze](../konfiguration/batterie-pv.md#einspeisegrenze).

### Vorzeichenkonvention (verbindlich)

Alle Leistungen, die *ins Haus* fließen, sind positiv. Ohne Wechselrichterverluste gilt:

```
P_cons = P_PV + P_Grid + P_Bat
```

| Größe    | EHAL-Feld (Wire-ID)                 | `+`       | `−`         |
| -------- | ----------------------------------- | --------- | ----------- |
| `P_PV`   | abgeleitet aus `inv.{id}.sens_inv_power_pv` | Erzeugung | – (≥ 0)     |
| `P_Grid` | `grid.meter.sens_grid_power_active` | Bezug     | Einspeisung |
| `P_Bat`  | `ess.{id}.sens_ess_power`           | Entladen  | Laden       |
| `P_cons` | `sens_power_consumers`              | Verbrauch | – (≥ 0)     |

Die Werte kommen per Virtual Output unter der qualifizierten EHAL-ID in Earnie an (Vorlagen `VO_Earnie_*`, siehe [Loxone-Signale](../referenz/loxone-signals.md) (auf Englisch)). Namen wie `Earnie_Netzleistung` sind nur ein optionaler Namenskatalog.

Earnie speichert den Push zunächst unverändert. Erst beim Lesen rechnet Earnie den Hub-Wert in den EHAL-Wert um. Grundlage sind die `loxone`-Blöcke in den Rollen (`share/ehal/roles/*.json`) mit `factor` (z. B. kW → W) und `sign`. Die Vorzeichenkonvention oben gilt für den EHAL-Wert nach dieser Umrechnung.

Manche Geräte liefern entgegengesetzte Vorzeichen, z. B. Huawei-Register 37113 (Netz, `+` = Einspeisung) und 37765 (Batterie, `+` = Laden). Für solche Werte gibt es zwei Wege:

- **In Loxone Config:** Das Vorzeichen so drehen, dass der VO den von der Rolle erwarteten Hub-Wert liefert.
- **In der Rolle:** Ein passendes `sign` setzen (Standard für Loxone-Leistungen: `sign: 1`).

Historische Verbrauchsdaten kommen über CSV-Upload, Energiemonitor bzw. `cons_data`.

## Verbindung prüfen

```powershell
# Lesen aller konfigurierten IOs
python -m scripts.verify_loxone_setup
```

Das Skript liest nur die Push-Inbox (Werte, die der Miniserver per Virtual Output an Earnie schickt). Jede Prüfung meldet `[OK]`, `[WARNUNG]` oder `[FEHLER]` mit EHAL-ID und Detailtext. Typische Meldungen:

- `[WARNUNG]` „Kein frischer Push-Inbox-Wert“: Das Signal ist aktiviert, aber vom Miniserver ist noch nichts angekommen. Prüfen Sie den VO-Export aus der Signalliste (Hinweis „Signalliste → Export“) und ob der Virtual Output sendet.
- `[FEHLER]` „Kein Push-Inbox-Wert (kein Mapping …)“: Für das Signal gibt es kein gültiges Mapping.
- `[FEHLER]` „IO-Name fehlt“: In der Konfiguration ist für das Signal kein Name eingetragen.

Warnungen lassen das Gesamtergebnis grün. Die Schreibrichtung (`status.json`, Abruf durch die Virtual Inputs) prüft das Skript nicht. Dafür dient der Schreibtest auf **EHAL-Com**.

Alternativ lässt sich die Verbindung in der Web-Oberfläche prüfen, auf der Seite **Smarthome-Backend** im Bereich Anbindung.

## Datenfluss (Überblick)

```
Loxone Miniserver                    Earnie
─────────────────                    ────────────────
Telemetrie (VO push / Inbox)  ──►   main.py liest
E-Auto-Status, Flex-Leistung  ──►   Optimierung
                                     │
Virtuelle Eingänge (VI)       ◄──   status.json (push-only)
  poll ~10 s, qualified Checks ◄──   Freigaben / ESS / EV-Soll
```

Der Optimierer-Dienst (`main.py`) betreibt den HTTP-Empfänger auf Port 8541, schreibt `status.json` und pflegt die Push-Inbox.

Die Web-Oberfläche (Streamlit) liest Live-Werte für die Anzeige (Sankey, SOC) aus diesen Dateien bzw. aus dem letzten Durchlauf. Im Normalbetrieb steuert sie den Miniserver nicht. Ausnahmen sind Verbindungsprüfung, Loxone-Import und Diagnosen auf **Smarthome-Backend** und **EHAL-Com**; diese Funktionen sprechen den Miniserver direkt an. Mehr zum Schreibpfad: [EHAL-Com – Write push-only](../ui/ehal-com.md#write-push-only).
