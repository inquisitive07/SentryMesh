
import pandas as pd
import matplotlib.pyplot as plt

import glob
import os
import sys

# Usage:  python plot_results.py                 -> newest logs\monitoring_*.csv
#         python plot_results.py path\to\file.csv
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) > 1:
    CSV_FILE = sys.argv[1]
else:
    runs = sorted(glob.glob(os.path.join(SCRIPT_DIR, "logs", "monitoring_*.csv")))
    CSV_FILE = runs[-1] if runs else os.path.join(SCRIPT_DIR, "sentrymesh_monitoring.csv")
print("Plotting:", CSV_FILE)

df = pd.read_csv(CSV_FILE)

if df.empty:
    raise ValueError("No monitoring data found.")

df = df.sort_values("elapsed_seconds")

# -----------------------------------------
# GRAPH 1: FENCE DISTANCE VS TIME
# -----------------------------------------

plt.figure(figsize=(11, 5))

for person_id, group in df.groupby("person_id"):
    plt.plot(
        group["elapsed_seconds"],
        group["distance_px"],
        label=f"Person {person_id}"
    )

plt.axhline(
    80,
    linestyle="--",
    label="Near threshold (80 px)"
)

plt.axhline(
    100,
    linestyle=":",
    label="Exit threshold (100 px)"
)

plt.xlabel("Elapsed time (seconds)")
plt.ylabel("Fence distance (pixels)")
plt.title("SentryMesh - Fence Distance Over Time")
plt.legend()
plt.grid(True, alpha=0.3)
plt.tight_layout()
plt.savefig("distance_vs_time.png", dpi=200)
plt.show()


# -----------------------------------------
# GRAPH 2: DWELL TIME VS TIME
# -----------------------------------------

plt.figure(figsize=(11, 5))

for person_id, group in df.groupby("person_id"):
    plt.plot(
        group["elapsed_seconds"],
        group["dwell_seconds"],
        label=f"Person {person_id}"
    )

plt.axhline(
    5,
    linestyle="--",
    label="Loitering threshold (5 sec)"
)

plt.xlabel("Elapsed time (seconds)")
plt.ylabel("Dwell time (seconds)")
plt.title("SentryMesh - Proximity Dwell Analysis")
plt.legend()
plt.grid(True, alpha=0.3)
plt.tight_layout()
plt.savefig("dwell_time.png", dpi=200)
plt.show()


# -----------------------------------------
# GRAPH 3: MOVEMENT CLASSIFICATION
# -----------------------------------------

movement_codes = {
    "COLLECTING DATA": 0,
    "STATIONARY": 1,
    "APPROACHING": 2,
    "MOVING AWAY": 3,
    "MOVING PARALLEL": 4
}

plt.figure(figsize=(11, 5))

for person_id, group in df.groupby("person_id"):

    values = group["movement"].map(movement_codes)

    plt.step(
        group["elapsed_seconds"],
        values,
        where="post",
        label=f"Person {person_id}"
    )

plt.yticks(
    list(movement_codes.values()),
    list(movement_codes.keys())
)

plt.xlabel("Elapsed time (seconds)")
plt.ylabel("Movement classification")
plt.title("SentryMesh - Movement Behaviour Timeline")
plt.legend()
plt.grid(True, alpha=0.3)
plt.tight_layout()
plt.savefig("movement_timeline.png", dpi=200)
plt.show()


# -----------------------------------------
# GRAPH 4: DECISION STATE DISTRIBUTION
# -----------------------------------------

state_counts = df["status"].value_counts()

plt.figure(figsize=(8, 5))

state_counts.reindex(
    ["NORMAL", "WATCH", "ALERT"],
    fill_value=0
).plot(kind="bar")

plt.xlabel("Decision state")
plt.ylabel("Recorded observations")
plt.title("SentryMesh - Decision State Distribution")
plt.xticks(rotation=0)
plt.grid(axis="y", alpha=0.3)
plt.tight_layout()
plt.savefig("state_distribution.png", dpi=200)
plt.show()


# -----------------------------------------
# SAVE SUMMARY
# -----------------------------------------

print("\nSENTRYMESH EXPERIMENT SUMMARY")

print("Total observations:", len(df))

print(
    "Unique tracked people:",
    df["person_id"].nunique()
)

print("\nDecision state counts:")
print(state_counts)

print("\nAverage fence distance:")
print(round(df["distance_px"].mean(), 2), "px")

print("\nAverage dwell time:")
print(round(df["dwell_seconds"].mean(), 2), "seconds")

print("\nGraphs generated successfully.")
