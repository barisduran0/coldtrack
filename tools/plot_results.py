"""Make charts and a summary table from the CSV files in tools/results/.

    python tools/plot_results.py
"""

import csv
import os
import statistics as st

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")

BLUE, ORANGE = "#257de0", "#f47230"   # reliable / naive (also crash / network loss in E1)
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"

plt.rcParams.update({
    "font.size": 10, "axes.edgecolor": INK2, "axes.labelcolor": INK, "xtick.color": INK2,
    "ytick.color": INK2, "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID, "grid.linewidth": 0.8,
    "axes.axisbelow": True, "legend.frameon": False, "figure.dpi": 150,
})


def read(name):
    path = os.path.join(RES, name)
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


def fnum(v):
    return float(v) if v not in ("", None) else None


def pct(values, p):
    s = sorted(values)
    k = (len(s) - 1) * p / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def save(fig, name):
    fig.tight_layout()
    fig.savefig(os.path.join(RES, name))
    plt.close(fig)
    print("wrote", os.path.join(RES, name))


summary = ["# ColdTrack experiment results", ""]

# ---------------- E1 ----------------
rows = read("e1_offline_detection.csv")
if rows:
    summary += ["## E1 Offline detection time", "",
                "| Mode | Keep-alive (s) | Failure | Runs | Detected | Mean (s) | Min (s) | Max (s) | 1.5 x keep-alive (s) |",
                "|---|---|---|---|---|---|---|---|---|"]
    groups = {}
    for r in rows:
        groups.setdefault((r["mode"], int(r["keepalive_s"]), r["failure"]), []).append(r)
    for (mode, ka, fail), rs in sorted(groups.items(), key=lambda x: (x[0][0] != "reliable", x[0][1], x[0][2])):
        vals = [fnum(r["detection_s"]) for r in rs if r["detected"] == "True"]
        summary.append(f"| {mode} | {ka} | {fail} | {len(rs)} | {len(vals)}/{len(rs)} | "
                       + (f"{st.mean(vals):.2f} | {min(vals):.2f} | {max(vals):.2f}" if vals else "- | - | -")
                       + f" | {1.5 * ka:g} |")
    summary.append("")

    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    kas = [10, 30, 60]
    w = 0.34
    for i, (fail, color, label) in enumerate([("kill", BLUE, "Crash (docker kill)"),
                                              ("disconnect", ORANGE, "Network loss (network disconnect)")]):
        means = []
        for j, ka in enumerate(kas):
            vals = [fnum(r["detection_s"]) for r in groups.get(("reliable", ka, fail), []) if r["detected"] == "True"]
            m = st.mean(vals) if vals else 0
            means.append(m)
            x = j + (i - 0.5) * w
            ax.bar(x, m, w * 0.92, color=color, label=label if j == 0 else None)
            ax.scatter([x] * len(vals), vals, s=12, color=INK, zorder=3, linewidths=0)
            top = max(vals) if vals else 0
            ax.annotate(f"{m:.2f} s" if m < 1 else f"{m:.1f} s", (x, top), xytext=(0, 4), textcoords="offset points",
                        ha="center", fontsize=8, color=INK)
    for j, ka in enumerate(kas):
        ax.hlines(1.5 * ka, j - 0.4, j + 0.4, colors=INK2, linestyles="--", linewidth=1)
    ax.plot([], [], ls="--", color=INK2, lw=1, label="1.5 × keep-alive (broker timeout in the standard)")
    ax.set_xticks(range(len(kas)), [f"{k} s" for k in kas])
    ax.set_xlabel("Keep-alive interval")
    ax.set_ylabel("Time until 'offline' (s)")
    ax.set_title("E1: offline detection time, reliable mode (dots = single runs)", fontsize=10, color=INK, loc="left")
    ax.set_ylim(0, 105)
    ax.legend(fontsize=8, loc="upper left")
    save(fig, "fig_e1_offline_detection.png")

# ---------------- E2 ----------------
rows = read("e2_outage_delivery.csv")
cmds = read("e2_outage_commands.csv")
if rows:
    summary += ["## E2 Commands sent during a 30 s network outage", "",
                "| Mode | Runs | Commands per run | Delivered (mean %) | Min % | Max % | Time to deliver all after reconnect (mean s) |",
                "|---|---|---|---|---|---|---|"]
    fig, ax = plt.subplots(figsize=(4.6, 3.4))
    for i, (mode, color) in enumerate([("naive", ORANGE), ("reliable", BLUE)]):
        rs = [r for r in rows if r["mode"] == mode]
        vals = [fnum(r["delivery_rate_pct"]) for r in rs]
        lat = [fnum(r["all_acked_after_reconnect_s"]) for r in rs if r["all_acked_after_reconnect_s"]]
        summary.append(f"| {mode} | {len(rs)} | {rs[0]['commands_sent']} | {st.mean(vals):.1f} | {min(vals):.0f} | "
                       f"{max(vals):.0f} | {st.mean(lat):.2f} |" if lat else
                       f"| {mode} | {len(rs)} | {rs[0]['commands_sent']} | {st.mean(vals):.1f} | {min(vals):.0f} | {max(vals):.0f} | - |")
        m = st.mean(vals)
        ax.bar(i, m, 0.55, color=color)
        ax.scatter([i] * len(vals), vals, s=12, color=INK, zorder=3, linewidths=0)
        ax.annotate(f"{m:.0f} %", (i, m), xytext=(0, 3), textcoords="offset points", ha="center", color=INK)
    ax.set_xticks([0, 1], ["Naive\n(QoS 0, clean session)", "Reliable\n(QoS 1, persistent session)"])
    ax.set_ylim(0, 110)
    ax.set_ylabel("Commands delivered and acknowledged (%)")
    ax.set_title("E2: 20 commands during a 30 s outage", fontsize=10, color=INK, loc="left")
    save(fig, "fig_e2_outage_delivery.png")
    summary.append("")

# ---------------- E3 ----------------
rows = read("e3_ack_latency.csv")
nd = read("e3_ack_latency_nodelay.csv")   # second run with set_tcp_nodelay true in mosquitto.conf
if rows:
    def col(rs, mode, key):
        return [fnum(r[key]) for r in rs if r["mode"] == mode and r[key]]
    series = [("Broker PUBACK\n(reliable)", col(rows, "reliable", "broker_puback_ms"), BLUE, len(col(rows, "reliable", "device_ack_ms"))),
              ("Device ACK\n(reliable)", col(rows, "reliable", "device_ack_ms"), BLUE, sum(r["mode"] == "reliable" for r in rows)),
              ("Device ACK\n(naive)", col(rows, "naive", "device_ack_ms"), ORANGE, sum(r["mode"] == "naive" for r in rows))]
    if nd:
        series.append(("Device ACK (reliable,\nTCP_NODELAY on)", col(nd, "reliable", "device_ack_ms"), BLUE,
                       sum(r["mode"] == "reliable" for r in nd)))
    summary += ["## E3a Acknowledgement latency in normal operation", "",
                "Rows marked TCP_NODELAY come from a second run with `set_tcp_nodelay true` in mosquitto.conf.", "",
                "| Measurement | Commands | Received | Mean (ms) | Median (ms) | 95th percentile (ms) | Max (ms) |",
                "|---|---|---|---|---|---|---|"]
    extra = []
    if nd:
        extra = [("Broker PUBACK (reliable, TCP_NODELAY on)", col(nd, "reliable", "broker_puback_ms"), sum(r["mode"] == "reliable" for r in nd)),
                 ("Device ACK (naive, TCP_NODELAY on)", col(nd, "naive", "device_ack_ms"), sum(r["mode"] == "naive" for r in nd))]
    for label, vals, n in [(a.replace(chr(10), " "), b, d) for a, b, _, d in series] + extra:
        summary.append(f"| {label} | {n} | {len(vals)} | {st.mean(vals):.1f} | "
                       f"{st.median(vals):.1f} | {pct(vals, 95):.1f} | {max(vals):.1f} |")
    summary.append("")
    fig, ax = plt.subplots(figsize=(6.4, 3.5))
    bp = ax.boxplot([s[1] for s in series], widths=0.45, patch_artist=True, showfliers=True,
                    medianprops={"color": INK, "linewidth": 1.5},
                    flierprops={"marker": "o", "markersize": 3, "markerfacecolor": INK2, "markeredgecolor": "none"})
    for patch, (_, _, color, _) in zip(bp["boxes"], series):
        patch.set_facecolor(color)
        patch.set_alpha(0.85)
        patch.set_edgecolor(INK2)
    for i, (_, vals, _, _) in enumerate(series, start=1):
        ax.annotate(f"median {st.median(vals):.1f} ms", (i, max(vals)), xytext=(0, 4),
                    textcoords="offset points", ha="center", fontsize=8, color=INK)
    ax.set_xticks(range(1, len(series) + 1), [s[0] for s in series], fontsize=8)
    ax.set_ylim(0, 58)
    ax.set_ylabel("Latency after sending (ms)")
    ax.set_title("E3: broker acknowledgement vs device acknowledgement (100 commands each)", fontsize=10, color=INK, loc="left")
    save(fig, "fig_e3_ack_latency.png")

rows = read("e3_crash_after_receive.csv")
if rows:
    summary += ["## E3b Device crashes after receiving a command (before applying it)", "",
                "| Mode | Runs | Broker PUBACK received | Device ACK within 10 s | Shown as UNCONFIRMED | Offline status seen | Command recovered after restart | Mean recovery time after restart (s) |",
                "|---|---|---|---|---|---|---|---|"]
    for mode in ("reliable", "naive"):
        rs = [r for r in rows if r["mode"] == mode]
        if not rs:
            continue
        c = lambda k: f"{sum(r[k] == 'True' for r in rs)}/{len(rs)}"  # noqa: E731
        late = [fnum(r["late_ack_after_restart_s"]) for r in rs if r["late_ack_after_restart_s"]]
        summary.append(f"| {mode} | {len(rs)} | {c('broker_puback')} | {c('device_ack_within_10s')} | "
                       f"{c('flagged_unconfirmed')} | {c('offline_status_seen')} | {c('recovered_after_restart')} | "
                       f"{(f'{st.mean(late):.2f}') if late else '-'} |")
    summary.append("")

# ---------------- E4 ----------------
rows = read("e4_retained_state.csv")
if rows:
    summary += ["## E4 State after a restart (retained messages)", "",
                "| Mode | Runs | Restarted device got its configuration | Mean delay after start (s) | New backend got status at once | New backend got configuration at once |",
                "|---|---|---|---|---|---|"]
    for mode in ("naive", "reliable"):
        rs = [r for r in rows if r["mode"] == mode]
        c = lambda k: f"{sum(r[k] == 'True' for r in rs)}/{len(rs)}"  # noqa: E731
        d = [fnum(r["config_delay_after_start_s"]) for r in rs if r["config_delay_after_start_s"]]
        summary.append(f"| {mode} | {len(rs)} | {c('device_got_config')} | {(f'{st.mean(d):.2f}') if d else '-'} | "
                       f"{c('new_backend_got_status')} | {c('new_backend_got_config')} |")
    summary.append("")

with open(os.path.join(RES, "summary.md"), "w") as f:
    f.write("\n".join(summary))
print("wrote", os.path.join(RES, "summary.md"))
