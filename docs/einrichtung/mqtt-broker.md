# MQTT-Broker

Mit dem Backend **MQTT** (`ehal.backend = mqtt`) holt Earnie alle Messwerte von einem gewöhnlichen MQTT-Broker, z. B. Mosquitto. Welches Smarthome auf der anderen Seite steht, spielt keine Rolle: Es muss die Werte nur unter den vorgegebenen Topics senden.

> **Hinweis:** Earnie liest mit diesem Backend und berechnet den Plan. Es sendet noch keine Sollwerte, die Anlage wird also nicht gesteuert. Der Silent-Modus ist deshalb fest eingeschaltet, und der Schreibtest auf **EHAL-Com** ist gesperrt.

## Voraussetzungen

- Ein MQTT-Broker im Heimnetz, der MQTT 3.1.1 versteht. Earnie bringt keinen Broker mit.
- Ein Smarthome, das Werte per MQTT senden kann.
- Ein eigener Benutzer für Earnie am Broker (empfohlen, siehe [Rechte am Broker](#rechte-am-broker)).

## Einrichtung

1. In der Oberfläche **Daemon Control → Smarthome-Backend** öffnen und in der manuellen Auswahl **MQTT** wählen.
2. Adresse und Port des Brokers eintragen, dazu Benutzer und Passwort, danach **Speichern**.
3. Den **Optimierer-Dienst** neu starten. Nur er verbindet sich mit dem Broker, die Oberfläche selbst nicht.
4. Auf **EHAL-Com** in der **Signalliste** nachsehen, welche Signale Pflicht sind, und gewünschte optionale Signale aktivieren.
5. Im Smarthome jedes aktivierte Lese-Signal unter seinem Topic senden (siehe unten).
6. Auf **EHAL-Com** unter **Live-Lesen** prüfen, ob alle Werte ankommen.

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
- **Takt:** jedes Signal mindestens alle 10 Sekunden senden, auch wenn es sich nicht ändert (`EARNIE_PUSH_REPEAT_S`).
- **Ohne „retain“ senden:** Gespeicherte Werte ignoriert Earnie, weil sie beliebig alt sein können.
- **Fehlender Wert:** nichts senden, auf keinen Fall `0`.

Eine `1` auf `earnie/cmd/request_optimize` stößt sofort einen Lauf an.

## Was passiert bei Störungen?

| Situation | Verhalten |
| --------- | --------- |
| Broker nicht erreichbar | Earnie versucht es laufend weiter und zeigt den Grund auf **Smarthome-Backend** und **EHAL-Com** |
| Anmeldung oder Zertifikat falsch | Wie oben, mit dem Grund im Klartext |
| Verbunden, aber es kommt kein einziger Wert an | Topics und Rechte am Broker prüfen. Mosquitto mit ACL-Datei meldet fehlende Leserechte nicht, die Werte bleiben einfach aus |
| Die Verbindung bricht alle paar Sekunden ab | Läuft ein zweites Earnie mit einer Kopie dieser Installation? Dort den Dienst stoppen, `runtime/mqtt_instance_id` löschen und ein eigenes `base_topic` eintragen |
| Ein Signal bleibt aus | Der letzte Wert gilt noch 5 Minuten, danach meldet Earnie einen Lesefehler. Eine gesendete `0` und Ja/Nein-Signale gelten weiter, solange andere Signale ankommen. Eine Leistung setzt Earnie nie von sich aus auf 0 |
| 5 Minuten lang kommt gar nichts | Alle Signale gelten als Lesefehler, auch Ja/Nein-Signale, und zwar jedes so lange, bis es neu ankommt |
| Ladestand der Batterie fehlt | Earnie rechnet keinen neuen Plan und versucht es nach kurzer Zeit erneut |
| Netz-, PV- oder Batterieleistung fehlt | Earnie plant mit den Prognosewerten statt mit den aktuellen Messwerten |

EHAL-Com listet außerdem auf, was Earnie nicht verwendet: nicht lesbare Werte, gespeicherte Werte, nicht aktivierte Signale und Topics ohne gültige EHAL-ID.

## Rechte am Broker

Wer am Broker schreiben darf, kann Earnie falsche Messwerte vorgeben. Deshalb Benutzer mit getrennten Rechten anlegen. Ohne Anmeldung funktioniert die Verbindung auch, die Oberfläche zeigt dann dauerhaft eine Warnung.

| Benutzer | Schreiben | Lesen |
| -------- | --------- | ----- |
| Earnie | `earnie/status`, `earnie/info` | `earnie/telemetry/#`, `earnie/cmd/#`, `earnie/status`, `earnie/info` |
| Smarthome | `earnie/telemetry/#`, `earnie/cmd/#` | `earnie/#` |

Beispiel für die ACL-Datei von Mosquitto:

```text
user earnie
topic write earnie/status
topic write earnie/info
topic read earnie/telemetry/#
topic read earnie/cmd/#
topic read earnie/status
topic read earnie/info

user smarthome
topic write earnie/telemetry/#
topic write earnie/cmd/#
topic read earnie/#
```

Auf `earnie/status` steht `online`, solange Earnie verbunden ist, sonst `offline`. `earnie/info` nennt die Version und mit `"setpoints": false`, dass Earnie keine Sollwerte sendet.

## Kein zweiter Weg über HTTP

Mit dem Backend MQTT nimmt Earnie Messwerte nur über den Broker an. Der Port 8541 ist dann von außen nicht erreichbar und muss nicht freigegeben werden. Die Oberfläche nutzt ihn nur auf demselben Gerät, um einen Lauf anzustoßen.

## Siehe auch

- [Smarthome-Backend wählen](smarthome-backend-wahl.md)
- [Smarthome-Backend](../ui/smarthome-backend.md)
- [EHAL-Referenz](../referenz/ehal.md) (Entwickler-Doku auf Englisch)
