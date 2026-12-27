"""ColdTrack simulated refrigerator.

One instance = one virtual fridge. It publishes its temperature, listens for
commands and configuration, applies commands and answers with a device-level
acknowledgement (ACK).

Settings come from environment variables (see docker-compose.yml):
  DEVICE_ID      fridge1, fridge2, ...
  BROKER_HOST    broker host name (default: mosquitto)
  BROKER_PORT    default 1883
  MODE           "reliable" or "naive"
  KEEPALIVE      MQTT keep-alive in seconds (default 10)
  INTERVAL       seconds between temperature reports (default 5)
  SETPOINT       initial target temperature in C (default 5.0)
  CRASH_ON_CMD   if "1", the process exits right after receiving a command,
                 before applying or acknowledging it (used in experiment E3)

Topics (see report, Section 3.4):
  coldtrack/<id>/telemetry  device -> backend  temperature reports
  coldtrack/<id>/status     device -> backend  "online"/"offline" (retained + Last Will in reliable mode)
  coldtrack/<id>/config     backend -> device  thresholds, interval (retained in reliable mode)
  coldtrack/<id>/cmd        backend -> device  commands
  coldtrack/<id>/ack        device -> backend  acknowledgements
"""

import json
import os
import random
import signal
import sys
import threading
import time
from collections import deque

import paho.mqtt.client as mqtt

DEVICE_ID = os.getenv("DEVICE_ID", "fridge1")
BROKER_HOST = os.getenv("BROKER_HOST", "mosquitto")
BROKER_PORT = int(os.getenv("BROKER_PORT", "1883"))
MODE = os.getenv("MODE", "reliable").lower()
KEEPALIVE = int(os.getenv("KEEPALIVE", "10"))
CRASH_ON_CMD = os.getenv("CRASH_ON_CMD", "0") == "1"

RELIABLE = MODE == "reliable"
QOS = 1 if RELIABLE else 0
BASE = f"coldtrack/{DEVICE_ID}"

state = {
    "temp": float(os.getenv("SETPOINT", "5.0")) + random.uniform(-0.5, 0.5),
    "setpoint": float(os.getenv("SETPOINT", "5.0")),
    "interval": float(os.getenv("INTERVAL", "5")),
    "alarm_low": 2.0,
    "alarm_high": 8.0,
}
seen_cmd_ids = deque(maxlen=200)  # for ignoring duplicate deliveries (QoS 1 may deliver twice)
lock = threading.Lock()


def now_ms():
    return int(time.time() * 1000)


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} [{DEVICE_ID}] {msg}", flush=True)


def status_payload(value):
    return json.dumps({"device": DEVICE_ID, "status": value, "ts": now_ms()})


def on_connect(client, userdata, flags, reason_code, properties):
    if reason_code.is_failure:
        log(f"connect failed: {reason_code}")
        return
    log(f"connected (mode={MODE}, session_present={flags.session_present})")
    # Announce that we are online. Retained in reliable mode so that a
    # dashboard that starts later still sees the latest status.
    client.publish(f"{BASE}/status", status_payload("online"), qos=QOS, retain=RELIABLE)
    client.subscribe([(f"{BASE}/cmd", QOS), (f"{BASE}/config", QOS)])


def on_disconnect(client, userdata, flags, reason_code, properties):
    log(f"disconnected: {reason_code}")


def handle_config(payload):
    with lock:
        for key in ("interval", "alarm_low", "alarm_high"):
            if key in payload:
                state[key] = float(payload[key])
    log(f"config applied: interval={state['interval']} alarm={state['alarm_low']}..{state['alarm_high']}")


def handle_cmd(client, payload):
    received = now_ms()
    cmd_id = str(payload.get("cmd_id", ""))
    if CRASH_ON_CMD:
        log(f"cmd {cmd_id} received, simulating crash before applying it")
        os._exit(1)

    duplicate = cmd_id in seen_cmd_ids
    result = "ok"
    if not duplicate:
        seen_cmd_ids.append(cmd_id)
        action = payload.get("action")
        with lock:
            if action == "set_setpoint":
                state["setpoint"] = float(payload["value"])
            elif action == "ping":
                pass
            else:
                result = "error: unknown action"
        log(f"cmd {cmd_id} applied: {action} {payload.get('value', '')} -> {result}")
    else:
        log(f"cmd {cmd_id} duplicate, acknowledging again without re-applying")

    ack = {
        "device": DEVICE_ID,
        "cmd_id": cmd_id,
        "result": result,
        "duplicate": duplicate,
        "sent_ts": payload.get("ts"),
        "received_ts": received,
        "ts": now_ms(),
    }
    client.publish(f"{BASE}/ack", json.dumps(ack), qos=QOS)


def on_message(client, userdata, msg):
    try:
        payload = json.loads(msg.payload.decode() or "{}")
    except (ValueError, UnicodeDecodeError):
        log(f"ignored non-JSON message on {msg.topic}")
        return
    if msg.topic.endswith("/config"):
        handle_config(payload)
    elif msg.topic.endswith("/cmd"):
        handle_cmd(client, payload)


def simulate_step(dt):
    """Temperature drifts towards the setpoint with a little noise."""
    with lock:
        state["temp"] += (state["setpoint"] - state["temp"]) * min(1.0, 0.05 * dt) + random.gauss(0, 0.05)
        return round(state["temp"], 2)


def main():
    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=DEVICE_ID,          # fixed ID so the broker recognises us after a reconnect
        clean_session=not RELIABLE,   # reliable: persistent session, naive: clean session
        protocol=mqtt.MQTTv311,
    )
    if RELIABLE:
        # Last Will: published by the broker if we vanish without a clean DISCONNECT.
        client.will_set(f"{BASE}/status", status_payload("offline"), qos=1, retain=True)
    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=5)

    def stop(*_):
        log("stopping (clean disconnect, Last Will is NOT sent)")
        client.publish(f"{BASE}/status", status_payload("offline"), qos=QOS, retain=RELIABLE)
        client.disconnect()
        sys.exit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    while True:
        try:
            client.connect(BROKER_HOST, BROKER_PORT, keepalive=KEEPALIVE)
            break
        except OSError as exc:
            log(f"broker not reachable yet ({exc}), retrying in 2 s")
            time.sleep(2)
    client.loop_start()

    last = time.time()
    while True:
        time.sleep(state["interval"])
        t = time.time()
        temp = simulate_step(t - last)
        last = t
        with lock:
            alarm = not (state["alarm_low"] <= temp <= state["alarm_high"])
            body = {"device": DEVICE_ID, "temp": temp, "setpoint": state["setpoint"], "alarm": alarm, "ts": now_ms()}
        client.publish(f"{BASE}/telemetry", json.dumps(body), qos=0)


if __name__ == "__main__":
    main()
