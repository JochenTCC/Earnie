# MQTT lab: simulated house, Mosquitto and an Earnie of its own

**Status:** current
**Purpose:** try Earnie with `ehal.backend = mqtt` without a real plant. A simulated house plays the smarthome on a plain MQTT broker, and Earnie controls its battery in a closed loop.

The house follows the topic contract in [mqtt-broker.md](../einrichtung/mqtt-broker.md), including the required fallback. It has PV, a battery, a base load and a grid meter with counters; it has no EV charger and no heat pump yet.

## Containers

| Container | Content | Port on the host |
| --- | --- | --- |
| `earnie-mqtt-lab-broker` | Mosquitto with login and the access rights of the user docs | 18830 |
| `earnie-mqtt-lab-house` | Simulated house with web page | 8096 |
| `earnie-mqtt-lab-earnie` | Earnie built from the working tree | 8509 |

All ports are bound to 127.0.0.1. The page of the house has no login: set `MQTT_LAB_BIND` to another address only in a trusted network. The lab shares no name, port, folder or volume with another Earnie.

## Start

```powershell
.venv\Scripts\python.exe -m scripts.mqtt_lab
```

```powershell
docker compose --project-directory . -f docker/compose/mqtt-lab.yml up -d --build
```

The first command creates the folder `mqtt_lab/` with new passwords, the Earnie configuration and one year of consumption data that matches the load of the house. Git ignores the folder, wherever it is. The command stops without a change when the folder exists and is not empty. For another place use `--dir <folder>` and set `MQTT_LAB_DIR` to the same folder before `docker compose`.

- House: <http://127.0.0.1:8096/>
- Earnie: <http://127.0.0.1:8509/>

Earnie needs internet access for market prices and the weather. The fallback of the house is already confirmed in the lab, so Earnie sends setpoints from the first run on. The first run can take a few minutes.

Stop and remove the containers and the stored messages of the broker:

```powershell
docker compose --project-directory . -f docker/compose/mqtt-lab.yml down -v
```

## Check

1. The page of the house shows **Earnie steuert** and the last setpoints; column **Gerät** is the value the battery really uses.
2. **Lauf von Earnie anfordern** starts a run at once.
3. Stop Earnie hard: `docker kill earnie-mqtt-lab-earnie`. The house shows **Rückfall aktiv**, and the battery regulates by itself again.
4. EHAL-Com of the lab Earnie shows the received values, wrong formats and the acknowledged setpoints.
5. State and plan: tick **Zustand und Plan veröffentlichen** on the Smarthome-Backend page of the lab Earnie and request a run. `earnie/plan` and `earnie/state/#` then hold retained JSON; after a hard stop `earnie/status` is `offline`, after unticking the topics are empty.

## Faults

Every fault is on the page of the house, in the script API and in a schedule. Open the page by IP address or local host name; public host names are refused.

| Event (`POST /api/events`, JSON) | Fields | Effect |
| --- | --- | --- |
| `mqtt_silence` | `signal`, `active` | The signal is not sent |
| `mqtt_format` | `signal`, `format`: `unit`, `comma`, `normal` | Value with a unit (`3.20 kW`) or with a decimal comma |
| `mqtt_retain` | `signal`, `active` | Values are stored on the broker; Earnie gets them after its next connect |
| `mqtt_ack` | `mode`: `off`, `late`, `normal`; `seconds` with `late` | Acknowledgements are missing or late. `normal` sends the waiting ones at once, `off` drops them |
| `mqtt_ignore_setpoints` | `active` | The battery regulates by itself, whatever Earnie sends |
| `mqtt_disconnect` | `seconds` (0 ends it) | The house leaves the broker |
| `mqtt_request_run` | – | The house asks Earnie for a run |

`signal` is an EHAL ID or `all`. The other events of the simulator work too: `set_soc`, `clouds`, `extra_load`, `network_outage` (the device does not answer, the smarthome does), `device_restart`, `reject_writes`.

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8096/api/events -ContentType 'application/json' -Body '{"type":"mqtt_silence","signal":"ess.haus.sens_ess_soc","active":true}'
```

A jump of the charge level by `set_soc` is corrected by Earnie once; the second run uses the new value.

## Without containers

The house also runs on its own against any broker. Copy `house_sim/mqtt_lab/house.json`, enter the address in `mqtt.host` and the user in `mqtt.username` (empty = no login), and give the password as `HOUSE_SIM_MQTT_PASSWORD`:

```powershell
.venv\Scripts\python.exe -m house_sim --mode device --config <file>
```

`--schedule <file>` runs a list of `{"after_s": 600, "event": {…}}`. With a port number in `listen.modbus_port` the same house also answers over Modbus TCP, for reading only: the MQTT side sets the battery again in every step, even without an Earnie on the broker. To control the house over Modbus, remove the `mqtt` block.

## Limits

- Energy counters, charge level and the minimum charge level start again when the container of the house restarts.
- A value stored by `mqtt_retain` stays on the broker when the house restarts before the fault ends. Switch the fault on and off again, or remove the volume of the broker with `down -v`.
- The house has no feed-in limit (`set_grid_export_power_limit`), so the lab configuration does not activate that signal.
