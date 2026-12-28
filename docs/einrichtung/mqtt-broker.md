# MQTT-Broker

Mit dem Backend **MQTT** (`ehal.backend = mqtt`) tauscht Earnie Messwerte und Sollwerte über einen gewöhnlichen MQTT-Broker aus, z. B. Mosquitto. Welches Smarthome auf der anderen Seite steht, spielt keine Rolle: Es muss nur die vorgegebenen Topics verwenden.

> **Wichtig:** Fällt Earnie oder der Broker aus, muss das Smarthome selbst auf sichere Werte gehen. Das kann Earnie über einen Broker nicht erzwingen. Ohne den [Rückfall im Smarthome](#rückfall-im-smarthome) bleibt der letzte Sollwert im Gerät stehen, z. B. eine erzwungene Entladung. Earnie steuert deshalb erst, wenn der Rückfall bestätigt ist.

## Voraussetzungen

- Ein MQTT-Broker im Heimnetz, der MQTT 3.1.1 versteht. Earnie bringt keinen Broker mit.
- Ein Smarthome, das Werte per MQTT senden kann.
- Ein eigener Benutzer für Earnie am Broker (empfohlen, siehe [Rechte am Broker](#rechte-am-broker)).

## Einrichtung

1. In der Oberfläche **Daemon Control → Smarthome-Backend** öffnen und in der manuellen Auswahl **MQTT** wählen.
2. Adresse und Port des Brokers eintragen, dazu Benutzer und Passwort, danach **Speichern**.
3. Den **Optimierer-Dienst** neu starten. Nur er verbindet sich mit dem Broker, die Oberfläche selbst nicht.
4. Auf **EHAL-Com** in der **Signalliste** nachsehen, welche Signale Pflicht sind, und gewünschte optionale Signale aktivieren.
5. Unter der Signalliste den **Topic-Vertrag herunterladen** (siehe [Topics als Datei](#topics-als-datei)).
6. Im Smarthome jedes aktivierte Lese-Signal unter seinem Topic senden (siehe unten).
7. Auf **EHAL-Com** in der **Signalliste** prüfen, ob alle Werte ankommen.
8. Im Smarthome die Sollwerte übernehmen (siehe [Sollwerte übernehmen](#sollwerte-übernehmen)).
9. **Pflicht:** Im Smarthome den [Rückfall](#rückfall-im-smarthome) einrichten und testen: den Optimierer-Dienst stoppen und prüfen, dass die Geräte auf die sicheren Werte gehen.
10. Auf der Seite **Optimierer-Dienst** den Rückfall bestätigen und **Sollwerte über MQTT freigeben** wählen. Bis dahin liest und plant Earnie nur.
11. Mit dem **Schreibtest** auf **EHAL-Com** einzelne Sollwerte senden und die Reaktion der Geräte kontrollieren.

Die Freigabe ist einmal nötig. Nach einem Wechsel zu einem anderen Backend und zurück fragt Earnie erneut. Ein- und ausschalten lässt sich das Senden danach wie gewohnt mit dem Silent-Modus.

## Einstellungen

Die Adresse steht in `config.json`, die Anmeldung in `earnie_env/config/.env`.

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

| Einstellung | Bedeutung | Standard |
| ----------- | --------- | -------- |
| `host` | Name oder IP-Adresse des Brokers, ohne `mqtt://` | Pflicht |
| `port` | Port des Brokers, üblich sind 1883 und mit TLS 8883 | Pflicht |
| `tls` | Verschlüsselte Verbindung; Earnie prüft das Zertifikat des Brokers immer | `false` |
| `ca_file` | CA-Zertifikat des Brokers, Dateiname im Config-Verzeichnis oder voller Pfad; leer = Zertifikate des Systems | leer |
| `base_topic` | Erster Teil aller Topics; darf mehrere Ebenen haben, z. B. `earnie/haus2` | `earnie` |
| `EARNIE_MQTT_USER` (`.env`) | Benutzer am Broker | leer |
| `EARNIE_MQTT_PASSWORD` (`.env`) | Passwort am Broker | leer |

Laufen mehrere Earnie am selben Broker, braucht jedes ein eigenes `base_topic`. Findet Earnie unter seinem Topic schon ein anderes laufendes Earnie, verbindet es sich nicht und meldet das.

## Topics als Datei

**EHAL-Com → Signalliste → Export → Topic-Vertrag herunterladen (ZIP)** liefert die Vorlage für das Smarthome, passend zu den aktivierten Signalen und zum eigenen Topic-Präfix:

| Datei | Inhalt |
| ----- | ------ |
| `Earnie-MQTT-Topics.csv` | Eine Zeile je Topic: Richtung, EHAL-ID, Bedeutung, Einheit, Vorzeichen, erlaubte Werte, Pflicht oder optional, Takt, „retain“, QoS und der sichere Wert im Rückfall. Lässt sich in einer Tabellenkalkulation öffnen oder in ein Skript einlesen |
| `LIESMICH.txt` | Regeln zum Senden und Übernehmen, der Rückfall mit den sicheren Werten der eigenen Signale, die Rechte am Broker |

So hilft die Datei beim Einrichten:

1. In der Spalte **Richtung** nach „Smarthome an Earnie“ filtern und für jedes Topic mit **Pflicht** das Senden einrichten, danach für die optionalen.
2. Nach „Earnie an Smarthome“ filtern und jeden Sollwert mit dem passenden Gerät verbinden.
3. Den Rückfall mit den Werten aus der Spalte **Sicherer Wert im Rückfall** bauen.

Die Datei enthält weder Zugangsdaten noch die Adresse des Brokers. Nach einer Änderung an Geräten, Signalen oder am Topic-Präfix neu herunterladen. Fehlt ein Pflichtsignal, nennt die Seite es statt des Downloads.

## Messwerte senden

Das Topic besteht aus dem Präfix, `telemetry` und der EHAL-ID aus der Signalliste. Der Inhalt ist nur die Zahl:

```text
earnie/telemetry/heartbeat_smarthome                 1
earnie/telemetry/grid.meter.sens_grid_power_active   -1250.0    W, Einspeisung
earnie/telemetry/inv.wr1.sens_inv_power_pv           4310       W
earnie/telemetry/ess.haus.sens_ess_power             -1900      W, Batterie lädt
earnie/telemetry/ess.haus.sens_ess_soc               62.5       %
earnie/telemetry/evcs.garage.sens_evcs_connected     1
```

- **Schreibweise des Topics:** Statt der Punkte in der EHAL-ID sind auch Schrägstriche erlaubt, z. B. `earnie/telemetry/ess/haus/sens_ess_soc`. Das hilft bei Smarthomes, die Punkte in Topics umwandeln. Jedes Signal nur in einer der beiden Formen senden.
- **Einheit:** Leistung in W, Energie in kWh, Ladestand in %, Strom in A, Temperatur in °C. Die Signalliste zeigt die Einheit je Signal.
- **Vorzeichen:** Netz + = Bezug, Batterie + = Entladen.
- **Zahlenformat:** Dezimalpunkt, keine Einheit im Text. `3.2 kW` oder `3,2` nimmt Earnie nicht an.
- **Ja/Nein-Signale:** `1` oder `0`.
- **Fertig-Zeit des E-Autos:** Text wie `Morgen, 07:00` oder Unix-Zeit; leer, `0` oder `-` bedeutet keine Fertig-Zeit.
- **Takt:** jeden Messwert mindestens alle 10 Sekunden senden, auch wenn es sich nicht ändert (`EARNIE_PUSH_REPEAT_S`).
- **Ohne „retain“ senden:** Gespeicherte Werte ignoriert Earnie, weil sie beliebig alt sein können.
- **Fehlender Wert:** nichts senden, auf keinen Fall `0`.
- **Störung melden (optional):** Kann das Smarthome einen Sollwert nicht in das Gerät schreiben, sendet es `1` auf `earnie/telemetry/hub_write_failed`, solange die Störung besteht. Sonst dort nichts senden, auch keine `0`.

Eine `1` auf `earnie/cmd/request_optimize` stößt sofort einen Lauf an. Nur bei Bedarf senden, nicht regelmäßig.

## Sollwerte übernehmen

Earnie sendet jeden Sollwert unter dem Präfix, `set` und der EHAL-ID aus der Signalliste. Der Inhalt ist nur die Zahl:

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

- **Einheit und Vorzeichen** wie bei den Messwerten: Leistung in **W**, nicht in kW; Batterie + = Entladen.
- **Takt:** sofort bei einer Änderung und alle Sollwerte alle 30 Sekunden, immer ohne „retain“.
- **Wiederholungen sind keine neuen Befehle.** Nur bei einer Änderung in das Gerät schreiben. Das gilt besonders für `set_ess_min_soc`, weil viele Geräte den Wert in einem Speicher mit begrenzter Schreibzahl ablegen.
- **Gültigkeit:** Ein Sollwert, der 90 Sekunden nicht mehr kommt, gilt nicht mehr. Dann den sicheren Wert aus der Tabelle unten nehmen. Beginnt der [Rückfall](#rückfall-im-smarthome), gelten alle Sollwerte sofort nicht mehr, auch jüngere. Ausnahme ist in beiden Fällen `set_ess_min_soc`: Der Wert bleibt im Gerät.
- **Alte Werte:** Earnie sendet nach einem Neustart keinen Sollwert von vorher und nach 20 Minuten ohne neuen Plan auch den E-Auto-Strom und die Freigaben nicht weiter.

### Rückfall im Smarthome

**Pflicht.** Sollwerte nur anwenden, solange **beides** gilt:

1. `earnie/status` ist `online`.
2. Der letzte `earnie/heartbeat` ist jünger als 60 Sekunden. Die Ankunft im Smarthome zählt, die Uhrzeiten müssen nicht gleich sein.

Sonst diese Werte in die Geräte schreiben:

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

**Alte Sollwerte verwerfen:** Beginnt der Rückfall, alle bis dahin empfangenen Sollwerte löschen, außer `set_ess_min_soc`. Danach gilt ein Sollwert erst wieder, wenn er neu angekommen ist und beide Bedingungen erfüllt sind. `online` allein bringt keinen alten Sollwert zurück, sonst läuft z. B. eine erzwungene Entladung kurz weiter.

Sollwerte, die schon während des Rückfalls neu ankommen, behalten: Nach einem Neustart sendet Earnie sie oft einige Sekunden vor dem ersten Heartbeat. Spätestens nach 30 Sekunden kommen alle erneut.

Wird der Optimierer-Dienst geordnet beendet, sendet Earnie vorher selbst die sicheren Werte für Batterie, Einspeisung und Wärmepumpe. Darauf nicht verlassen: Bei Stromausfall, unter Windows und beim Stoppen des Containers bleibt dafür keine Zeit.

### Rückmeldung (optional)

Das Smarthome kann den Wert, den das Gerät wirklich übernommen hat, unter `earnie/ack/` und derselben EHAL-ID zurücksenden, ohne „retain“ und bei jeder Änderung:

```text
earnie/ack/ess.haus.set_ess_discharge_power_limit    0
```

Die Signalliste auf **EHAL-Com** zeigt dann je Sollwert, ob das Smarthome ihn bestätigt oder einen anderen Wert meldet. Auf den Plan hat die Rückmeldung keinen Einfluss.

## Zustand der Signale prüfen

Die Spalte **Match** der Signalliste auf **EHAL-Com** zeigt den Stand beim Laden der Seite. Zwischen Ankunft und Anzeige können etwa 10 Sekunden liegen.

| Anzeige | Bedeutung |
| ------- | --------- |
| ✅ empfangen: 62.5 %, vor 4 s | Der Wert ist da und wird verwendet |
| ⚠️ … gilt höchstens 5 min | Das Signal ist verstummt, Earnie rechnet noch kurz mit dem letzten Wert |
| ❌ … gilt nicht mehr | Zu alt, für Earnie ein Lesefehler |
| ❌ nicht lesbar | Kein gültiger Wert, z. B. mit Einheit oder Komma |
| ❌ gespeicherter Wert ignoriert | Bisher kam nur ein gespeicherter Wert. Beim Sender „retain“ ausschalten |
| ⚠️ empfangen, aber nicht aktiviert | Das Smarthome sendet das Signal, in Earnie ist es ausgeschaltet |
| ⬜ nie empfangen, nie gesendet | Es kam noch kein Wert an, oder Earnie hat noch keinen Sollwert berechnet |
| ✅ keine Störung gemeldet | `hub_write_failed`: Das Smarthome meldet keinen Fehler |
| ❌ Smarthome meldet: Sollwert nicht übernommen | `hub_write_failed`: Das Smarthome kann einen Sollwert nicht in das Gerät schreiben |
| ⏳ vom Broker noch nicht bestätigt | Der Sollwert ist berechnet, aber noch nicht zugestellt |
| 📤 vom Broker bestätigt | Der Broker hat den Sollwert. Ob er im Smarthome ankam, weiß Earnie nicht |
| ✅ vom Smarthome bestätigt | Das Smarthome hat denselben Wert zurückgemeldet |
| ⚠️ Smarthome meldet … | Das Smarthome hat einen anderen Wert zurückgemeldet |
| ⚠️ letzte Rückmeldung nicht lesbar | Unter `earnie/ack/` kam keine gültige Zahl an |
| ⚠️ nicht erneuert und deshalb nicht mehr gesendet | Seit 20 Minuten gibt es keinen neuen Sollwert. Durchläufe auf **Optimierer-Dienst** prüfen |
| … derzeit nicht verbunden | Earnie hat keine Verbindung zum Broker, angezeigt wird der letzte Stand |
| ⏸️ wird derzeit nicht gesendet | Silent-Modus, Freigabe fehlt oder der Dienst wartet auf den nächsten Durchlauf |

## Was passiert bei Störungen?

| Situation | Verhalten |
| --------- | --------- |
| Broker nicht erreichbar | Earnie versucht es laufend weiter und zeigt den Grund auf **Smarthome-Backend** und **EHAL-Com**. Jeder Durchlauf meldet einen Schreibfehler. Nach dem Ausfall sendet Earnie nur die aktuellen Sollwerte, nichts wird nachgeholt |
| Broker bestätigt einen Sollwert 10 Sekunden lang nicht | Earnie trennt die Verbindung und baut sie neu auf |
| Verbunden, aber im Smarthome kommt kein Sollwert an | Freigabe und Silent-Modus auf **Optimierer-Dienst** prüfen, dann die Schreibrechte für `earnie/set/#`. Der Broker meldet fehlende Schreibrechte nicht |
| 20 Minuten kein vollständiger Durchlauf | Earnie gibt Batterie, Einspeisung und Wärmepumpe frei. E-Auto-Strom und Freigaben sendet es nicht weiter |
| Umschalten auf Silent | Earnie sendet etwa eine Minute lang die sicheren Werte, danach keine Sollwerte mehr. `status` und Heartbeat laufen weiter |
| Anmeldung oder Zertifikat falsch | Wie oben, mit dem Grund im Klartext |
| Verbunden, aber es kommt kein einziger Wert an | Topics und Rechte am Broker prüfen. Mosquitto mit ACL-Datei meldet fehlende Leserechte nicht, die Werte bleiben einfach aus |
| Die Verbindung bricht alle paar Sekunden ab | Läuft ein zweites Earnie mit einer Kopie dieser Installation? Dort den Dienst stoppen, `runtime/mqtt_instance_id` löschen und ein eigenes `base_topic` eintragen |
| Ein Signal bleibt aus | Der letzte Wert gilt noch 5 Minuten, danach meldet Earnie einen Lesefehler. Eine gesendete `0` und Ja/Nein-Signale gelten weiter, solange andere Signale ankommen. Eine Leistung setzt Earnie nie von sich aus auf 0 |
| 5 Minuten lang kommt gar nichts | Alle Signale gelten als Lesefehler, auch Ja/Nein-Signale, und zwar jedes so lange, bis es neu ankommt |
| Ladestand der Batterie fehlt | Earnie rechnet keinen neuen Plan und versucht es nach kurzer Zeit erneut |
| Netz-, PV- oder Batterieleistung fehlt | Earnie plant mit den Prognosewerten statt mit den aktuellen Messwerten |

EHAL-Com listet außerdem auf, was Earnie nicht verwendet: nicht lesbare Werte, gespeicherte Werte, nicht aktivierte Signale und Topics ohne gültige EHAL-ID.

## Rechte am Broker

Wer am Broker schreiben darf, kann Earnie falsche Messwerte und den Geräten falsche Sollwerte vorgeben. Deshalb Benutzer mit getrennten Rechten anlegen. Ohne Anmeldung funktioniert die Verbindung auch, die Oberfläche zeigt dann dauerhaft eine Warnung.

| Benutzer | Schreiben | Lesen |
| -------- | --------- | ----- |
| Earnie | `earnie/set/#`, `earnie/heartbeat`, `earnie/status`, `earnie/info` | `earnie/telemetry/#`, `earnie/cmd/#`, `earnie/ack/#`, `earnie/status`, `earnie/info` |
| Smarthome | `earnie/telemetry/#`, `earnie/cmd/#`, `earnie/ack/#` | `earnie/#` |

Beispiel für die ACL-Datei von Mosquitto:

```text
user earnie
topic write earnie/set/#
topic write earnie/heartbeat
topic write earnie/status
topic write earnie/info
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

Auf `earnie/status` steht `online`, solange Earnie verbunden ist, sonst `offline`. `earnie/info` nennt die Version und mit `"setpoints": true`, dass diese Version Sollwerte senden kann.

## Kein zweiter Weg über HTTP

Mit dem Backend MQTT tauscht Earnie Messwerte und Sollwerte nur über den Broker aus. Der Port 8541 ist dann von außen nicht erreichbar und muss nicht freigegeben werden. Die Oberfläche nutzt ihn nur auf demselben Gerät, um einen Lauf anzustoßen.

## Siehe auch

- [Smarthome-Backend wählen](smarthome-backend-wahl.md)
- [Smarthome-Backend](../ui/smarthome-backend.md)
- [EHAL-Referenz](../referenz/ehal.md) (Entwickler-Doku auf Englisch)
