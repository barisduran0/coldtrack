# ColdTrack

Reliable MQTT-based cold-chain monitoring with end-to-end command acknowledgement.
CMP764 Next Generation IoT Applications, Fall 2026, application project (Barış Duran).

Three simulated refrigerators publish their temperature over MQTT, receive commands, and confirm each command with a device-level acknowledgement. A Node-RED dashboard shows temperatures, online/offline status and, for each command, both the broker acknowledgement (PUBACK) and the device acknowledgement. The whole system runs in Docker on one computer; no hardware is needed.

## Requirements

- Docker Desktop (Windows or macOS) or Docker Engine with the Compose plugin (Linux)
- Free ports 1880 (dashboard) and 1883 (MQTT broker)

## Start

```bash
docker compose up -d --build
```

Open the dashboard at http://localhost:1880/ui and the Node-RED editor at http://localhost:1880.

Stop everything and delete the broker's stored sessions:

```bash
docker compose down -v
```

## Configuration

Settings are in `.env`:

| Setting | Values | Meaning |
| --- | --- | --- |
| `MODE` | `reliable` (default) or `naive` | reliable: QoS 1, persistent session, Last Will, retained status and configuration. naive: QoS 0, clean session, no Last Will, nothing retained. |
| `KEEPALIVE` | seconds, default `10` | MQTT keep-alive of the refrigerators. The broker treats a silent client as disconnected after 1.5 × keep-alive. |

After changing `.env`, run `docker compose down -v` and `docker compose up -d` again.

## Components

| Folder | Component |
| --- | --- |
| `mosquitto/` | Eclipse Mosquitto 2.0 broker configuration (persistence on, up to 1000 queued messages per offline client, TCP_NODELAY on) |
| `fridge/` | Simulated refrigerator (Python 3.12, Eclipse Paho MQTT 2.1). One container per device. |
| `nodered/` | Node-RED 4.0 with node-red-dashboard 3.6: dashboard, command form, command tracking |

## MQTT topics

| Topic | Direction | Reliable mode | Payload (JSON) |
| --- | --- | --- | --- |
| `coldtrack/{id}/telemetry` | device → backend | QoS 0 | `device, temp, setpoint, alarm, ts` |
| `coldtrack/{id}/status` | device → backend | QoS 1, retained, Last Will | `device, status (online/offline), ts` |
| `coldtrack/{id}/config` | backend → device | QoS 1, retained | `interval, alarm_low, alarm_high` |
| `coldtrack/{id}/cmd` | backend → device | QoS 1 | `cmd_id, action (set_setpoint), value, ts` |
| `coldtrack/{id}/ack` | device → backend | QoS 1 | `device, cmd_id, result, duplicate, sent_ts, received_ts, ts` |

A command is shown as `confirmed` when the device acknowledgement arrives, `UNCONFIRMED` when none arrives within 10 s, and `confirmed (late)` when it arrives after that.

## Simulating failures

```bash
# Network loss (like a dropped mobile link): the broker notices only after 1.5 × keep-alive
docker network disconnect coldtrack_iot coldtrack-fridge2-1
docker network connect coldtrack_iot coldtrack-fridge2-1

# Device crash: the connection closes at once, the broker notices immediately
docker kill coldtrack-fridge2-1
docker start coldtrack-fridge2-1
```

Example in reliable mode: disconnect fridge2, send it a new setpoint from the dashboard, wait 20 s, then reconnect it. The dashboard shows fridge2 as offline within about 15 s, marks the command `UNCONFIRMED` after 10 s, and changes it to `confirmed (late)` when fridge2 comes back and applies the queued command. In naive mode the same command is lost and fridge2 never appears offline.

## Reproducing the experiments (E1–E4)

The experiment runner plays the role of the backend. It starts short-lived experiment refrigerators as extra containers on the ColdTrack network, injects failures with Docker commands, sends commands and writes every measured time to CSV files. It needs Python 3.10 or newer on the host and the `docker` command.

```bash
docker compose up -d --build            # the broker must be running (the dashboard is optional)
pip install -r tools/requirements.txt   # paho-mqtt and matplotlib
python tools/run_experiments.py         # all experiments, 5 repetitions (about 40 minutes)
python tools/run_experiments.py --quick # 2 repetitions (about 12 minutes)
python tools/run_experiments.py --only e2 e3
python tools/plot_results.py            # charts (PNG) and summary.md from the CSV files
```

| Experiment | What is measured | Output |
| --- | --- | --- |
| E1 Offline detection | Time from failure to the `offline` status message; keep-alive 10, 30, 60 s; crash (`docker kill`) vs network loss (`docker network disconnect`); reliable vs naive | `e1_offline_detection.csv`, `fig_e1_offline_detection.png` |
| E2 Commands during an outage | 20 commands sent during a 30 s network outage; share delivered and acknowledged after reconnection | `e2_outage_delivery.csv`, `e2_outage_commands.csv`, `fig_e2_outage_delivery.png` |
| E3 End-to-end confirmation | (a) broker PUBACK latency vs device acknowledgement latency, 100 commands per mode; (b) a device that crashes after receiving a command (`CRASH_ON_CMD=1`), then restarts | `e3_ack_latency.csv`, `e3_crash_after_receive.csv`, `fig_e3_ack_latency.png` |
| E4 State after restart | Does a restarted device get its retained configuration, and does a new backend see device status at once? | `e4_retained_state.csv` |

Results are written to `tools/results/`. The results used in the report are included in that folder. No external dataset is used: all test data (temperatures, commands, failures) is generated by the simulator and the runner.

Note on E3: `mosquitto/config/mosquitto.conf` contains `set_tcp_nodelay true`. The main run in `tools/results/` (`e3_ack_latency.csv`) was made without this line, and `e3_ack_latency_nodelay.csv` with it. To repeat the run without it, put a `#` in front of the line and run `docker compose restart mosquitto`.

Settings for the runner (environment variables): `COLDTRACK_BROKER` (default `localhost`), `COLDTRACK_PORT` (`1883`), `COLDTRACK_NETWORK` (`coldtrack_iot`).

## Repository layout

```
docker-compose.yml        broker, three refrigerators, dashboard
.env                      MODE and KEEPALIVE
mosquitto/config/         broker configuration
fridge/                   simulated refrigerator (Python)
nodered/                  dashboard flows
tools/run_experiments.py  experiment runner (E1-E4)
tools/plot_results.py     charts and summary table
tools/results/            CSV files, charts and summary of the reported run
docs/                     screenshots
```

## License and credits

Uses Eclipse Mosquitto, Eclipse Paho MQTT Python client, Node-RED and node-red-dashboard (all open source, pulled as Docker images or packages at build time). Parts of the code were written with the help of an AI assistant (Claude); see the AI-use statement in the project report.
