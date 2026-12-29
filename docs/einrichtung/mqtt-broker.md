# MQTT-Broker

Mit dem Backend **MQTT** (`ehal.backend = mqtt`) tauscht Earnie Messwerte und Sollwerte über einen gewöhnlichen MQTT-Broker aus, z. B. Mosquitto. Welches Smarthome auf der anderen Seite steht, spielt keine Rolle, solange es die vorgegebenen Topics verwendet.

> **Wichtig:** Fällt Earnie oder der Broker aus, muss das Smarthome die Geräte selbst auf sichere Werte stellen. Earnie kann das über einen Broker nicht erzwingen. Ohne diesen [Rückfall im Smarthome](#rückfall-im-smarthome) bleibt der letzte Sollwert im Gerät stehen, z. B. eine erzwungene Entladung. Earnie steuert deshalb erst, wenn der Rückfall bestätigt ist.

## Voraussetzungen

- Ein MQTT-Broker im Heimnetz, der MQTT 3.1.1 versteht. Earnie bringt keinen Broker mit.
- Ein Smarthome, das Werte per MQTT senden und empfangen kann und eigene Regeln erlaubt, z. B. „wenn 60 Sekunden nichts kommt“.
- Zugriff auf die Einstellungen des Brokers, um zwei Benutzer anzulegen.

## Einrichtung

Die Schritte führen vom Broker bis zur gesteuerten Anlage. Bis zur Freigabe in Schritt 8 liest und plant Earnie nur und sendet keinen Sollwert.

1. Am Broker je einen Benutzer für Earnie und für das Smarthome anlegen und die [Rechte](#rechte-am-broker) vergeben.
2. In der Oberfläche **Daemon Control → Smarthome-Backend** öffnen, in der manuellen Auswahl **MQTT** wählen, die [Verbindung](#einstellungen) eintragen und **Speichern**.
3. Den **Optimierer-Dienst** neu starten. Nur er verbindet sich mit dem Broker, die Oberfläche selbst nicht. Die Seite **Smarthome-Backend** zeigt danach „Verbunden mit …“ oder den Grund, warum nicht.
4. Auf **EHAL-Com** in der **Signalliste** nachsehen, welche Signale Pflicht sind, gewünschte optionale Signale aktivieren und den [Topic-Vertrag](#topics-als-datei) herunterladen.
5. Das Smarthome mit seinem eigenen Benutzer am Broker anmelden, die [Messwerte senden](#messwerte-senden) und in der **Signalliste** [prüfen](#zustand-der-signale-prüfen), ob alle ankommen.
6. Im Smarthome die [Sollwerte übernehmen](#sollwerte-übernehmen).
7. **Pflicht:** Im Smarthome den [Rückfall](#rückfall-im-smarthome) einrichten.
8. Den Rückfall ein erstes Mal prüfen, die [Sollwerte freigeben](#sollwerte-freigeben), einzelne Sollwerte mit dem Schreibtest senden und den Rückfall unter echten Bedingungen prüfen.
9. Auf Wunsch [Zustand und Plan](#zustand-und-plan-anzeigen) oder [Preise](#preise-anzeigen) im Smarthome anzeigen.

Kommt etwas nicht an, hilft die Tabelle [Was passiert bei Störungen?](#was-passiert-bei-störungen).

## Rechte am Broker

Wer am Broker schreiben darf, kann Earnie falsche Messwerte und den Geräten falsche Sollwerte vorgeben. Deshalb bekommen Earnie und das Smarthome je einen Benutzer mit eigenen Rechten. Ohne Anmeldung funktioniert die Verbindung auch, die Oberfläche zeigt dann dauerhaft eine Warnung.

| Benutzer | Schreiben | Lesen |
| -------- | --------- | ----- |
| Earnie | `earnie/set/#`, `earnie/heartbeat`, `earnie/status`, `earnie/info` | `earnie/telemetry/#`, `earnie/cmd/#`, `earnie/ack/#`, `earnie/status`, `earnie/info` |
| Earnie, zusätzlich für [Zustand und Plan](#zustand-und-plan-anzeigen) | `earnie/plan`, `earnie/state/#` | – |
| Earnie, zusätzlich für [Preise](#preise-anzeigen) | `earnie/price/#` | – |
| Smarthome | `earnie/telemetry/#`, `earnie/cmd/#`, `earnie/ack/#` | `earnie/#` |

Die zusätzlichen Schreibrechte lassen sich auch erst beim Einschalten ergänzen. Ein Recht, das Earnie nicht nutzt, schadet nicht; das Beispiel enthält deshalb alle.

Beispiel für Mosquitto, Datei `mosquitto.conf`:

```text
listener 1883
allow_anonymous false
password_file /mosquitto/config/passwd
acl_file /mosquitto/config/acl
```

Die beiden Benutzer legt `mosquitto_passwd` an und fragt dabei nach dem Passwort. `-c` erstellt die Datei neu, deshalb nur beim ersten Benutzer angeben:

```text
mosquitto_passwd -c /mosquitto/config/passwd earnie
mosquitto_passwd /mosquitto/config/passwd smarthome
```

Nach Änderungen an diesen Dateien Mosquitto neu starten. Die Rechte stehen in der ACL-Datei:

```text
user earnie
topic write earnie/set/#
topic write earnie/heartbeat
topic write earnie/status
topic write earnie/info
topic write earnie/plan
topic write earnie/state/#
topic write earnie/price/#
topic read earnie/telemetry/#
topic read earnie/cmd/#
topic read earnie/ack/#
topic read earnie/status
topic read earnie/info

user smarthome
topic write earnie/telemetry/#
topic write earnie/cmd/#
topic write earnie/ack/#
topic read earnie/#
```

`earnie` am Anfang jedes Topics ist das Topic-Präfix. Mit einem anderen Präfix die Rechte entsprechend anpassen.

Begrenzt der Broker die Größe einer Nachricht, sind für Plan und Preise mindestens 32 kB nötig.

## Einstellungen

Alle Einstellungen stehen auf **Daemon Control → Smarthome-Backend**, nach der ersten Einrichtung unter **Zugangsdaten**.

| Feld | Bedeutung | Standard | Schlüssel |
| ---- | --------- | -------- | --------- |
| **Adresse des Brokers** | Name oder IP-Adresse, ohne `mqtt://` | Pflicht | `host` |
| **Port** | Üblich sind 1883 und mit TLS 8883 | 1883 | `port` |
| **Verschlüsselt (TLS)** | Verschlüsselte Verbindung; Earnie prüft dabei immer das Zertifikat des Brokers und den Namen darin | aus | `tls` |
| **CA-Datei (nur mit TLS)** | CA-Zertifikat des Brokers, Dateiname im Config-Verzeichnis oder voller Pfad; leer = Zertifikate des Systems | leer | `ca_file` |
| **Topic-Präfix** | Erster Teil aller Topics; darf mehrere Ebenen haben, z. B. `earnie/haus2` | `earnie` | `base_topic` |
| **Benutzer** | Benutzer am Broker | leer | `EARNIE_MQTT_USER` (`.env`) |
| **Passwort** | Passwort am Broker | leer | `EARNIE_MQTT_PASSWORD` (`.env`) |
| **Zustand und Plan veröffentlichen** | Siehe [Zustand und Plan anzeigen](#zustand-und-plan-anzeigen) | aus | `publish_state` |
| **Preise veröffentlichen** | Siehe [Preise anzeigen](#preise-anzeigen) | aus | `publish_prices` |

Benutzer und Passwort speichert Earnie in `earnie_env/config/.env`, alles andere in `config.json`:

```json
"ehal": {
  "backend": "mqtt",
  "mqtt": {
    "host": "192.168.1.20",
    "port": 1883,
    "base_topic": "earnie"
  }
}
```

**TLS mit eigenem Zertifikat:** Die CA-Datei in das Config-Verzeichnis (`earnie_env/config`) legen und ihren Namen eintragen. Der Name oder die IP-Adresse unter **Adresse des Brokers** muss im Zertifikat stehen.

**Mehrere Earnie am selben Broker:** Jedes braucht ein eigenes Topic-Präfix. Findet Earnie unter seinem Präfix schon ein anderes laufendes Earnie, verbindet es sich nicht und meldet das.

## Topics als Datei

**EHAL-Com → Signalliste → Export → Topic-Vertrag herunterladen (ZIP)** liefert die Vorlage für das Smarthome, passend zu den aktivierten Signalen und zum eigenen Topic-Präfix:

| Datei | Inhalt |
| ----- | ------ |
| `Earnie-MQTT-Topics.csv` | Alle Topics als Tabelle, für eine Tabellenkalkulation oder ein Skript |
| `LIESMICH.txt` | Regeln zum Senden und Übernehmen, Rückfall mit den sicheren Werten der eigenen Signale, Rechte am Broker |
| `mqtt_*.schema.json` | Nur wenn [Zustand und Plan](#zustand-und-plan-anzeigen) oder [Preise](#preise-anzeigen) veröffentlicht werden: Aufbau dieser Nachrichten als JSON-Schema |

Die CSV-Datei hat eine Zeile je Topic. Sie nennt Richtung, EHAL-ID, Bedeutung, Einheit, Vorzeichen, erlaubte Werte, Pflicht oder optional, Takt, „retain“, QoS und den sicheren Wert im Rückfall. So hilft sie bei den nächsten Schritten:

1. In der Spalte **Richtung** nach „Smarthome an Earnie“ filtern und für jedes Topic mit **Pflicht** das [Senden](#messwerte-senden) einrichten, danach für die optionalen.
2. Nach „Earnie an Smarthome“ filtern und jeden [Sollwert](#sollwerte-übernehmen) mit dem passenden Gerät verbinden.
3. Den [Rückfall](#rückfall-im-smarthome) mit den Werten aus der Spalte **Sicherer Wert im Rückfall** bauen.

Das ZIP enthält weder Zugangsdaten noch die Adresse des Brokers. Nach einer Änderung an Geräten, Signalen, am Topic-Präfix oder an den Häkchen für Zustand und Plan oder Preise ist es neu herunterzuladen. Fehlt ein Pflichtsignal, nennt die Seite dieses Signal, statt den Download anzubieten.

## Messwerte senden

Das Topic besteht aus dem Topic-Präfix, `telemetry` und der EHAL-ID aus der Signalliste. Der Inhalt ist nur die Zahl:

```text
earnie/telemetry/heartbeat_smarthome                 1
earnie/telemetry/grid.meter.sens_grid_power_active   -1250.0    W, Einspeisung
earnie/telemetry/inv.wr1.sens_inv_power_pv           4310       W
earnie/telemetry/ess.haus.sens_ess_power             -1900      W, Batterie lädt
earnie/telemetry/ess.haus.sens_ess_soc               62.5       %
earnie/telemetry/evcs.garage.sens_evcs_connected     1
```

- **Lebenszeichen:** `heartbeat_smarthome` ist Pflicht. Das Smarthome sendet dort im selben Takt immer `1`.
- **Schreibweise des Topics:** Statt der Punkte in der EHAL-ID sind auch Schrägstriche erlaubt, z. B. `earnie/telemetry/ess/haus/sens_ess_soc`. Das hilft bei Smarthomes, die Punkte in Topics umwandeln. Jedes Signal nur in einer der beiden Formen senden.
- **Einheit:** Leistung in W, Energie in kWh, Ladestand in %, Strom in A, Temperatur in °C. Die Signalliste zeigt die Einheit je Signal.
- **Vorzeichen:** Netz + = Bezug, Batterie + = Entladen.
- **Zahlenformat:** Dezimalpunkt, keine Einheit im Text. `3.2 kW` oder `3,2` nimmt Earnie nicht an.
- **Ja/Nein-Signale:** `1` oder `0`.
- **Fertig-Zeit des E-Autos:** Text wie `Morgen, 07:00` oder Unix-Zeit; leer, `0` oder `-` bedeutet keine Fertig-Zeit.
- **Takt:** jeden Messwert mindestens alle 10 Sekunden senden, auch wenn er sich nicht ändert (`EARNIE_PUSH_REPEAT_S`).
- **Ohne „retain“ senden:** Gespeicherte Werte ignoriert Earnie, weil sie beliebig alt sein können.
- **Fehlender Wert:** nichts senden, auf keinen Fall `0`.
- **Störung melden (optional):** Kann das Smarthome einen Sollwert nicht in das Gerät schreiben, sendet es alle 10 Sekunden `1` auf `earnie/telemetry/hub_write_failed`, solange die Störung besteht. Sonst dort nichts senden, auch keine `0`.

**Durchlauf anstoßen (optional):** Eine `1` auf `earnie/cmd/request_optimize` stößt sofort einen Durchlauf der Optimierung an. Nur bei Bedarf senden, nicht regelmäßig.

## Zustand der Signale prüfen

Die Spalte **Match** der Signalliste auf **EHAL-Com** zeigt den Stand beim Laden der Seite. Zwischen Ankunft und Anzeige können etwa 10 Sekunden liegen.

**Messwerte:**

| Anzeige | Bedeutung |
| ------- | --------- |
| ✅ empfangen: 62.5 %, vor 4 s | Der Wert ist da und wird verwendet |
| ⚠️ … gilt höchstens 5 min | Das Signal ist verstummt, Earnie rechnet noch kurz mit dem letzten Wert |
| ❌ … gilt nicht mehr | Zu alt, für Earnie ein Lesefehler |
| ❌ nicht lesbar | Kein gültiger Wert, z. B. mit Einheit oder Komma |
| ❌ gespeicherter Wert ignoriert | Bisher kam nur ein gespeicherter Wert. Beim Sender „retain“ ausschalten |
| ⚠️ empfangen, aber nicht aktiviert | Das Smarthome sendet das Signal, in Earnie ist es ausgeschaltet |
| ✅ keine Störung gemeldet | `hub_write_failed`: Das Smarthome meldet keinen Fehler |
| ❌ Smarthome meldet: Sollwert nicht übernommen | `hub_write_failed`: Das Smarthome kann einen Sollwert nicht in das Gerät schreiben |

**Sollwerte** (wichtig ab der [Freigabe](#sollwerte-freigeben)):

| Anzeige | Bedeutung |
| ------- | --------- |
| ⏳ vom Broker noch nicht bestätigt | Der Sollwert ist berechnet, aber noch nicht zugestellt |
| 📤 vom Broker bestätigt | Der Broker hat den Sollwert. Ob er im Smarthome ankam, weiß Earnie nicht |
| ✅ vom Smarthome bestätigt | Das Smarthome hat denselben Wert zurückgemeldet |
| ⚠️ Smarthome meldet … | Das Smarthome hat einen anderen Wert zurückgemeldet |
| ⚠️ letzte Rückmeldung nicht lesbar | Unter `earnie/ack/` kam keine gültige Zahl an |
| ⚠️ … nicht erneuert und deshalb nicht mehr gesendet | Seit 20 Minuten gibt es keinen neuen Sollwert. Durchläufe auf **Optimierer-Dienst** prüfen |
| ⏸️ wird derzeit nicht gesendet | Silent-Modus, Freigabe fehlt oder der Optimierer-Dienst wartet auf den nächsten Durchlauf |

**Messwerte und Sollwerte:**

| Anzeige | Bedeutung |
| ------- | --------- |
| ⬜ nie empfangen, nie gesendet | Es kam noch kein Wert an, oder Earnie hat noch keinen Sollwert berechnet |
| … derzeit nicht verbunden | Earnie hat keine Verbindung zum Broker, angezeigt wird der letzte Stand |

## Sollwerte übernehmen

Das Topic besteht aus dem Topic-Präfix, `set` und der EHAL-ID aus der Signalliste. Dazu kommt der Heartbeat, an dem das Smarthome erkennt, dass Earnie läuft. Der Inhalt ist jeweils nur die Zahl:

```text
earnie/heartbeat                                     1801389600   Unix-Zeit, alle 10 Sekunden
earnie/set/ess.haus.set_ess_mode                     1            0 Automatik, 1 Laden/Entladesperre, 2 Entladen
earnie/set/ess.haus.set_ess_active_power             -2500        W, Batterie lädt
earnie/set/ess.haus.set_ess_charge_power_limit       5000         W
earnie/set/ess.haus.set_ess_discharge_power_limit    0            W
earnie/set/evcs.garage.set_evcs_mode                 2            0 aus, 1 PV, 2 sofort
earnie/set/evcs.garage.set_evcs_max_current          16           A
earnie/set/heatpump.wp.set_enable                    1            1 frei, 0 gesperrt
```

- **Betriebsart der Batterie:** `set_ess_mode` sagt, wie `set_ess_active_power` gilt. Das Signal ist mit MQTT optional, sollte aber aktiviert sein: Ohne es bedeuten 0 W sowohl „selbst regeln“ als auch „nicht entladen“.
  - `0` Automatik: Die Batterie regelt selbst, `set_ess_active_power` nicht beachten.
  - `1` Laden/Entladesperre: Bei negativer Leistung mit dieser Leistung laden, auch aus dem Netz. Bei 0 W nicht entladen; Laden aus PV-Überschuss bleibt erlaubt.
  - `2` Entladen: mit der Leistung aus `set_ess_active_power` entladen.
- **Einheit und Vorzeichen** wie bei den Messwerten: Leistung in **W**, nicht in kW; Batterie + = Entladen.
- **Takt:** Earnie sendet einen geänderten Sollwert sofort und alle Sollwerte alle 30 Sekunden.
- **Ohne „retain“:** Gespeicherte Nachrichten unter `earnie/set/` und `earnie/heartbeat` stammen nicht von Earnie und sind im Smarthome nicht zu beachten.
- **Wiederholungen:** Sie sind keine neuen Befehle. Nur bei einer Änderung in das Gerät schreiben. Das gilt besonders für `set_ess_min_soc`, weil viele Geräte den Wert in einem Speicher mit begrenzter Schreibzahl ablegen.
- **Gültigkeit:** Ein Sollwert, der 90 Sekunden nicht mehr kommt, gilt nicht mehr. Dann den sicheren Wert aus der Tabelle im Abschnitt [Rückfall](#rückfall-im-smarthome) nehmen. Beginnt der Rückfall, gelten alle Sollwerte sofort nicht mehr, auch jüngere.
- **Ausnahme `set_ess_min_soc`:** Dieser Wert bleibt in beiden Fällen im Gerät.
- **Alte Werte:** Nach einem Neustart sendet Earnie keinen Sollwert von vorher. Nach 20 Minuten ohne neuen Plan sendet es auch den E-Auto-Strom und die Freigaben nicht weiter. Ausgenommen ist `set_ess_min_soc`: Diesen Wert wiederholt Earnie ohne zeitliche Grenze, solange es die Batterie steuert. Nach einem Neustart oder einer Pause sendet es ihn wieder, sobald neu gerechnet wurde. Verhindert das Tageslimit für Änderungen einen neuen Wert, wiederholt Earnie den bisherigen nur noch 20 Minuten; er bleibt im Gerät. So bekommt ihn das Smarthome auch, wenn es selbst lange weg war.

### Rückfall im Smarthome

**Pflicht:** Das Smarthome wendet Sollwerte nur an, solange **beides** gilt:

1. `earnie/status` ist `online`. Der Broker speichert dieses Topic und setzt es von selbst auf `offline`, wenn Earnie ausfällt.
2. Der letzte `earnie/heartbeat` ist jünger als 60 Sekunden. Die Ankunft im Smarthome zählt, die Uhrzeiten müssen nicht gleich sein.

Sonst beginnt der Rückfall, und das Smarthome schreibt diese sicheren Werte in die Geräte:

| Sollwert | Sicherer Wert |
| -------- | ------------- |
| `set_ess_mode` | `0` (Automatik) |
| `set_ess_active_power` | `0` |
| `set_ess_target_soc` | `99` |
| `set_ess_charge_power_limit` | Höchstleistung der Batterie; Powerstation: `0` |
| `set_ess_discharge_power_limit` | Höchstleistung der Batterie |
| `set_ess_source_select` | `0` (Netz) |
| `set_grid_export_power_limit`, `set_inv_ac_power_limit` | keine Begrenzung |
| `set_sg_ready_state` | `2` (Normalbetrieb) |
| `set_temperature_heat_storage_target`, `set_temperature_room_offset` | `0` |
| `set_evcs_mode`, `set_evcs_max_current`, `set_enable` | je nach Anlage, z. B. Wallbox auf PV-Laden, Wärmepumpe frei |

**Alte Sollwerte verwerfen:** Beginnt der Rückfall, alle bis dahin empfangenen Sollwerte löschen, außer `set_ess_min_soc`. Danach gilt ein Sollwert erst wieder, wenn er neu angekommen ist und beide Bedingungen erfüllt sind. `online` allein darf keinen alten Sollwert zurückbringen, sonst läuft z. B. eine erzwungene Entladung kurz weiter.

**Neue Sollwerte behalten:** Sollwerte, die schon während des Rückfalls neu ankommen, nicht löschen. Nach einem Neustart sendet Earnie sie oft einige Sekunden vor dem ersten Heartbeat.

**Dauer:** Spätestens nach 30 Sekunden kommen alle Sollwerte erneut. So lange kann die Anlage auch nach einem Ausfall des Brokers auf den sicheren Werten bleiben, wenn sich das Smarthome später verbindet als Earnie.

> **Hinweis:** Wird der Optimierer-Dienst geordnet beendet, sendet Earnie vorher selbst die sicheren Werte für Batterie, Einspeisung und Wärmepumpe. Den Rückfall ersetzt das nicht: Bei Stromausfall, unter Windows und beim Stoppen des Containers bleibt dafür keine Zeit.

### Rückmeldung (optional)

Das Smarthome kann den Wert zurücksenden, den das Gerät wirklich übernommen hat. Das Topic besteht aus dem Topic-Präfix, `ack` und derselben EHAL-ID. Gesendet wird ohne „retain“:

- bei jedem neuen Sollwert, auch wenn sich im Gerät dadurch nichts ändert,
- bei jeder Änderung im Gerät.

```text
earnie/ack/ess.haus.set_ess_discharge_power_limit    0
```

Die [Signalliste](#zustand-der-signale-prüfen) zeigt dann je Sollwert, ob das Smarthome ihn bestätigt oder einen anderen Wert meldet. Auf den Plan hat die Rückmeldung keinen Einfluss.

## Sollwerte freigeben

Mit MQTT ist der **Silent-Modus** bis zur Freigabe fest eingeschaltet. So wird die Steuerung geprüft und eingeschaltet:

1. Den Rückfall ein erstes Mal prüfen und dazu den Optimierer-Dienst stoppen. Das Smarthome muss den Ausfall erkennen und die sicheren Werte in die Geräte schreiben. Danach den Optimierer-Dienst wieder starten.
2. Auf der Seite **Optimierer-Dienst** das Häkchen zum Rückfall setzen und **Sollwerte über MQTT freigeben** wählen. Der Silent-Modus schaltet sich damit aus, und Earnie sendet Sollwerte, sobald der nächste Durchlauf fertig ist.
3. Auf **EHAL-Com** unter **Live-Schreiben** mit dem **Schreibtest** einzelne Sollwerte senden und die Reaktion der Geräte kontrollieren. Ein Testwert gilt bis zum nächsten Durchlauf.
4. Den Rückfall unter echten Bedingungen prüfen: Während Earnie steuert, das Gerät mit Earnie vom Netz trennen. Spätestens nach gut einer Minute müssen alle Geräte auf den sicheren Werten stehen. Ein normales Stoppen reicht dafür nicht, weil Earnie dabei oft selbst noch sichere Werte sendet.

Die Freigabe ist einmal nötig. Nach einem Wechsel zu einem anderen Backend und zurück fragt Earnie erneut. Ein- und ausschalten lässt sich das Senden danach mit dem Silent-Modus auf derselben Seite.

## Was passiert bei Störungen?

**Verbindung:**

| Situation | Verhalten |
| --------- | --------- |
| Broker nicht erreichbar | Earnie versucht es mindestens einmal je Minute weiter und zeigt den Grund auf **Smarthome-Backend** und **EHAL-Com**. Jeder Durchlauf meldet einen Schreibfehler. Nach dem Ausfall sendet Earnie nur die aktuellen Sollwerte, nichts wird nachgeholt |
| Anmeldung falsch | Earnie zeigt „Benutzer oder Passwort falsch“ oder „… keine Berechtigung“ und versucht es weiter, zuletzt einmal je Minute |
| TLS geht nicht | „Zertifikat des Brokers nicht gültig“: CA-Datei und den Namen im Zertifikat prüfen. „Port ohne TLS?“: Der Port ist nicht für TLS eingerichtet |
| Die Verbindung bricht alle paar Sekunden ab | Läuft ein zweites Earnie mit einer Kopie dieser Installation? Dort den Optimierer-Dienst stoppen, `runtime/mqtt_instance_id` löschen und ein eigenes Topic-Präfix eintragen |

**Messwerte:**

| Situation | Verhalten |
| --------- | --------- |
| Verbunden, aber es kommt kein einziger Wert an | Topics und Rechte am Broker prüfen. Mosquitto mit ACL-Datei meldet fehlende Leserechte nicht, die Werte bleiben einfach aus |
| Ein Signal bleibt aus | Der letzte Wert gilt noch 5 Minuten, danach meldet Earnie einen Lesefehler. Eine gesendete `0` und Ja/Nein-Signale gelten weiter, solange andere Signale ankommen. Eine Leistung setzt Earnie nie von sich aus auf 0 |
| 5 Minuten lang kommt gar nichts | Alle Signale gelten als Lesefehler, auch Ja/Nein-Signale, und zwar jedes so lange, bis es neu ankommt |
| Ladestand der Batterie fehlt | Earnie rechnet keinen neuen Plan und versucht es nach kurzer Zeit erneut |
| Netz-, PV- oder Batterieleistung fehlt | Earnie plant mit den Prognosewerten statt mit den aktuellen Messwerten |

**EHAL-Com** listet außerdem auf, was Earnie nicht verwendet: nicht lesbare Werte, gespeicherte Werte, nicht aktivierte Signale und Topics ohne gültige EHAL-ID.

**Sollwerte:**

| Situation | Verhalten |
| --------- | --------- |
| Verbunden, aber im Smarthome kommt kein Sollwert an | Freigabe und Silent-Modus auf **Optimierer-Dienst** prüfen, dann die Schreibrechte für `earnie/set/#`. Der Broker meldet fehlende Schreibrechte nicht |
| Broker bestätigt einen Sollwert 10 Sekunden lang nicht | Earnie trennt die Verbindung und baut sie neu auf |
| 20 Minuten kein vollständiger Durchlauf | Earnie sendet die sicheren Werte für Batterie, Einspeisung und Wärmepumpe. E-Auto-Strom und Freigaben sendet es nicht weiter |
| Umschalten auf Silent | Earnie sendet etwa eine Minute lang die sicheren Werte, danach keine Sollwerte mehr. `status` und Heartbeat laufen weiter |

**Zustand und Plan, Preise:** Fehlen Schreibrechte, meldet der Broker das nicht. Manche Broker trennen stattdessen die Verbindung, ebenso bei einer zu großen Nachricht.

| Situation | Verhalten |
| --------- | --------- |
| Verbunden, aber `earnie/plan` bleibt leer | Häkchen **Zustand und Plan veröffentlichen** und die Schreibrechte für `earnie/plan` und `earnie/state/#` prüfen |
| Verbunden, aber `earnie/price/` bleibt leer | Häkchen **Preise veröffentlichen** und die Schreibrechte für `earnie/price/#` prüfen |
| Meldung, dass der Broker **Zustand und Plan** oder **Preise** zweimal nicht angenommen hat | Die genannten Schreibrechte und die erlaubte Nachrichtengröße (mindestens 32 kB) prüfen, dann den Optimierer-Dienst neu starten. Einzelheiten unter der Tabelle |
| Im Log steht, dass der Broker **Zustand und Plan** oder **Preise** nicht bestätigt | Der Broker oder das Netz antwortet gerade nicht. Earnie versucht es von selbst weiter, ein Neustart ist nicht nötig. Einzelheiten unter der Tabelle |
| Meldung, dass der Broker das **Löschen** zweimal nicht angenommen hat | Für das genannte Topic-Präfix fehlen Schreibrechte, z. B. nach einem Wechsel des Präfixes. Die genannten Topics am Broker von Hand löschen, oder die Rechte ergänzen und den Optimierer-Dienst neu starten. Nennt die Meldung ein früheres Präfix, läuft unter dem aktuellen alles normal weiter |

**Zweimal nicht angenommen:**

- Nach dem ersten Mal versucht Earnie es noch einmal, sobald Heartbeat und Sollwerte gesendet sind.
- Nach dem zweiten Mal hintereinander sendet Earnie das Genannte dort nicht mehr und löscht einmal, was der Broker schon gespeichert hat. Bei den Preisen bleibt `availability` auf `offline` stehen.
- Lehnt der Broker auch das Löschen ab, nennt die Meldung, was dort stehen blieb.
- Alles andere läuft weiter, auch die Preise ohne Zustand und Plan und umgekehrt.

**Nicht bestätigt:**

- Spätestens 45 Sekunden, nachdem der Broker wieder antwortet, ist alles aktuell.
- Bleibt die Meldung bestehen, obwohl die Sollwerte ankommen, nimmt der Broker nur diese Topics nicht an. Dann Schreibrechte und erlaubte Nachrichtengröße prüfen. Earnie versucht es seltener, zuletzt alle 15 Minuten.

## Zustand und Plan anzeigen

Auf Wunsch sendet Earnie, was es plant und tut, z. B. für eine Anzeige im Smarthome. Einschalten: **Daemon Control → Smarthome-Backend → Zugangsdaten**, Häkchen **Zustand und Plan veröffentlichen**, dann **Speichern**. Die ersten Werte kommen nach dem nächsten Durchlauf. Der Broker muss Earnie das Schreiben unter `earnie/plan` und `earnie/state/#` erlauben (siehe [Rechte am Broker](#rechte-am-broker)).

> **Datenschutz:** Aus dem Plan lässt sich ablesen, wann niemand zu Hause ist. Deshalb ist das Häkchen anfangs aus. Leserechte am Broker nur dort vergeben, wo sie nötig sind.

| Topic | Inhalt |
| ----- | ------ |
| `earnie/plan` | Plan je Viertelstunde: Netz, PV, Grundlast, Batterie mit Ladestand und jedes steuerbare Gerät |
| `earnie/state/decision` | Entscheidungen für die laufende Viertelstunde und ob Earnie sie gesendet hat |
| `earnie/state/run` | Betriebszustand: letzter Durchlauf, Silent-Modus, Störungen |
| `earnie/state/savings` | Ersparnis wie im Cockpit, mit Zeitraum und Vergleich |

Der Inhalt ist JSON, und der Broker speichert ihn („retain“). Earnie sendet nur bei einer Änderung, den Plan also etwa alle 15 Minuten. Den genauen Aufbau beschreiben die JSON-Schemas im [Topic-Vertrag](#topics-als-datei).

Namen, Ort, Zugangsdaten und Fehlertexte stehen nicht darin, Geräte nur mit ihrer Kennung wie in den übrigen Topics, z. B. `ev.auto`.

Gekürztes Beispiel für `earnie/plan` mit drei Viertelstunden:

```json
{
  "schema": "earnie/plan/1",
  "status": "current",
  "reason": null,
  "created_at": "2026-12-28T10:00:04+01:00",
  "valid_until": "2026-12-28T10:20:04+01:00",
  "start": "2026-12-28T10:00:00+01:00",
  "slot_minutes": 15,
  "slot_count": 3,
  "grid_w": [0, -1200, 300],
  "pv_w": [2500, 2600, 1500],
  "base_load_w": [400, 400, 400],
  "consumers_w": {"heatpump.wp": [0, 1000, 1400]},
  "battery_w": [-2100, 0, 0],
  "battery_soc_percent": [42.0, 47.1, 47.1]
}
```

**Plan lesen:**

- **Zeit:** Der erste Wert jeder Reihe gilt ab `start`, jeder weitere 15 Minuten später. Im Beispiel läuft die Wärmepumpe ab 10:15 Uhr mit 1000 W.
- **Einheit und Vorzeichen:** Leistung in W als Mittel der Viertelstunde; Netz + = Bezug, Batterie + = Entladen. `battery_soc_percent` ist der Ladestand am Beginn der Viertelstunde. Ohne Hausbatterie fehlen `battery_w` und `battery_soc_percent`.
- **Bilanz:** Netz = Grundlast + Geräte − PV − Batterie, bis auf Rundung. Bei negativem Einspeisepreis speist Earnie nichts ein: `grid_w` ist dann `0`, `pv_w` bleibt die volle Prognose, und die Differenz ist nicht genutzter PV-Strom. Eine feste Einspeisegrenze des Hausanschlusses ist in den Reihen nicht berücksichtigt.

**Entscheidungen und Gültigkeit:**

- **Sofort laden:** In `earnie/state/decision` steht beim E-Auto `immediate_charge: true` mit der Ladeleistung, solange es auf Wunsch sofort mit voller Leistung lädt. Als Sollwerte kommen dann `set_evcs_mode` `2` und der Höchststrom, höchstens der gemeldete `get_evcs_nominal_current`.
- **Gültig** sind Plan und Entscheidungen nur, solange **alle drei** Punkte zutreffen: `earnie/status` ist `online`, `status` im Inhalt ist `current`, und `valid_until` ist nicht vorbei. Ein Gerät ohne Uhr prüft die ersten beiden.
- **`status`:** `outdated` heißt, dass der letzte Durchlauf gescheitert ist oder seit 20 Minuten keiner fertig wurde. `none` heißt, dass es keinen Plan gibt, z. B. direkt nach dem Start. `reason` nennt den Grund.
- **Leere Nachricht:** Earnie hat den Inhalt gelöscht, z. B. weil der Optimierer-Dienst beendet oder das Häkchen entfernt wurde.

**Betriebszustand:**

- `health` ist `starting`, `ok`, `warning` oder `error`.
- `mode` ist `controlling`, `silent` oder `awaiting_confirmation` (Sollwerte noch nicht freigegeben).
- `problems` nennt die Ursachen:
  - `run_failed` und `run_aborted`: letzter Durchlauf gescheitert oder abgebrochen
  - `plan_outdated`: Plan zu alt
  - `no_plan`: letzter Durchlauf ohne Plan
  - `no_run`: seit dem Start noch kein Durchlauf fertig
  - `setpoint_failed`: ein Sollwert kam nicht an

**Ersparnis:**

- `total` ist die Summe aller abgeschlossenen Tage von `from` bis `until`.
- `today` ist der vorläufige Stand des laufenden Tages und nicht in `total` enthalten.
- Verglichen wird mit derselben Anlage ohne Earnie. Ein negativer Betrag heißt mehr ausgegeben. Eine Stromrechnung ist das nicht.

> **Wichtig:** Geräte immer mit den [Sollwerten](#sollwerte-übernehmen) steuern, nicht mit diesen Topics.

**Größe:** Ein Plan über zwei Tage mit acht Geräten hat höchstens etwa 16 kB. Kleine Mikrocontroller nehmen besser nur die Topics unter `earnie/state/`, jedes ist kleiner als 2 kB.

**Ausschalten:** Häkchen entfernen und speichern. Der laufende Optimierer-Dienst löscht die vier Topics innerhalb von etwa einer Minute am Broker, ebenso beim Wechsel von Backend, Broker oder Topic-Präfix. Lief er gerade nicht, löscht er sie beim nächsten Verbinden mit demselben Broker.

Nur nach einem Absturz und anschließendem Wechsel zu einem anderen Broker oder Backend bleiben die Topics stehen. Ihr Inhalt gilt dann wegen `offline` und `valid_until` nicht mehr und lässt sich am Broker von Hand löschen.

## Preise anzeigen

Auf Wunsch sendet Earnie die Strompreise, mit denen es plant, z. B. für eine Anzeige oder eine Laderegelung im Smarthome. Einschalten: **Daemon Control → Smarthome-Backend → Zugangsdaten**, Häkchen **Preise veröffentlichen**, dann **Speichern**. Die ersten Preise kommen mit dem nächsten Durchlauf. Der Broker muss Earnie das Schreiben unter `earnie/price/#` erlauben (siehe [Rechte am Broker](#rechte-am-broker)).

| Topic | Inhalt |
| ----- | ------ |
| `earnie/price/import/active/state` | Bezugspreis der laufenden Viertelstunde, nur die Zahl, z. B. `0.2431` |
| `earnie/price/import/active/attributes` | JSON mit allen Preisen für heute und morgen |
| `earnie/price/import/active/availability` | `online` oder `offline` |
| `earnie/price/export/active/…` | dasselbe für den Einspeisepreis |

- **Einheit:** EUR/kWh, bei einem Schweizer Tarif CHF/kWh. Der Bezugspreis enthält Netzentgelt, Abgaben und Umsatzsteuer, aber keine Grundgebühr.
- **Tarif:** `active` ist immer der Tarif, mit dem Earnie gerade plant. Nach einem Tarifwechsel bleiben die Topics gleich; `tariff_id` und `label` in `attributes` nennen den Tarif.
- **Gültig** ist ein Preis nur, solange `earnie/status` **und** `availability` beide `online` sind.
- **`offline` in `availability`:** Für die laufende Viertelstunde gibt es keinen endgültigen Preis, oder Earnie hat seit 20 Minuten keine Preise mehr berechnet. Dann sind `state` und `attributes` gelöscht. `offline` bleibt am Broker gespeichert, solange das Häkchen gesetzt ist, auch wenn Earnie beendet ist.
- **Heute und morgen:** `raw_today` enthält den ganzen Tag, `raw_tomorrow` den nächsten, jeweils mit `start`, `end` und `value` je Viertelstunde. Bis die Börsenpreise für morgen da sind (meist am frühen Nachmittag), ist `tomorrow_valid` `false` und `raw_tomorrow` leer.
- **Prognose:** Geschätzte Preise stehen nur unter `forecast`, nie in `state` oder `raw_…`.
- **Leere Nachricht:** Earnie hat den Inhalt gelöscht, z. B. weil der Optimierer-Dienst beendet oder das Häkchen entfernt wurde.

**Größe:** Der Broker speichert die Nachrichten („retain“). `attributes` hat je Richtung etwa 20 kB und wird jede Viertelstunde neu gesendet. Kleine Mikrocontroller nehmen besser nur `state` und `availability`.

**Ausschalten:** Häkchen entfernen und speichern. Earnie sendet dann `offline` und löscht alle Preis-Topics.

## Kein zweiter Weg über HTTP

Mit dem Backend MQTT tauscht Earnie Messwerte und Sollwerte nur über den Broker aus. Der Port 8541 ist dann von außen nicht erreichbar und muss nicht freigegeben werden. Die Oberfläche nutzt ihn nur auf demselben Gerät, um einen Durchlauf anzustoßen.

Zwei gespeicherte Topics informieren über Earnie selbst:

- `earnie/status` steht auf `online`, solange Earnie verbunden ist, sonst auf `offline`.
- `earnie/info` nennt die Version und mit `"setpoints": true`, dass diese Version Sollwerte senden kann.

## Siehe auch

- [Smarthome-Backend wählen](smarthome-backend-wahl.md)
- [Smarthome-Backend](../ui/smarthome-backend.md)
- [EHAL-Referenz](../referenz/ehal.md) (Entwickler-Doku auf Englisch)
