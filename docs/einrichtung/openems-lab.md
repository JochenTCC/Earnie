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

Das Image läuft auf Pi 4 und Pi 5 (beide arm64), vorausgesetzt ist ein 64-Bit-Raspberry-Pi-OS.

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
