# MQTT lab: simulated house, Mosquitto and an Earnie of its own

**Status:** current
**Purpose:** try Earnie with `ehal.backend = mqtt` without a real plant. A simulated house plays the smarthome on a plain MQTT broker, and Earnie controls its battery, wallbox and heat pump in a closed loop.

The house follows the topic contract in [mqtt-broker.md](../einrichtung/mqtt-broker.md), including the required fallback. It has PV, a battery, a base load, a grid meter with counters, a wallbox with a car and a heat pump with a store.

## Containers

| Container | Content | Port on the host |
| --- | --- | --- |
| `earnie-mqtt-lab-broker` | Mosquitto 2.1.4 with login and the access rights of the user docs | 18830 |
| `earnie-mqtt-lab-house` | Simulated house with web page | 8096 |
| `earnie-mqtt-lab-earnie` | Earnie built from the working tree | 8509 |

All ports are bound to 127.0.0.1. The page of the house has no login: set `MQTT_LAB_BIND` to another address only in a trusted network. The lab shares no name, port, folder or volume with another Earnie. For a second lab at the same time set `MQTT_LAB_NAME`, `MQTT_LAB_DIR`, `MQTT_LAB_BROKER_PORT`, `MQTT_LAB_HOUSE_PORT` and `MQTT_LAB_EARNIE_PORT`.

## Start

```powershell
.venv\Scripts\python.exe -m scripts.mqtt_lab
```

```powershell
docker compose --project-directory . -f docker/compose/mqtt-lab.yml up -d --build
```

The first command creates the folder `mqtt_lab/` with new passwords, the Earnie configuration and one year of consumption data that matches the load of the house. Git ignores the folder, wherever it is. The command stops without a change when the folder exists and is not empty. For another place use `--dir <folder>` and set `MQTT_LAB_DIR` to the same folder before `docker compose`. With `--tls` Earnie connects over TLS with a new self-signed certificate; the house stays on the port without TLS.

- House: <http://127.0.0.1:8096/>
- Earnie: <http://127.0.0.1:8509/>

Earnie needs internet access for market prices and the weather. The fallback of the house is already confirmed in the lab, so Earnie sends setpoints from the first run on. The first run can take a few minutes.

Stop and remove the containers and the stored messages of the broker:

```powershell
docker compose --project-directory . -f docker/compose/mqtt-lab.yml down -v
```

## Automated check

```powershell
.venv\Scripts\python.exe -m scripts.mqtt_lab_check
```

One command builds the images and runs five scenarios side by side against a real Mosquitto, each with containers, ports and a folder of its own; a running lab is not touched. It prints one line per step, `ok` or `FAIL`, and ends with exit code 0 only when every step passed. After that nothing is left. After a failure the containers are removed as well, but logs and lab passwords stay in the folder it names; delete it afterwards.

| Scenario | Checked |
| --- | --- |
| `outage` | Live cycle: setpoints arrive, act in the house and are acknowledged, the car waits and the heat pump is locked. State, plan and prices match their schemas. Earnie killed: `offline`, fallback of the house. Started again: until the first run only safe values are sent and applied, then control returns. Orderly end: safe values, plan and prices gone |
| `broker` | The same Live cycle over TLS. Broker restarted, and frozen for 75 s: fallback, then everything is current again |
| `switch` | Run on request of the house. Prices too large for the broker: refused and reported, the rest goes on. Publishing switched off: topics gone |
| `consumers` | Car and heat pump run as ordered and are acknowledged. Earnie killed: both on their safe values, the heat pump heats by itself. Started again: nothing old is sent, then both follow again |
| `refusals` | Wrong password, wrong certificate, TLS on a plain port, missing rights with an ACL file (silent) and with the dynamic security plugin of Mosquitto (reported) |

Name scenarios to run only those, e.g. `… mqtt_lab_check broker refusals`; `--no-build` uses the images as they are. It takes about three minutes with built images, a first build some minutes more. Requirements: Docker and internet access.

Run it by hand after a change to the MQTT code and before a release. It is no part of the test suite or of CI: it needs Docker and an image of more than 1 GB, waits for real time limits and depends on the weather service. The suite covers the same rules with a local test broker.

## Check by hand

1. The page of the house shows **Earnie steuert** and the last setpoints; column **Gerät** is the value the battery really uses.
2. **Lauf von Earnie anfordern** starts a run at once.
3. Stop Earnie hard: `docker kill earnie-mqtt-lab-earnie`. The house shows **Rückfall aktiv**, and the battery regulates by itself again.
4. EHAL-Com of the lab Earnie shows the received values, wrong formats and the acknowledged setpoints.
5. **Haus jetzt** shows wallbox, car, heat pump and store. Set **Ladestand des Autos**, **Auto fertig um** or **Temperatur im Wärmespeicher** and request a run to see how the plan reacts.
6. State, plan and prices: tick **Zustand und Plan veröffentlichen** and **Preise veröffentlichen** on the Smarthome-Backend page of the lab Earnie and request a run. `earnie/plan`, `earnie/state/#` and `earnie/price/#` then hold retained messages; after a hard stop `earnie/status` is `offline`, after unticking the topics are empty.

## Wallbox and heat pump

| Setpoint | Effect in the house | Safe value |
| --- | --- | --- |
| `evcs.garage.set_evcs_mode` | `0` off, `1` charge with PV surplus only, `2` charge with the set current | `1` |
| `evcs.garage.set_evcs_max_current` | Upper limit in A; at most 16 A, below 6 A the car does not charge | `16` |
| `heatpump.wp.set_enable` | `0` locks the heat pump, `1` releases it | `1` |
| `heatpump.wp.set_sg_ready_state` | `1` locks the heat pump, also with a target (Earnie does not send it), `2` own setpoint, `3` own setpoint plus boost or the target, `4` up to the highest temperature | `2` |
| `heatpump.wp.set_temperature_heat_storage_target` | Charge target in °C; the heat pump starts below target − tolerance and stops at target + tolerance; `0` = none | `0` |

The safe values of mode, current and enable depend on the plant: change `fallback_mode`, `fallback_current_a` and `fallback_enable` in `house.json` of the lab folder and restart the house. The check expects the values above. Without the block `wallbox` or `heat_pump` the house does not have that device; then switch its signals off in Earnie, too.

| Event (`POST /api/events`, JSON) | Fields | Effect |
| --- | --- | --- |
| `connect_car` | `active` | Plug the car in or out |
| `set_car_soc`, `set_car_limit` | `soc_pct` | Charge level or charge limit of the car |
| `set_ready_by` | `time`: `HH:MM` or empty | Ready-by time, sent as text such as `Morgen, 07:00`; empty = none |
| `set_store_temperature` | `temp_c` | Temperature of the heat store |

## Faults

Every fault is on the page of the house, in the script API and in a schedule. Open the page by IP address or local host name; public host names are refused.

| Event (`POST /api/events`, JSON) | Fields | Effect |
| --- | --- | --- |
| `mqtt_silence` | `signal`, `active` | The signal is not sent |
| `mqtt_format` | `signal`, `format`: `unit`, `comma`, `normal` | Value with a unit (`3.20 kW`) or with a decimal comma |
| `mqtt_retain` | `signal`, `active` | Values are stored on the broker; Earnie gets them after its next connect |
| `mqtt_ack` | `mode`: `off`, `late`, `normal`; `seconds` with `late` | Acknowledgements are missing or late. `normal` sends the waiting ones at once, `off` drops them |
| `mqtt_ignore_setpoints` | `active` | All devices regulate by themselves, whatever Earnie sends |
| `mqtt_disconnect` | `seconds` (0 ends it) | The house leaves the broker |
| `mqtt_request_run` | – | The house asks Earnie for a run |

`signal` is an EHAL ID or `all`. The other events of the simulator work too: `set_soc`, `clouds`, `extra_load`, `network_outage` (the device does not answer, the smarthome does), `device_restart`, `reject_writes`. The last three concern the inverter with its battery and meter, not wallbox and heat pump.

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

- Energy counters, the charge levels of battery and car, the store temperature and the minimum charge level start again when the container of the house restarts.
- A value stored by `mqtt_retain` stays on the broker when the house restarts before the fault ends. Switch the fault on and off again, or remove the volume of the broker with `down -v`.
- The house has no feed-in limit (`set_grid_export_power_limit`), so the lab configuration does not activate that signal.
- One wallbox with one car, assigned to each other; no heating rod, no hot-water tank and no room temperature.
- The house has a constant heat demand, Earnie plans with the weather. The store temperature therefore drifts from the plan and is corrected with every run.
