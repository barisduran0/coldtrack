"""ColdTrack experiment runner (experiments E1-E4).

The runner plays the role of the backend: it connects to the Mosquitto broker
on localhost:1883, starts short-lived experiment refrigerators as Docker
containers on the ColdTrack network, injects failures with Docker commands,
sends commands and writes every measured time to CSV files in tools/results/.

Run it from the coldtrack folder after "docker compose up -d --build":

    pip install -r tools/requirements.txt
    python tools/run_experiments.py            # all experiments, full repetitions (~40 min)
    python tools/run_experiments.py --quick    # fewer repetitions (~10 min)
    python tools/run_experiments.py --only e2 e3
    python tools/plot_results.py               # charts + summary from the CSV files

Experiments
  E1 offline detection : time from failure to the "offline" status message,
                         keep-alive 10/30/60 s, crash (docker kill) vs
                         network loss (docker network disconnect).
  E2 outage delivery   : 20 commands sent during a 30 s network outage,
                         share delivered and acknowledged after reconnection.
  E3 confirmation      : (a) broker PUBACK latency vs device ACK latency in
                         normal operation; (b) a device that crashes after
                         receiving a command: does the backend notice, and is
                         the command recovered after a restart?
  E4 retained state    : does a restarted device get its configuration, and
                         does a restarted backend see device status, at once?
"""

import argparse
import csv
import json
import os
import random
import subprocess
import sys
import threading
import time
import uuid

import paho.mqtt.client as mqtt

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
RESULTS = os.path.join(HERE, "results")
IMAGE = "coldtrack-fridge-exp"
NETWORK = os.getenv("COLDTRACK_NETWORK", "coldtrack_iot")
BROKER = os.getenv("COLDTRACK_BROKER", "localhost")
PORT = int(os.getenv("COLDTRACK_PORT", "1883"))
RUN_TAG = uuid.uuid4().hex[:4]  # keeps device IDs unique between runs


def now_ms():
    return time.time() * 1000.0


def log(msg):
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def sh(*args, check=True):
    """Run a docker command and return its output."""
    res = subprocess.run(list(args), capture_output=True, text=True)
    if check and res.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} failed: {res.stderr.strip()}")
    return res.stdout.strip()


# --------------------------------------------------------------------------
# Backend MQTT client: records every status and ack message with its arrival time
# --------------------------------------------------------------------------
class Backend:
    def __init__(self):
        self.lock = threading.Lock()
        self.events = []            # (arrival_ms, kind, device, payload)
        self.pubacks = {}           # mid -> arrival_ms
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=f"exp-backend-{RUN_TAG}", clean_session=True)
        self.client.on_message = self._on_message
        self.client.on_publish = self._on_publish
        self.client.connect(BROKER, PORT, keepalive=30)
        self.client.subscribe([("coldtrack/+/status", 1), ("coldtrack/+/ack", 1)])
        self.client.loop_start()
        time.sleep(1)

    def _on_message(self, client, userdata, msg):
        t = now_ms()
        try:
            payload = json.loads(msg.payload.decode())
        except ValueError:
            return
        parts = msg.topic.split("/")
        with self.lock:
            self.events.append((t, parts[2], parts[1], payload))

    def _on_publish(self, client, userdata, mid, reason_code, properties):
        with self.lock:
            self.pubacks[mid] = now_ms()

    def wait_for(self, predicate, timeout, since=0.0):
        """Wait until an event after `since` matches predicate; return its arrival time or None."""
        end = time.time() + timeout
        while time.time() < end:
            with self.lock:
                for t, kind, dev, p in self.events:
                    if t >= since and predicate(kind, dev, p):
                        return t
            time.sleep(0.02)
        return None

    def status_time(self, device, value, since, timeout):
        return self.wait_for(lambda k, d, p: k == "status" and d == device and p.get("status") == value,
                             timeout, since)

    def acks(self, device):
        with self.lock:
            return [(t, p) for t, k, d, p in self.events if k == "ack" and d == device]

    def send_cmd(self, device, qos, value=None, action="set_setpoint"):
        cmd_id = uuid.uuid4().hex[:8]
        sent = now_ms()
        body = {"cmd_id": cmd_id, "action": action, "value": value if value is not None else 5.0,
                "ts": int(sent)}
        with self.lock:  # hold the lock so the PUBACK callback cannot run before we know the mid
            info = self.client.publish(f"coldtrack/{device}/cmd", json.dumps(body), qos=qos)
            mid = info.mid
        return cmd_id, sent, mid

    def puback_time(self, mid):
        with self.lock:
            return self.pubacks.get(mid)

    def stop(self):
        self.client.loop_stop()
        self.client.disconnect()


# --------------------------------------------------------------------------
# Experiment devices
# --------------------------------------------------------------------------
def device_name(device):
    return f"ct-exp-{device}"


def start_device(device, mode, keepalive=10, crash=False):
    name = device_name(device)
    sh("docker", "rm", "-f", name, check=False)
    sh("docker", "run", "-d", "--name", name, "--network", NETWORK,
       "-e", f"DEVICE_ID={device}", "-e", f"MODE={mode}", "-e", f"KEEPALIVE={keepalive}",
       "-e", f"CRASH_ON_CMD={'1' if crash else '0'}", IMAGE)
    return name


def remove_device(device):
    sh("docker", "rm", "-f", device_name(device), check=False)


def start_and_wait_online(backend, device, mode, keepalive=10, crash=False, timeout=30):
    since = now_ms()
    start_device(device, mode, keepalive, crash)
    t = backend.status_time(device, "online", since, timeout)
    if t is None:
        raise RuntimeError(f"{device} did not come online")
    time.sleep(1.0)  # let the device finish subscribing
    return t


def disconnect_network(device):
    sh("docker", "network", "disconnect", NETWORK, device_name(device))


def connect_network(device):
    sh("docker", "network", "connect", NETWORK, device_name(device))


def write_csv(name, rows):
    os.makedirs(RESULTS, exist_ok=True)
    path = os.path.join(RESULTS, name)
    if not rows:
        return
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    log(f"wrote {path} ({len(rows)} rows)")


# --------------------------------------------------------------------------
# E1: offline detection time
# --------------------------------------------------------------------------
def e1(backend, reps):
    rows = []
    plan = [("reliable", k, f) for k in (10, 30, 60) for f in ("kill", "disconnect")]
    plan += [("naive", 10, f) for f in ("kill", "disconnect")]
    for mode, ka, failure in plan:
        n = reps if mode == "reliable" else max(2, reps // 2)
        for r in range(1, n + 1):
            dev = f"e1-{mode[0]}{ka}{failure[0]}-{RUN_TAG}-{r}"
            start_and_wait_online(backend, dev, mode, ka)
            time.sleep(random.uniform(0, 5))  # failure at a random point of the telemetry cycle
            t_fail = now_ms()
            if failure == "kill":
                sh("docker", "kill", device_name(dev))
            else:
                disconnect_network(dev)
            timeout = 1.5 * ka + 30 if mode == "reliable" else 3 * ka + 15
            t_off = backend.status_time(dev, "offline", t_fail, timeout)
            detected = t_off is not None
            secs = round((t_off - t_fail) / 1000, 3) if detected else ""
            rows.append({"mode": mode, "keepalive_s": ka, "failure": failure, "rep": r,
                         "detected": detected, "detection_s": secs,
                         "bound_1_5x_keepalive_s": 1.5 * ka, "timeout_s": timeout})
            log(f"E1 {mode} ka={ka} {failure} rep {r}: {'%.2f s' % float(secs) if detected else 'NOT detected'}")
            remove_device(dev)
    write_csv("e1_offline_detection.csv", rows)


# --------------------------------------------------------------------------
# E2: commands sent during a 30 s outage
# --------------------------------------------------------------------------
def e2(backend, reps, n_cmds=20, outage=30.0, after=30.0):
    rows, cmds = [], []
    for mode in ("naive", "reliable"):
        qos = 1 if mode == "reliable" else 0
        for r in range(1, reps + 1):
            dev = f"e2-{mode[0]}-{RUN_TAG}-{r}"
            start_and_wait_online(backend, dev, mode, 10)
            t0 = now_ms()
            disconnect_network(dev)
            sent = []
            gap = outage / n_cmds
            for i in range(n_cmds):
                time.sleep(gap * 0.5 if i == 0 else gap)
                cid, ts, _ = backend.send_cmd(dev, qos, value=round(3 + i * 0.1, 1))
                sent.append((cid, ts))
            time.sleep(max(0.0, outage - (now_ms() - t0) / 1000))
            t_reconnect = now_ms()
            connect_network(dev)
            time.sleep(after)
            acked = {}
            for t, p in backend.acks(dev):
                acked.setdefault(p.get("cmd_id"), t)
            delivered = sum(1 for cid, _ in sent if cid in acked)
            for i, (cid, ts) in enumerate(sent):
                ta = acked.get(cid)
                cmds.append({"mode": mode, "rep": r, "cmd_no": i + 1, "cmd_id": cid,
                             "sent_after_outage_start_s": round((ts - t0) / 1000, 2),
                             "acked": ta is not None,
                             "ack_after_reconnect_s": round((ta - t_reconnect) / 1000, 3) if ta else ""})
            late = [acked[c] for c, _ in sent if c in acked]
            rows.append({"mode": mode, "rep": r, "commands_sent": n_cmds, "delivered_acked": delivered,
                         "delivery_rate_pct": round(100 * delivered / n_cmds, 1),
                         "all_acked_after_reconnect_s": round((max(late) - t_reconnect) / 1000, 3) if late else ""})
            log(f"E2 {mode} rep {r}: {delivered}/{n_cmds} delivered")
            remove_device(dev)
    write_csv("e2_outage_delivery.csv", rows)
    write_csv("e2_outage_commands.csv", cmds)


# --------------------------------------------------------------------------
# E3: broker PUBACK vs device ACK
# --------------------------------------------------------------------------
def e3(backend, n_latency, crash_reps, ack_timeout=10.0):
    rows = []
    for mode in ("reliable", "naive"):
        qos = 1 if mode == "reliable" else 0
        dev = f"e3a-{mode[0]}-{RUN_TAG}"
        start_and_wait_online(backend, dev, mode, 10)
        for i in range(n_latency):
            cid, ts, mid = backend.send_cmd(dev, qos, value=round(4 + (i % 10) * 0.1, 1))
            t_ack = backend.wait_for(lambda k, d, p: k == "ack" and p.get("cmd_id") == cid, ack_timeout, ts)
            t_pub = backend.puback_time(mid) if qos == 1 else None
            rows.append({"mode": mode, "cmd_no": i + 1, "cmd_id": cid,
                         "broker_puback_ms": round(t_pub - ts, 2) if t_pub else "",
                         "device_ack_ms": round(t_ack - ts, 2) if t_ack else "",
                         "confirmed": t_ack is not None})
            time.sleep(0.2)
        log(f"E3a {mode}: {n_latency} commands done")
        remove_device(dev)
    write_csv("e3_ack_latency.csv", rows)

    rows = []
    for mode in ("reliable", "naive"):
        qos = 1 if mode == "reliable" else 0
        for r in range(1, crash_reps + 1):
            dev = f"e3b-{mode[0]}-{RUN_TAG}-{r}"
            start_and_wait_online(backend, dev, mode, 10, crash=True)
            cid, ts, mid = backend.send_cmd(dev, qos, value=7.0)
            t_ack = backend.wait_for(lambda k, d, p: k == "ack" and p.get("cmd_id") == cid, ack_timeout, ts)
            time.sleep(0.5)
            t_pub = backend.puback_time(mid) if qos == 1 else None
            t_off = backend.status_time(dev, "offline", ts, 1)
            # Restart the same device without the crash flag: is the command recovered?
            t_restart = now_ms()
            start_device(dev, mode, 10, crash=False)
            t_late = backend.wait_for(lambda k, d, p: k == "ack" and p.get("cmd_id") == cid, 20, ts)
            rows.append({"mode": mode, "rep": r, "cmd_id": cid,
                         "broker_puback": t_pub is not None,
                         "device_ack_within_10s": t_ack is not None,
                         "flagged_unconfirmed": mode == "reliable" and t_ack is None,  # naive dashboard has no ack tracking
                         "offline_status_seen": t_off is not None,
                         "recovered_after_restart": t_late is not None,
                         "late_ack_after_restart_s": round((t_late - t_restart) / 1000, 3) if t_late else ""})
            log(f"E3b {mode} rep {r}: puback={t_pub is not None} ack={t_ack is not None} recovered={t_late is not None}")
            remove_device(dev)
    write_csv("e3_crash_after_receive.csv", rows)


# --------------------------------------------------------------------------
# E4: retained configuration and status after restarts
# --------------------------------------------------------------------------
def container_log_delay(name, text, timeout=10):
    """Seconds from container start until a log line containing `text`, or None."""
    started = sh("docker", "inspect", "-f", "{{.State.StartedAt}}", name)
    end = time.time() + timeout
    while time.time() < end:
        out = sh("docker", "logs", "-t", name, check=False)
        for line in out.splitlines():
            if text in line:
                return iso_diff(started, line.split(" ", 1)[0])
        time.sleep(0.2)
    return None


def iso_ts(s):
    from datetime import datetime
    s = s.rstrip("Z")
    if "." in s:
        head, frac = s.split(".")
        s = f"{head}.{frac[:6]}"
    else:
        s += ".0"
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S.%f").timestamp()


def iso_diff(a, b):
    return round(iso_ts(b) - iso_ts(a), 3)


def e4(backend, reps):
    rows = []
    for mode in ("naive", "reliable"):
        qos, retain = (1, True) if mode == "reliable" else (0, False)
        for r in range(1, reps + 1):
            dev = f"e4-{mode[0]}-{RUN_TAG}-{r}"
            # 1. the backend publishes a configuration while the device is not running
            cfg = json.dumps({"interval": 5, "alarm_low": 2.5, "alarm_high": 7.5})
            backend.client.publish(f"coldtrack/{dev}/config", cfg, qos=qos, retain=retain).wait_for_publish(5)
            time.sleep(0.5)
            # 2. the device (re)starts: does it get the configuration without a new publish?
            start_and_wait_online(backend, dev, mode, 10)
            cfg_delay = container_log_delay(device_name(dev), "config applied", 10)
            # 3. a new backend (dashboard restart) connects: does it learn status and config at once?
            got = {}
            fresh = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"exp-fresh-{RUN_TAG}-{r}",
                                clean_session=True)
            fresh.on_message = lambda c, u, m: got.setdefault(m.topic.split("/")[2], now_ms())
            t_conn = now_ms()
            fresh.connect(BROKER, PORT, 30)
            fresh.subscribe([(f"coldtrack/{dev}/status", 1), (f"coldtrack/{dev}/config", 1)])
            fresh.loop_start()
            time.sleep(10)
            fresh.loop_stop()
            fresh.disconnect()
            rows.append({"mode": mode, "rep": r,
                         "device_got_config": cfg_delay is not None,
                         "config_delay_after_start_s": cfg_delay if cfg_delay is not None else "",
                         "new_backend_got_status": "status" in got,
                         "status_delay_ms": round(got["status"] - t_conn, 1) if "status" in got else "",
                         "new_backend_got_config": "config" in got})
            log(f"E4 {mode} rep {r}: device config={cfg_delay} status seen={'status' in got}")
            remove_device(dev)
            backend.client.publish(f"coldtrack/{dev}/config", b"", qos=1, retain=True)  # clear retained
            backend.client.publish(f"coldtrack/{dev}/status", b"", qos=1, retain=True)
    write_csv("e4_retained_state.csv", rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", choices=["e1", "e2", "e3", "e4"], default=["e1", "e2", "e3", "e4"])
    ap.add_argument("--quick", action="store_true", help="fewer repetitions")
    ap.add_argument("--no-build", action="store_true", help="use the existing coldtrack-fridge-exp image")
    args = ap.parse_args()
    reps = 2 if args.quick else 5

    if not args.no_build:
        log("building the experiment refrigerator image")
        sh("docker", "build", "-q", "-t", IMAGE, os.path.join(ROOT, "fridge"))
    sh("docker", "network", "inspect", NETWORK)  # fails early if the stack is not running
    backend = Backend()
    try:
        if "e1" in args.only:
            e1(backend, reps)
        if "e2" in args.only:
            e2(backend, reps)
        if "e3" in args.only:
            e3(backend, 30 if args.quick else 100, reps)
        if "e4" in args.only:
            e4(backend, reps)
    finally:
        backend.stop()
        for name in sh("docker", "ps", "-aq", "--filter", "name=ct-exp-", check=False).split():
            sh("docker", "rm", "-f", name, check=False)
    log("done; now run: python tools/plot_results.py")


if __name__ == "__main__":
    sys.exit(main())
