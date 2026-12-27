# ColdTrack experiment results

## E1 Offline detection time

| Mode | Keep-alive (s) | Failure | Runs | Detected | Mean (s) | Min (s) | Max (s) | 1.5 x keep-alive (s) |
|---|---|---|---|---|---|---|---|---|
| reliable | 10 | disconnect | 5 | 5/5 | 16.27 | 13.32 | 19.18 | 15 |
| reliable | 10 | kill | 5 | 5/5 | 0.03 | 0.03 | 0.04 | 15 |
| reliable | 30 | disconnect | 5 | 5/5 | 46.64 | 43.80 | 48.16 | 45 |
| reliable | 30 | kill | 5 | 5/5 | 0.04 | 0.03 | 0.04 | 45 |
| reliable | 60 | disconnect | 5 | 5/5 | 91.61 | 89.90 | 93.73 | 90 |
| reliable | 60 | kill | 5 | 5/5 | 0.03 | 0.03 | 0.04 | 90 |
| naive | 10 | disconnect | 2 | 0/2 | - | - | - | 15 |
| naive | 10 | kill | 2 | 0/2 | - | - | - | 15 |

## E2 Commands sent during a 30 s network outage

| Mode | Runs | Commands per run | Delivered (mean %) | Min % | Max % | Time to deliver all after reconnect (mean s) |
|---|---|---|---|---|---|---|
| naive | 5 | 20 | 0.0 | 0 | 0 | - |
| reliable | 5 | 20 | 100.0 | 100 | 100 | 1.00 |

## E3a Acknowledgement latency in normal operation

Rows marked TCP_NODELAY come from a second run with `set_tcp_nodelay true` in mosquitto.conf.

| Measurement | Commands | Received | Mean (ms) | Median (ms) | 95th percentile (ms) | Max (ms) |
|---|---|---|---|---|---|---|
| Broker PUBACK (reliable) | 100 | 100 | 1.1 | 1.0 | 2.2 | 2.8 |
| Device ACK (reliable) | 100 | 100 | 43.6 | 43.6 | 45.6 | 48.5 |
| Device ACK (naive) | 100 | 100 | 2.1 | 1.5 | 3.4 | 35.9 |
| Device ACK (reliable, TCP_NODELAY on) | 100 | 100 | 1.8 | 1.6 | 2.8 | 6.1 |
| Broker PUBACK (reliable, TCP_NODELAY on) | 100 | 100 | 1.1 | 1.0 | 1.6 | 4.0 |
| Device ACK (naive, TCP_NODELAY on) | 100 | 100 | 1.8 | 1.5 | 3.2 | 4.0 |

## E3b Device crashes after receiving a command (before applying it)

| Mode | Runs | Broker PUBACK received | Device ACK within 10 s | Shown as UNCONFIRMED | Offline status seen | Command recovered after restart | Mean recovery time after restart (s) |
|---|---|---|---|---|---|---|---|
| reliable | 5 | 5/5 | 0/5 | 5/5 | 5/5 | 5/5 | 0.32 |
| naive | 5 | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 | - |

## E4 State after a restart (retained messages)

| Mode | Runs | Restarted device got its configuration | Mean delay after start (s) | New backend got status at once | New backend got configuration at once |
|---|---|---|---|---|---|
| naive | 5 | 0/5 | - | 0/5 | 0/5 |
| reliable | 5 | 5/5 | 0.26 | 5/5 | 5/5 |
