import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches

# 1. Load dataset and auto-resolve column names
df = pd.read_csv("sentrymesh_monitoring.csv")

def find_col(keywords):
    for col in df.columns:
        if any(k in col.lower() for k in keywords):
            return col
    raise KeyError(f"Could not find column matching {keywords} in {list(df.columns)}")

t_col = find_col(["time", "sec", "elapsed"])
id_col = find_col(["person", "track", "id"])
mov_col = find_col(["move", "class"])
dec_col = find_col(["decision", "alert", "state"])

df = df.sort_values(t_col).reset_index(drop=True)

# Global styling matching Graphs 1 & 2
plt.rcParams["font.sans-serif"] = "DejaVu Sans"
plt.rcParams["axes.edgecolor"] = "#CBD5E1"
plt.rcParams["axes.linewidth"] = 1.0

# ==========================================
# GRAPH 3: Movement Classification Timeline
# ==========================================
mov_order = [
    "COLLECTING DATA",
    "STATIONARY",
    "MOVING PARALLEL",
    "MOVING AWAY",
    "APPROACHING",
]
mov_colors = {
    "COLLECTING DATA": "#94A3B8",
    "STATIONARY": "#06B6D4",
    "MOVING PARALLEL": "#8B5CF6",
    "MOVING AWAY": "#3B82F6",
    "APPROACHING": "#F59E0B",
}
mov_map = {label: idx for idx, label in enumerate(mov_order)}
df["mov_y"] = df[mov_col].str.upper().map(mov_map)

fig, ax = plt.subplots(figsize=(13, 5.5), dpi=300)
ax.grid(True, linestyle="--", alpha=0.45, color="#CBD5E1", zorder=0)
ax.set_axisbelow(True)

# Plot stepped segments per Person ID
for pid, group in df.groupby(id_col):
    ax.step(
        group[t_col],
        group["mov_y"],
        where="post",
        color="#475569",
        linewidth=1.8,
        alpha=0.75,
        zorder=2,
    )
    for state, sub in group.groupby(df[mov_col].str.upper()):
        ax.scatter(
            sub[t_col],
            sub["mov_y"],
            color=mov_colors.get(state, "#64748B"),
            s=65,
            edgecolors="white",
            linewidth=0.8,
            zorder=3,
        )

# Session annotations
ax.annotate(
    "Person 1\n(Baseline)",
    xy=(0.0, 0),
    xytext=(0.7, 0.7),
    fontsize=9.5,
    fontweight="bold",
    color="#334155",
    arrowprops=dict(arrowstyle="->", color="#64748B", lw=1.2),
)
ax.text(
    10.3, 4.32, "Person 2 Tracking Session (6.27s – 14.36s)",
    ha="center", fontsize=10, fontweight="bold", color="#1E293B",
    bbox=dict(boxstyle="round,pad=0.3", facecolor="#F8FAFC", edgecolor="#CBD5E1"),
)
ax.text(
    20.4, 4.32, "Person 3 Session\n(18.26s – 22.65s)",
    ha="center", fontsize=10, fontweight="bold", color="#1E293B",
    bbox=dict(boxstyle="round,pad=0.3", facecolor="#F8FAFC", edgecolor="#CBD5E1"),
)

ax.set_yticks(range(len(mov_order)))
ax.set_yticklabels([m.title() for m in mov_order], fontsize=10.5, fontweight="bold", color="#1E293B")
ax.set_ylim(-0.5, 4.8)
ax.set_xlim(-0.6, df[t_col].max() + 1.2)
ax.set_xlabel("Elapsed Time (seconds)", fontsize=11.5, fontweight="bold", color="#1E293B", labelpad=8)
ax.set_ylabel("Movement Classification", fontsize=11.5, fontweight="bold", color="#1E293B", labelpad=8)

legend_handles = [
    mpatches.Patch(color=mov_colors[m], label=m.title()) for m in reversed(mov_order)
]
ax.legend(handles=legend_handles, loc="upper left", ncol=3, frameon=True, facecolor="white", edgecolor="#CBD5E1", fontsize=9)

fig.suptitle("Graph 3 – Movement Classification Timeline", x=0.065, y=0.97, ha="left", fontsize=15, fontweight="bold", color="#0F172A")
ax.set_title("Tracks kinematic behavior states across multi-subject perimeter approaches", loc="left", fontsize=10.5, color="#475569", pad=12)

ax.spines["top"].set_visible(False)
ax.spines["right"].set_visible(False)
plt.tight_layout()
plt.savefig("graph3_movement_timeline.png", dpi=300)
plt.close()

# ==========================================
# GRAPH 4: Decision State Timeline
# ==========================================
dec_order = ["NORMAL", "WATCH", "ALERT"]
dec_colors = {
    "NORMAL": "#10B981",
    "WATCH": "#F59E0B",
    "ALERT": "#EF4444",
}
dec_map = {label: idx for idx, label in enumerate(dec_order)}
df["dec_y"] = df[dec_col].str.upper().map(dec_map)

fig, ax = plt.subplots(figsize=(13, 5.2), dpi=300)
ax.grid(True, linestyle="--", alpha=0.45, color="#CBD5E1", zorder=0)
ax.set_axisbelow(True)

# Soft horizontal state bands
ax.axhspan(-0.4, 0.4, color="#10B981", alpha=0.07, zorder=1)
ax.axhspan(0.6, 1.4, color="#F59E0B", alpha=0.08, zorder=1)
ax.axhspan(1.6, 2.4, color="#EF4444", alpha=0.08, zorder=1)

# Plot stepped state transitions per person
for pid, group in df.groupby(id_col):
    ax.step(
        group[t_col],
        group["dec_y"],
        where="post",
        color="#334155",
        linewidth=2.2,
        zorder=3,
    )
    for state, sub in group.groupby(df[dec_col].str.upper()):
        ax.scatter(
            sub[t_col],
            sub["dec_y"],
            color=dec_colors.get(state, "#64748B"),
            s=75,
            edgecolors="white",
            linewidth=0.9,
            zorder=4,
        )

# Key transition callouts
ax.annotate(
    "Escalates to WATCH @ 7.42s\n(Person 2 Approaching)",
    xy=(7.42, 1.0), xytext=(3.3, 1.25),
    fontsize=9.5, fontweight="bold", color="#B45309",
    arrowprops=dict(arrowstyle="->", color="#F59E0B", lw=1.5),
)
ax.annotate(
    "ALERT Triggered @ 9.17s – 12.41s\n(Restricted Zone Breach, Min 4.0 px)",
    xy=(9.17, 2.0), xytext=(10.2, 2.18),
    fontsize=9.5, fontweight="bold", color="#B91C1C",
    arrowprops=dict(arrowstyle="->", color="#EF4444", lw=1.5),
)
ax.annotate(
    "De-escalates to NORMAL @ 13.06s\n(Person 2 Moving Away)",
    xy=(13.06, 0.0), xytext=(13.6, 0.48),
    fontsize=9.5, fontweight="bold", color="#047857",
    arrowprops=dict(arrowstyle="->", color="#10B981", lw=1.5),
)
ax.annotate(
    "Person 3 WATCH @ 19.36s\nClears @ 22.21s (No False Alert)",
    xy=(19.36, 1.0), xytext=(16.2, 1.52),
    fontsize=9.5, fontweight="bold", color="#B45309",
    arrowprops=dict(arrowstyle="->", color="#F59E0B", lw=1.5),
)

ax.set_yticks([0, 1, 2])
ax.set_yticklabels(["NORMAL", "WATCH", "ALERT"], fontsize=11, fontweight="bold", color="#1E293B")
ax.set_ylim(-0.45, 2.55)
ax.set_xlim(-0.6, df[t_col].max() + 1.2)
ax.set_xlabel("Elapsed Time (seconds)", fontsize=11.5, fontweight="bold", color="#1E293B", labelpad=8)
ax.set_ylabel("SentryMesh Decision State", fontsize=11.5, fontweight="bold", color="#1E293B", labelpad=8)

dec_handles = [
    mpatches.Patch(color="#10B981", label="NORMAL (Safe / Departing)"),
    mpatches.Patch(color="#F59E0B", label="WATCH (Active Approach)"),
    mpatches.Patch(color="#EF4444", label="ALERT (Restricted Breach)"),
]
ax.legend(handles=dec_handles, loc="upper left", ncol=3, frameon=True, facecolor="white", edgecolor="#CBD5E1", fontsize=9)

fig.suptitle("Graph 4 – Decision State Timeline", x=0.065, y=0.97, ha="left", fontsize=15, fontweight="bold", color="#0F172A")
ax.set_title("Real-time escalation across NORMAL, WATCH, and ALERT tiers", loc="left", fontsize=10.5, color="#475569", pad=12)

ax.spines["top"].set_visible(False)
ax.spines["right"].set_visible(False)
plt.tight_layout()
plt.savefig("graph4_decision_timeline.png", dpi=300)
plt.close()
print("Saved graph3_movement_timeline.png and graph4_decision_timeline.png")