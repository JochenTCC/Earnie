# Smarthome-Backend

Die Seite **Smarthome-Backend** unter **Daemon Control** wählt den Hub der Live-Umgebung aus und verbindet ihn: **Loxone**, **Home Assistant**, **OpenEMS** oder **MQTT**. Backend-Auswahl und Zugangsdaten liegen gemeinsam auf dieser Seite.

Auf **EHAL-Com** stehen Live-Lesen, Live-Schreiben und das Mapping für das hier gewählte Backend.

## Aufruf

1. Streamlit starten: `python -m scripts.run_streamlit`
2. In der Navigation **Daemon Control → Smarthome-Backend** öffnen.
3. Ist die Planung abgeschlossen und noch kein Backend konfiguriert, erscheint dieselbe Seite als Ersteinrichtungs-Seite vor dem Rest der App.

## Erkennung (Discovery)

1. **Gezielter Scan:** Bei Installation über das LoxBerry-Plugin oder das Home-Assistant-Add-on grenzt Earnie den Scan auf dieses Backend ein (`EARNIE_INSTALL_CONTEXT`).
   - Loxone: SSDP.
   - HA-Add-on: zuerst der Supervisor-Core-Proxy über `SUPERVISOR_TOKEN` / `http://supervisor/core`, danach mDNS.
   - Findet der gezielte Scan nichts, folgt ersatzweise der volle passive Scan.
2. **Voller passiver Scan:** In allen anderen Fällen laufen nacheinander mDNS (Home Assistant) und SSDP/UPnP (Loxone). Im HA-Add-on fragt der HA-Scan zuerst den Supervisor.
3. **Erweiterter Scan (opt-in):** Ein aktiver TCP-Portscan (8080/8085) sucht nach OpenEMS. Die Seite bietet ihn nur an, wenn der passive Scan nichts findet.
   - Der Portscan kann Firewall- oder IDS-Alarme im Heimnetz auslösen (z. B. UniFi).
   - Voraussetzung ist ein bekanntes Heimnetz: `EARNIE_LAN_SUBNET`, die Host-IP über den Supervisor oder die eigene IP, wenn sie nicht im Docker-Bereich liegt.
   - Liegt die Container-IP in `172.16.0.0/12`, fragt die Seite nach dem LAN-CIDR, statt blind zu scannen. Details: [container.md](../einrichtung/container.md) § Netzwerk.
4. **Keine Treffer:** Die Seite weist darauf hin, dass der automatische Verbraucher-/EHAL-Import und weitere Live-Seiten (EHAL-Com, Optimierer-Dienst) deaktiviert bleiben, bis ein Backend gewählt ist. Im Docker-Bridge-Netz (ohne HA-Add-on) bietet die Seite zusätzlich sofort die Auswahl **Home Assistant** an, weil mDNS dort oft leer bleibt.
   Einen MQTT-Broker findet keiner der Scans; er steht in der manuellen Auswahl.
5. **Mehrere Treffer:** Die Auswahl erfolgt aus einer Liste; keines der Backends verbindet sich automatisch.

Bei verbundenem Loxone zeigen die Seite und EHAL-Com den **letzten Aufruf vom Miniserver** auf Port 8541 (Zeit und Peer-IP).

Einrichtungspfad: [Smarthome-Backend wählen](../einrichtung/smarthome-backend-wahl.md).

## Anbindung / Zugangsdaten

Ist ein Backend verbunden, zeigt die Seite von oben nach unten:

- Erfolgsmeldung mit dem aktiven Backend (EHAL-Com und Optimierer-Dienst sind freigeschaltet). Bei MQTT folgt der Zustand der Verbindung zum Broker.
- **Zugangsdaten** (zuklappbar): Zugangsdaten erneut eingeben oder prüfen. Bei einem Loxone-Auth-Fehler öffnet sich der Bereich automatisch.
- **Backend ändern:** Die Netzwerksuche startet hier erst mit **Im Netzwerk nach Backends suchen**; die manuelle Auswahl steht sofort bereit. Das aktive Backend bleibt, bis die Zugangsdaten des neuen Backends gespeichert sind. `ehal.backend` wechselt also erst mit **Speichern**; **Andere Auswahl** lässt die bisherige Anbindung unverändert.
- **Loxone-Import:** nur bei Loxone.

Während der Ersteinrichtung erscheinen die Zugangsdaten als eigener Schritt (noch ohne Erfolgsmeldung). Nach dem Speichern verschwindet dieser offene Anbindung-Abschnitt.

Speicherorte:

| Backend        | Ablage                                       |
| -------------- | ---------------------------------------------- |
| Loxone         | `earnie_env/config/.env` (`LOXONE_IP` / `USER` / `PASS`) |
| Home Assistant | keine Zugangsdaten; `config.json` → `ehal.backend`, `ehal.adapter_id` |
| OpenEMS        | `config.json` → `ehal.openems`                |
| MQTT           | `config.json` → `ehal.mqtt`; Benutzer und Passwort in `earnie_env/config/.env` (`EARNIE_MQTT_USER` / `EARNIE_MQTT_PASSWORD`) |

**Ports:**

- **Loxone:** `LOXONE_IP` darf einen optionalen HTTP-Port enthalten (`192.168.178.1:85`). Ohne Port gilt 80.
- **OpenEMS:** Der HTTP-Port steht in der Base-URL (`ehal.openems.base_url`); ein separates Port-Feld gibt es nicht. Der Default enthält `:8084`. Lauscht der Hub auf einem anderen Port, die URL entsprechend anpassen, z. B. `http://openems-edge:8085`. **Home Assistant** ruft Earnie über den Daemon-Port 8541 auf.

**MQTT:**

- **Verbindung:** Die Seite zeigt den Zustand der Verbindung zum Broker und den Grund, wenn sie fehlt. Der Optimierer-Dienst baut die Verbindung auf und muss dafür laufen.
- **Zustand und Plan veröffentlichen:** Mit diesem Häkchen unter **Zugangsdaten** sendet Earnie Plan, Entscheidungen, Betriebszustand und Ersparnis an den Broker. Anfangs ist es aus, weil der Plan verrät, wann niemand zu Hause ist.
- **Preise veröffentlichen:** Mit diesem Häkchen an derselben Stelle sendet Earnie Bezugs- und Einspeisepreis des aktiven Tarifs an den Broker. Auch dieses Häkchen ist anfangs aus.

Einrichtung und Topics: [MQTT-Broker](../einrichtung/mqtt-broker.md).

Das Speichern der Zugangsdaten setzt `ehal.backend` und schaltet **EHAL-Com** sowie **Optimierer-Dienst** frei.

## Loxone-Import

Der Import von Loxone ins Hausprofil läuft von dieser Seite aus, sobald Loxone verbunden ist. Danach die Verbraucherliste im Hauskonfigurator und die Signalliste auf EHAL-Com prüfen.

Gibt es noch kein Hausprofil, legt der Import das Profil `live` an. Dafür ist vorher die Auswahl **Netzbereich (Netznutzung) für das neue Hausprofil** Pflicht; ohne Auswahl bleibt der Import-Knopf gesperrt. Einen eigenen Arbeitspreis danach im Hauskonfigurator unter Standort eintragen ([Preise](../konfiguration/preise.md#eigener-arbeitspreis-benutzer-netzbereich)).

**Wärmepumpe:** Hat das Haus schon eine Heizung, ordnet der Import Signale und Zähler der Wärmepumpe dieser Heizung zu; Heizsystem und Heizleistung bleiben unverändert. Hat das Haus noch keine Heizung, fragt der Import nach der **Heizleistung der neuen Wärmepumpe (kW, thermisch)**, denn Loxone kennt sie nicht. Bis zur Eingabe wird nichts gespeichert; danach den Import erneut starten. Wärmepumpentyp und Heizflächen anschließend im Hauskonfigurator prüfen.

## Siehe auch

- [EHAL-Com](ehal-com.md)
- [Betriebsmodi](betriebsmodi.md)
- [Smarthome-Backend wählen](../einrichtung/smarthome-backend-wahl.md)
