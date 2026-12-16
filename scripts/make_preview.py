"""Renders docs/pipeline-preview.png from the analytics tables.

pip install matplotlib && DATABASE_URL=... python scripts/make_preview.py
"""

import os

import matplotlib
import psycopg

matplotlib.use("Agg")
from zoneinfo import ZoneInfo

import matplotlib.dates as md
import matplotlib.pyplot as plt

tz = ZoneInfo("America/Winnipeg")
c = psycopg.connect(os.environ.get("DATABASE_URL", "postgresql://iot:change-me@localhost:5432/iot"))
COL = {"sim-room-1": "#257de0", "sim-room-2": "#f47230"}
INK = "#1f1f1f"
SUB = "#6b6b6b"
GRID = "#e6e6e6"
plt.rcParams.update(
    {
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "axes.edgecolor": GRID,
        "axes.labelcolor": SUB,
        "xtick.color": SUB,
        "ytick.color": SUB,
    }
)
fig, axs = plt.subplots(3, 1, figsize=(11, 8.2), sharex=True, gridspec_kw={"height_ratios": [3, 3, 1.6]})
devs = list(COL)
PANELS = [("temp_avg", "Hourly average temperature", "°C"), ("humidity_avg", "Hourly average humidity", "%")]
for ax, (col, title, unit) in zip(axs[:2], PANELS, strict=True):
    for d in devs:
        rows = c.execute(
            f"SELECT hour,{col} FROM analytics.hourly_climate WHERE device_id=%s AND reading_count>=300 ORDER BY hour",
            (d,),
        ).fetchall()
        x = [r[0].astimezone(tz) for r in rows]
        y = [float(r[1]) for r in rows]
        ax.plot(x, y, color=COL[d], lw=2, solid_capstyle="round")
        ax.annotate(d, (x[-1], y[-1]), xytext=(6, 0), textcoords="offset points", va="center", color=INK, fontsize=9)
    ax.set_title(title, loc="left", color=INK, fontsize=11, pad=6)
    ax.set_ylabel(unit)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
ax = axs[2]
for i, d in enumerate(devs):
    rows = c.execute(
        "SELECT session_start,session_end FROM analytics.occupancy_sessions WHERE device_id=%s ORDER BY 1", (d,)
    ).fetchall()
    for s, e in rows:
        s = s.astimezone(tz)
        e = e.astimezone(tz)
        ax.barh(
            i,
            max(md.date2num(e) - md.date2num(s), 60 / 86400),
            left=md.date2num(s),
            height=0.55,
            color=COL[d],
            edgecolor="white",
            linewidth=0.5,
        )
ax.set_yticks(range(len(devs)), devs)
ax.invert_yaxis()
ax.set_title("Occupancy sessions (no motion for 90 s = room empty)", loc="left", color=INK, fontsize=11, pad=6)
for s in ("top", "right", "left"):
    ax.spines[s].set_visible(False)
ax.tick_params(axis="y", length=0)
ax.xaxis.set_major_formatter(md.DateFormatter("%H:%M", tz=tz))
ax.xaxis.set_major_locator(md.HourLocator(interval=3, tz=tz))
xs = [line.get_xdata() for line in axs[0].get_lines()]
axs[0].set_xlim(md.date2num(min(x[0] for x in xs)) - 0.02, md.date2num(max(x[-1] for x in xs)) + 0.09)
fig.suptitle(
    "Smart Room Monitor: 24 hours through the pipeline", x=0.07, ha="left", fontsize=14, color=INK, fontweight="bold"
)
fig.text(
    0.07,
    0.935,
    "ESP32 → MQTT → validated ingestion → PostgreSQL → SQL transforms.  "
    "Simulated data from the built-in device simulator.",
    fontsize=9.5,
    color=SUB,
)
fig.tight_layout(rect=(0.03, 0, 1, 0.93))
fig.savefig("docs/pipeline-preview.png", dpi=150, facecolor="white")
