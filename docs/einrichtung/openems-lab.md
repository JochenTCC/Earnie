# OpenEMS-Lab (Earnie ↔ OpenEMS)

*(Lab-Anleitung)*

Das OpenEMS-Lab ist ein lokaler Compose-Stack für den OpenEMS-Prototyp der EHAL-Anbindung. Er besteht aus Earnie, OpenEMS Edge und OpenEMS UI. Wie sich OpenEMS von Loxone und HA+evcc abgrenzt, erklärt [Smarthome-Backend wählen](smarthome-backend-wahl.md).

| Service | URL |
| --- | --- |
| Earnie Streamlit | http://localhost:8503 |
| OpenEMS UI | http://localhost:8088 |
| Felix configMgr | http://localhost:8080/system/console/configMgr |
| REST | http://localhost:8084/rest/… |

## Start

Verzeichnisse anlegen und den Stack starten:

```powershell
mkdir openems_lab\config, openems_lab\runtime
docker compose --project-directory . -f docker/compose/openems-lab.yml up -d --build
```

**Persistenz:** Earnie speichert seine Daten in `openems_lab/config/` und `openems_lab/runtime/`. Die OpenEMS-Plant liegt in Docker-Volumes.

## Einrichtung und Kommunikationscheck

Die Schritt-für-Schritt-Anleitung steht in der Entwickler-Spezifikation. Sie umfasst den `ehal`-Block in Earnie, die Simulator-Plant und die REST-Checks von Host und Container aus:

**[docs/dev/openems-lab-setup.md](../dev/openems-lab-setup.md)** (Entwickler-Doku auf Englisch)

Details zur OpenEMS-Plant (Kanal-Tabelle, Ersttest auf dem Pi): [docs/dev/openems-testing-platform-todo.md](../dev/openems-testing-platform-todo.md) (Entwickler-Doku auf Englisch).

**Abwesenheitsmodus (optional):** In `house_profiles.json` unter `plant.ehal_bindings.sens_absent_mode` einen Kanal im Format `componentId/ChannelId` eintragen (z. B. `ctrlHoliday0/HolidayMode`). Für OpenEMS gibt es keine Zuordnung in der Oberfläche. Der Kanal wird deshalb direkt im Hausprofil (JSON) gepflegt. Details: [Flexible Verbraucher](../konfiguration/flexible-verbraucher.md#abwesenheitsmodus-live).

**Einspeisegrenze:** Für OpenEMS ist kein Kanal für die Einspeisebegrenzung angebunden. Hat die Anlage eine Einspeisegrenze (z. B. Nulleinspeisung oder §14a-Drosselung), plant Earnie zwar damit, setzt sie in OpenEMS aber nicht durch. Im Live-Schreiben-Protokoll steht das Feld `set_grid_export_power_limit` deshalb als „Übersprungen: kein OpenEMS-Kanal für die Einspeisegrenze angebunden“, und das Log enthält eine Warnung. Die Grenze muss in OpenEMS selbst eingerichtet sein. Den Ziel-SoC (`set_ess_target_soc`) schreibt Earnie bei OpenEMS ebenfalls nicht; er erscheint nicht im Protokoll.

## Stop

Stack beenden:

```powershell
docker compose --project-directory . -f docker/compose/openems-lab.yml down
```

## Earnie-Box (Testaufbau auf dem Raspberry Pi 5)

Die Datei [`docker/compose/earnie-box.yml`](../../docker/compose/earnie-box.yml) ist der Testaufbau der Earnie-Box. Sie unterscheidet sich vom Lab:

| | Lab (`openems-lab.yml`) | Box (`earnie-box.yml`) |
| --- | --- | --- |
| Earnie | aus dem Quellcode gebaut | fertiges Image von GHCR (arm64 und amd64), Version über `EARNIE_IMAGE_TAG` |
| OpenEMS UI | ja | nein; für Tests als Zusatzdatei |
| Szenario-Explorer | nein | nein |
| Neustart nach Stromausfall | nein | ja (`unless-stopped`) |
| Containerlogs | unbegrenzt | begrenzt (10 MB × 3 je Container) |
| REST von Edge (8084) | im LAN | nur auf dem Pi selbst |

Das Image läuft auf Pi 4 und Pi 5 (beide arm64), vorausgesetzt ist ein 64-Bit-Raspberry-Pi-OS. Lab und Box nicht gleichzeitig auf einem Gerät starten: Beide belegen die Ports 8080 und 8084.

Erstinstallation im Projektordner auf dem Pi (z. B. `/opt/earnie-box/`):

```bash
mkdir -p earnie_env/config earnie_env/runtime docker/compose
# earnie-box.yml (und für Tests earnie-box.test-ui.yml) nach docker/compose/ kopieren
docker compose --project-directory . -f docker/compose/earnie-box.yml up -d
```

Danach OpenEMS einrichten und den `ehal`-Block in `earnie_env/config/config.json` eintragen wie im Lab (Vorlage [`ehal.openems.snippet.json`](../../share/config/ehal.openems.snippet.json), `base_url` `http://openems-edge:8084`), dann Earnie neu starten:

```bash
docker compose --project-directory . -f docker/compose/earnie-box.yml restart earnie
```

Die REST-Prüfung geht auf der Box nur vom Pi aus, z. B. `curl -u x:admin http://127.0.0.1:8084/rest/channel/_sum/EssSoc`. Die Felix-Konsole ist im LAN unter `http://<pi-ip>:8080/system/console/configMgr` erreichbar; das Standardpasswort `admin` vor dem Echtbetrieb ändern.

**Erste Tests mit OpenEMS-Oberfläche:** Die Zusatzdatei [`earnie-box.test-ui.yml`](../../docker/compose/earnie-box.test-ui.yml) startet die OpenEMS UI (Port 8088) und öffnet den Websocket von Edge (Port 8085). Sie gehört nicht zur ausgelieferten Box. `OPENEMS_UI_WEBSOCKET_HOST` muss die LAN-IP des Pi sein, sonst startet der Stack nicht:

```bash
export OPENEMS_UI_WEBSOCKET_HOST=<pi-ip>
docker compose --project-directory . -f docker/compose/earnie-box.yml -f docker/compose/earnie-box.test-ui.yml up -d
```

Für Messungen von Arbeitsspeicher und Schreiblast die Zusatzdatei weglassen. Die Zeiten eines Optimierungszyklus schreibt Earnie mit `EARNIE_CYCLE_TIMING=1` nach `runtime/timing/cycles.jsonl` (siehe [Betrieb](betrieb.md#umgebungsvariablen-optional)).

### Messung auf der Box

Zwei Skripte messen Schreiblast, Arbeitsspeicher und Performance:

- [`scripts/box_measure/collect.sh`](../../scripts/box_measure/collect.sh) läuft auf dem Pi und sammelt je Stufe (z. B. A = nur System, B = mit OpenEMS Edge, C = mit Earnie) einen Ordner mit Messwerten. Während der Messung puffert es im Arbeitsspeicher (`/run`), damit es die Schreiblast nicht selbst verfälscht. Ein Stromausfall während der Messung verwirft den Puffer.
- [`scripts/box_measure_report.py`](../../scripts/box_measure_report.py) wertet die Ordner aus, auf dem Pi oder am PC. Es braucht nur Python ohne weitere Pakete.

Vorbereitung auf dem Pi (Werkzeuge für Schreibzugriffe je Prozess und je Datei):

```bash
sudo apt install sysstat fatrace
mkdir -p /opt/earnie-box/box_measure
# collect.sh und box_measure_report.py nach /opt/earnie-box/box_measure/ kopieren
chmod +x /opt/earnie-box/box_measure/collect.sh
```

Eine Stufe messen (24 h, läuft nach dem Abmelden weiter):

```bash
sudo systemd-run --unit=box-measure-C /opt/earnie-box/box_measure/collect.sh \
  --stage C --hours 24 --fatrace-minutes 90 \
  --earnie-runtime /opt/earnie-box/earnie_env/runtime \
  --out /opt/earnie-box/measurements
journalctl -u box-measure-C -f
```

`--earnie-runtime` nur bei Stufen mit Earnie angeben. Das Skript fragt dann den Container `earnie-box` nach seiner Zeitzone, weil der Cycle-Recorder Ortszeit des Containers ohne Zeitzone schreibt; läuft Earnie unter einem anderen Namen, `--earnie-container` angeben. Ist das Wurzeldateisystem ein Overlay (Overlay File System aus raspi-config), braucht das Skript `--device` und `--partition`, z. B. `--device mmcblk0 --partition mmcblk0p2`. Mit `--edge-channel` und `--edge-auth` protokolliert das Skript zusätzlich die Zykluszeit von OpenEMS Edge; den Kanalnamen vorher in Felix prüfen. `sudo systemctl stop box-measure-C` beendet die Messung vorzeitig und behält die Daten.

Auswerten:

```bash
python3 /opt/earnie-box/box_measure/box_measure_report.py /opt/earnie-box/measurements/* --endurance-tbw <TBW der SD-Karte>
```

Die Auswertung zeigt je Stufe Schreibmenge und Schreibvorgänge pro Tag, die geschätzte Lebensdauer der Karte, Arbeitsspeicher, Temperatur, Solver-Zeiten aus dem Cycle-Recorder und eine Prüfung gegen die vorgeschlagenen Abnahmekriterien. Nicht enthalten sind die Plan-Kosten im Vergleich zum PC und die Reaktionszeit der Oberfläche.
