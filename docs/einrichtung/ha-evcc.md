# Home Assistant + evcc

Earnie nutzt Home Assistant als Geräteanbindung (Southbound): Home Assistant liest Zähler, Wechselrichter, Batterie und Wallbox aus und setzt die Sollwerte von Earnie um. **evcc** kann dabei als Sidecar unter Home Assistant laufen und liefert typische Entities für Wallbox, Zähler und Wechselrichter.

Den Datenaustausch übernimmt das **Push-Verfahren**: Home Assistant schickt Messwerte an Earnie und holt Sollwerte über `status.json` ab. Welche Entity zu welchem Signal gehört, steht in einem **YAML-Paket**, das Earnie erzeugt und das in Home Assistant eingebunden wird.

Den Vergleich mit anderen Smarthome-Backends beschreibt [Smarthome-Backend wählen](smarthome-backend-wahl.md).

## Ausgangslagen

Die Einrichtung ist in beiden Fällen dieselbe. Unterschiedlich ist nur, woher die Entities kommen:

- **Neues Setup:** Home Assistant und evcc werden zusammen mit Earnie aufgesetzt, typisch für Anlagen mit dynamischem Tarif, Wallbox, PV und Zähler. evcc bindet Wallbox und Zähler an, Home Assistant reicht die Entities an Earnie weiter. Das ist die Empfehlung für neue Setups im DACH-Raum.
- **Bestehendes Home Assistant:** Die Geräte sind bereits in Home Assistant eingebunden. Earnie nutzt die vorhandenen Entities; evcc lässt sich bei Bedarf ergänzen.

Wo Earnie läuft, ist davon unabhängig: als [Home-Assistant-Add-on](homeassistant-addon.md) oder separat, z. B. per Docker Compose ([Container](container.md)).

## Voraussetzungen

- **Port `8541`:** Der Daemon-Port für das Push-Verfahren muss von Home Assistant aus erreichbar sein (`system.ehal_http_port`, Standard `8541`). Läuft Earnie außerhalb von Home Assistant, braucht Home Assistant dafür die Host-IP bzw. den Container-Namen von Earnie.
- **Push-Token:** `EARNIE_PUSH_TOKEN` (Alias `EARNIE_PILOT_PUSH_TOKEN`) ist optional. Ist der Token gesetzt, muss er bei jedem Push mitgeschickt werden; ohne gesetztes Token akzeptiert Earnie Telemetrie ohne Authentifizierung (offenes LAN). Sonderzeichen wie `+` oder `&` sind erlaubt, wenn der Token beim Export des YAML-Pakets im Feld **Push-Token** steht; das Paket enthält ihn dann in kodierter Form.

<a id="entity-mapping-human-in-the-loop"></a>

## Einrichtung

Die Komponenten tragen unter `ehal_bindings` nur **Aktivierungsschlüssel** ohne Wert: `plant.ehal_bindings` und `consumers[].ehal_bindings` (in `house_profiles.json`) sowie `batteries[].ehal_bindings`, `inverters[].ehal_bindings`, `pv_systems[].ehal_bindings` und `wallboxes[].ehal_bindings` (in `components.json`). Die Zuordnung zu echten Entities steht im YAML-Paket in Home Assistant.

1. Auf **Daemon Control → Smarthome-Backend** das Backend **Home Assistant** wählen. Die Seite setzt `ehal.backend=ha`. Alternativ `ehal.backend` aus dem Snippet [`share/config/ehal.ha.snippet.json`](../../share/config/ehal.ha.snippet.json) übernehmen.
2. Haus und Komponenten im **Hauskonfigurator** speichern. Earnie aktiviert dabei die Pflichtsignale als leere Schlüssel in `ehal_bindings`. Für jede netzgekoppelte Hausbatterie gehört dazu auch die **Batterieleistung** (`ess.<id>.sens_ess_power`): Earnie leitet daraus die Anlagen-Batterieleistung ab. Fehlt sie bei einer Batterie des Ist-Szenarios, bricht Live-Lesen ab. Fehlt das Signal in einer Konfiguration, ergänzt es der [Migrations-Assistent](betrieb.md#update-und-migration); danach das YAML-Paket neu herunterladen und den Platzhalter `ENTITY_ess_<id>_sens_ess_power` belegen.
3. Auf **Daemon Control → EHAL-Com** die **Signalliste** prüfen. Die Liste zeigt den Signalvertrag: Pflicht, optional, aktiviert und Match-Status. Optionale Signale lassen sich dort zu- und abschalten.
4. Unter **HA Push-Carrier** das **YAML-Paket** herunterladen. Es enthält `ENTITY_*`-Platzhalter, den periodischen Push, den Heartbeat und den Abruf von `status.json`.
5. In Home Assistant unter **Entwicklerwerkzeuge → Zustände** die passenden `entity_id`s heraussuchen. Das Paket als Package einbinden und jeden `ENTITY_*`-Platzhalter durch die passende `entity_id` ersetzen (siehe [Mindestsignale](#mindestsignale)). Der Push läuft periodisch (Standard 10 s), nicht nur bei Wertänderung.
6. Auf EHAL-Com mit **Live-Lesen** und **Live-Schreiben** prüfen, dass Werte ankommen und Sollwerte abgerufen werden. Die Einrichtung ist abgeschlossen, wenn die Signalliste die Pflichtsignale als aktiviert meldet und der Live-Betrieb ohne die Warnung „Optimierung wartet auf den EHAL-SoC …“ in `earnie.log` läuft.

Die Werte im Push sind bereits in EHAL-Einheiten (z. B. W, kWh, %). Die Umrechnung aus den HA-Einheiten übernimmt das YAML-Paket.

**Watchdog bei Ausfall von Earnie:** Ein Zwangs-Sollwert für die Batterieleistung (`set_ess_active_power`) bleibt in Home Assistant stehen, wenn Earnie ausfällt. Das Paket enthält deshalb die Automation `earnie_watchdog_release_force`: Ist `status.json` länger als 300 s nicht erreichbar (der Sensor `sensor.earnie_ehal_status` steht auf `unavailable` oder `unknown`), setzt sie die Batterieleistung auf 0 und gibt den Zwang damit frei. Bei `ha_ess_force` (Huawei) ruft sie stattdessen `huawei_solar.stop_forcible_charge` auf. Lade- und Entladegrenzen, EV-Strom, EV-Modus und Freigaben bleiben unverändert, solange kein Fail-safe-Wert für sie eingetragen ist. Batteriemodus und Quellenwahl setzt der Watchdog selbst (siehe [Modi und Schalter](#modi-und-schalter)). Sobald Earnie wieder antwortet, setzen die Sollwert-Automationen den Wert neu. Abschalten: die Automation im Paket löschen oder das Paket mit `python -m scripts.ha_carrier_yaml_gen --watchdog-s 0` erzeugen; die Zeit lässt sich mit `--watchdog-s <Sekunden>` ändern. Viele Wechselrichter haben zusätzlich einen eigenen Timeout für Zwangsladen. Bei Huawei (`ha_ess_force`) ist das `duration_min`: Das Paket erneuert einen laufenden Zwang spätestens nach der halben Dauer und nach einem Neustart von Home Assistant. Fehlt der Wert von Earnie kurz, läuft der Zwang bis zum Ende seiner Dauer oder bis zum Watchdog weiter. In `config.json` stehen unter `ehal.ha` nur die optionalen Einstellungen `sign` und `boolean_invert`.

**Fail-safe-Werte:** Eine Entladesperre (`set_ess_discharge_power_limit` = 0) bleibt ohne Fail-safe-Wert aktiv, solange Earnie ausgefallen ist, und die Batterie bleibt gesperrt. Unter **HA Push-Carrier** lässt sich deshalb für jedes geschriebene Signal mit Einheit (Leistung, Strom) ein Wert eintragen, zum Beispiel Entladegrenze = maximale Entladeleistung. Für den EV-Modus und die Freigaben wird ein Zustand ausgewählt. Was sicher ist, hängt vom Gerät ab; Earnie prüft die Werte nicht gegen das Gerät.

- Die Werte stehen in `house_profiles.json` unter `plant.ha_fail_safe_values`: Leistung und Strom in EHAL-Einheiten (W, A), EV-Modus und Freigaben als Zahl des gewählten Zustands. Der Watchdog schreibt sie nach derselben Zeit; Leistung und Strom rechnet er in die Einheit der Entity um. Passt die Einheit nicht, überspringt er das Signal und schreibt eine Warnung ins HA-Log.
- Ein Signal ohne Wert bleibt, wie es ist. Das Paket enthält den Watchdog auch dann, wenn es kein `set_ess_active_power` gibt, sobald ein Wert eingetragen ist.
- Bei `set_ess_active_power` ersetzt der Wert die 0. Ein Wert ungleich 0 hält die Batterie im Zwang, bis Earnie wieder antwortet. Mit `ha_ess_force` lässt sich hier kein Wert eintragen.
- Für Modi und Schalter gelten eigene Regeln, siehe [Modi und Schalter](#modi-und-schalter).
- Sobald Earnie wieder antwortet, setzen die Sollwert-Automationen die Werte neu, die Earnie vorgibt. Ein Signal, für das Earnie gerade keinen Wert vorgibt, bleibt auf dem Fail-safe-Wert.
- **Ein schon importiertes Paket behält den alten Watchdog**, bis es neu heruntergeladen und in Home Assistant importiert ist. Das gilt auch nach jeder Änderung der Werte.
- Der Kopf des Pakets listet, was der Watchdog schreibt, und in der Zeile `Keep their last value …` alle Signale, die bei einem Ausfall auf ihrem letzten Wert bleiben.

<a id="modi-und-schalter"></a>

#### Modi und Schalter

Die Modi und Schalter laufen im Paket als Zahl (`number`-Entity oder `input_number`-Helfer). Nach einem Ausfall gilt:

| Signal | Fail-safe | Warum |
| --- | --- | --- |
| Batteriemodus `set_ess_mode` | fest, ohne Eingabe: `0` = Automatik | Der Wechselrichter regelt dann selbst, wie ohne Earnie. Ist für die Batterie ein Fail-safe-Wert eingetragen, passt der Modus dazu wie bei einem Sollwert von Earnie: Batterieleistung negativ oder Entladegrenze 0 → `1`, Batterieleistung positiv → `2`. Ein gesetzter Modus widerspricht so nie den übrigen Werten. Überspringt der Watchdog die Batterieleistung oder die Entladegrenze (Einheit passt nicht), setzt er den Modus auf `0`, auch wenn der andere Wert allein einen Zwang ergäbe. |
| Quellenwahl `set_ess_source_select` | fest, ohne Eingabe: Netz (`0`; mit `"boolean_invert": {"set_ess_source_select": "invert"}` in `config.json` schreibt das Paket `1`, wie Earnie selbst) | Im Inselbetrieb würde die Powerstation die Batterie leeren, ohne dass Earnie nachsteuert. |
| SG-Ready `set_sg_ready_state` | fest: `2` = Normalbetrieb | Die Wärmepumpe regelt mit ihren eigenen Sollwerten. |
| Speicher-Ladeziel `set_temperature_heat_storage_target` | fest: `0` = kein Ziel | |
| Raum-Offset `set_temperature_room_offset` | fest: `0` = keine Verschiebung | Gebäude als Speicher (HeatControl P6). |
| EV-Modus `set_evcs_mode` | wählbar: aus (`0`), PV-Überschuss (`1`), Sofort laden (`2`) oder kein Wert | Kein Zustand ist für jede Anlage sicher: „aus“ lässt das Auto ungeladen, „Sofort laden“ lädt zu jedem Preis aus dem Netz. „PV-Überschuss“ setzt voraus, dass die Wallbox (z. B. evcc) selbst nach Überschuss lädt. |
| Freigaben `set_enable` (Wärmepumpe, Pool, Verbraucher, Heizstab) | wählbar: gesperrt (`0`), freigegeben (`1`) oder kein Wert | Hängt vom Gerät ab: Eine freigegebene Wärmepumpe hält das Haus warm, ein freigegebener Heizstab heizt mit Netzstrom. Empfehlung: Wärmepumpe freigegeben, Heizstab gesperrt. |
| Min-SoC `set_ess_min_soc` | keiner | Der letzte Wert im Gerät hält die Reserve weiter; jeder Schreibvorgang kostet einen Flash-Zyklus. |
| Ziel-SoC `set_ess_target_soc` | keiner | Wirkt nur zusammen mit einem Zwangsbetrieb, den der Watchdog beendet. |

Ein Signal mit Wahl, aber ohne Wert, bleibt nach einem Ausfall auf seinem letzten Wert. Die Ziele der Aktionen sind `ENTITY_*`-Platzhalter wie bei den Sollwerten. Ein `switch` oder `select` als Ziel wird nicht unterstützt; dafür in Home Assistant einen `input_number`-Helfer anlegen und ihn per Automation auf das Gerät übertragen.

### Ausgefallene Entities

Steht eine Entity auf `unavailable` oder `unknown`, sendet das Paket nichts und schreibt eine Warnung ins Protokoll von Home Assistant. Messwerte hält Earnie dann 5 Minuten. Ein/Aus-Signale wie „Auto angesteckt“ behalten ihren letzten Stand, bis die Entity wieder einen Wert liefert.

### Mindestsignale

- Netzleistung für `sens_grid_power_active`.
- PV-Leistung je Wechselrichter für `inv.{id}.sens_inv_power_pv` (Pflicht, sobald am Wechselrichter PV hängt; die Anlagen-PV leitet Earnie daraus ab).
- Batterie-SoC für `ess.{id}.sens_ess_soc` und Batterieleistung für `ess.{id}.sens_ess_power` (beide auf der Batterie, nicht flach auf der Anlage).

Optional: Ladeleistung der Wallbox und Maxstrom (`number`-Entity) als Schreibweg.

**Leistung gesteuerter Verbraucher zuordnen:** Ordne für jeden Verbraucher, den Earnie steuert, die gemessene Leistung zu (Wallbox `sens_evcs_active_power`, sonst `sens_power_act`). Earnie zieht sie von der Hausleistung ab, der Rest ist die Grundlast. Ohne Messwert zählt ein laufender Verbraucher als Grundlast und zusätzlich als geplante Leistung. Earnie plant dann mit zu viel Verbrauch und schaltet z. B. PV-Überschussladen unnötig aus. Fehlt ein zugeordneter Messwert, steht eine Warnung im Log.

**Vorzeichen:** Im EHAL bedeutet Netz **+** Bezug und ESS **+** Entladen. Weicht die Integration davon ab, **negate** setzen (unter `ehal.ha.sign`). Das YAML-Paket rechnet nur Einheiten um, kein Vorzeichen. **Live-Lesen** zeigt den Wert nach `ehal.ha.sign`, also so, wie Earnie damit rechnet; gedrehte Felder tragen in der Spalte Detail den Hinweis „Vorzeichen gedreht“. Liefert die Entity das EHAL-Vorzeichen bereits, keinen `sign`-Eintrag setzen, sonst wird der Wert doppelt gedreht.

**Vorzeichen bei mehreren Batterien:** Der Eintrag `sens_ess_power` gilt für alle Batterien, auch für physische Powerstations. Zählt eine Batterie andersherum, bekommt sie einen eigenen Eintrag `ess.<id>.sens_ess_power`, der für sie Vorrang hat. `negate` dreht das Vorzeichen, `ehal` übernimmt den Wert unverändert. Im Beispiel wird die Hausbatterie gedreht, die Powerstation mit der ID `powerstation` nicht:

```json
"sign": {
  "sens_ess_power": "negate",
  "ess.powerstation.sens_ess_power": "ehal"
}
```

Ist das Vorzeichen einer Powerstation falsch, hält Earnie ihr Laden für eine Abgabe an das Gerät und gibt die Reserve frei. **Live-Lesen** muss beim Laden der Powerstation einen negativen Wert zeigen.

**Ist-Werte je Slot:** Die Ist-Werte je Viertelstunde (z. B. für die [Charts](../ui/charts.md)) berechnet Earnie aus den gepushten Leistungswerten. Sie werden alle 30 s abgetastet und über die Viertelstunde gemittelt. Zusätzliche Energiezähler sind dafür nicht nötig.

## evcc einbinden

In Home Assistant stellt die Integration **evcc☀️🚘- Solar Charging** die Geräte von evcc als Entities bereit. Sie erscheinen unter **Einstellungen → Geräte & Dienste**. Die `entity_id`s findet man unter **Entwicklerwerkzeuge → Zustände** mit dem Filter `evcc`. Sie werden wie alle anderen Entities in die `ENTITY_*`-Platzhalter des YAML-Pakets eingetragen.

Damit evcc und Earnie sich nicht in die Quere kommen, gilt die folgende Checkliste.

### Optimizer-Exklusivität (Checkliste)

Lokale Strategien des Hubs für Überschuss, Preise oder Laden dürfen Earnies 48-h-Fahrplan nicht überschreiben:

- [ ] In **evcc** ist keine eigenständige Surplus- oder Spotpreis-Ladeplanung aktiv (kein Smart Cost, kein konkurrierender Planner).
- [ ] Der **Automatikmodus des evcc-Optimizers** (ab evcc 0.318, in den Optimizer-Einstellungen) ist ausgeschaltet. Eingeschaltet entscheidet evcc selbst, wann das E-Auto lädt und wie sich die Hausbatterie verhält.
- [ ] Der Loadpoint ist so eingestellt, dass Earnie den Maxstrom (HA-`number`-Entity) setzen kann.
- [ ] Keine HA-Automation schreibt auf dieselben Setpoint-Entities wie die Automationen aus dem Earnie-YAML-Paket.
- [ ] Spotpreise und Fahrpläne kommen aus **Earnie**, nicht aus dem Hub.

## Modbus-Regel

Pro physischem Bus bzw. Gerät gibt es genau **einen** schreibenden Southbound-Owner, also das System, das Sollwerte an das Gerät sendet. Typisch ist das **evcc** *oder* eine HA-Integration inkl. Proxy. Auf demselben Wechselrichter keine parallelen Modbus-Clients betreiben.

## Weiterführend

- [EHAL-Com](../ui/ehal-com.md): Signalliste, YAML-Paket, Live-Lesen und Live-Schreiben (Englisch).
- [Home-Assistant-Add-on](homeassistant-addon.md): Earnie innerhalb von Home Assistant, Ports und Supervisor-Proxy.
- [EHAL-Spec § Home Assistant](../referenz/ehal.md#implementation-notes--home-assistant--evcc) (Entwickler-Doku auf Englisch): Push-Verfahren, Token, Push-Takt und Einheiten auf der Leitung.
- [Charts](../ui/charts.md): Darstellung der Ist-Werte.
- Für Entwickler: Lab-Stack mit Home Assistant und evcc per Compose, Installation der evcc-Integration und Abnahmetabelle in der [HA-Lab-Anleitung](../entwicklung/ha-lab-setup.md) (Entwickler-Doku auf Englisch).
