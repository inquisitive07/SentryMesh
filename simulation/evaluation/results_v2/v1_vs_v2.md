## Correlator config v1 vs v2 (Phase 4b)

_Provenance: v1: config 45525c7a0a79, simulated at git 0c70db6009, 431a2712bd, a31a01bdb5, aa779c4e20, scored at git 0c70db6009, aa779c4e20; v2: config 3f3f8636504f, simulated at git aa779c4e20, scored at git aa779c4e20. Seeds 101-150; mean ± 95% CI over seeds._

v2 = v1 + two weather-rejection changes, tuned on seeds 1-20 only with tuning weather settings different from E2N's: (A) the local-peak exception compares each node's rise over its own 60 s median level (not its absolute level); (B) in weather, an incident confirms only on evidence of its fused class, which must hold >= 70% of the class score. The simulation is the same in both (raw-alert rows); only the correlator changes.

**Findings (v1 vs v2).**

1. **Non-uniform weather false alarms mostly removed.** E2N storm: 3.0 -> 0.1 false alarms/h on DJ Hostel, 4.0 -> 0.4 on the rectangle (wind only 1.9 -> 0.0; rain only 0.8 -> 0.3, the smallest gain). Uniform weather (E2) stays at 0.0/h. v2 is now better than alerts-only correlation in non-uniform weather (0.1 vs 1.7/h).
2. **No cost in the standard intrusion tests.** E1 detection (confirmed and WATCH-or-confirmed) is unchanged, median walker confirmation delay 6.5 -> 6.5 s [8.5 -> 8.5 s]; E5 (failed nodes) and E3R (spacing) detection differ by at most 0.01. DJ vehicle_at_gate false confirmed incidents 1.22 -> 1.26/run (slightly worse, within the CI). These tests have no long stationary intrusion in weather.
3. **Cost: a long stationary intrusion midway between nodes 40 m apart.** Stationary cutter (3 min) midway between rectangle nodes: confirmed in 0.86 -> 0.14 of runs (uniform weather) and 0.98 -> 0.28 (non-uniform); confirmation lost after 60 s in 0.92 / 0.90 of v2 runs (v1 0.46 / 0.30: v1 is also weak there). At a node, and midway on DJ Hostel (26 m spacing), v2 confirms in 100% of runs, holds confirmation 100% of the time after 60 s (worst cell), and is at most 0.7 s slower to confirm than v1.
4. **Cause (diagnosis on tuning seeds 1-20, rectangle midway cutter, `evaluation/diag_v2_cutter.md`).** Mechanism A's own baseline (60 s median) absorbs a stationary intruder: the rise used by the local-peak test falls from 9.9 dB (v1, level over the floor) to 2.9 dB in the first 30 s and 0.1 dB after 60 s; the adjacent nodes stop being local peaks and 100% of their class votes are suppressed (v1 96%). This causes most of the misses: uniform weather, confirmed in 0.95 (v1) -> 0.20 (A only), 0.85 (B only), 0.15 (A+B). B adds misses under non-uniform weather (tuning setting T1), where it is the larger single cause: confirmed in 0.90 -> 0.85 (A only), 0.65 (B only), 0.45 (A+B), as weather votes mixed into the incident push the fused class below 70% in 29% of ticks.
5. **Trade-off and recommendation.** v2 removes most false alarms in non-uniform storms but usually loses a long stationary intrusion midway between widely spaced nodes; v1 keeps more of those (it still loses some) but gives 3.0-4.0 false alarms/h in non-uniform storms. **v2 is recommended for ~26 m spacing (DJ Hostel: no detection loss in any test, stress included); it is not validated for 40 m spacing** (there, use v1 or a future v3).
6. **Possible v3 (not implemented).** Freeze a node's baseline while it has non-noise class evidence or belongs to an open incident, or use a low percentile over a longer window. Any v3 must be tuned on seeds 1-20 including the stress scenarios, and evaluated on new seeds 151-200: seeds 101-150 have now been used to evaluate v1 and v2 (including the stress scenarios) and must not be used to choose or evaluate a v3.

| Metric (alerts + telemetry unless stated) | DJ v1 | DJ v2 | rect v1 | rect v2 |
|---|---|---|---|---|
| **Weather false alarms/h, uniform weather (E2)** | | | | |
| E2 storm (wind + rain) | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| E2 wind only | 0.0 ± 0.1 | 0.0 ± 0.0 | 0.0 ± 0.1 | 0.0 ± 0.0 |
| E2 rain only | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| E2 quiet | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| E2 storm, alerts-only correlation | 0.8 ± 0.3 | 0.8 ± 0.3 | 0.7 ± 0.3 | 0.7 ± 0.3 |
| E6 storm, wrong guesses as confident as right (x1.0) | 0.1 ± 0.1 | 0.0 ± 0.0 | 0.1 ± 0.1 | 0.0 ± 0.0 |
| **Weather false alarms/h, non-uniform weather (E2N)** | | | | |
| E2N storm (wind + rain) | 3.0 ± 0.9 | 0.1 ± 0.1 | 4.0 ± 0.9 | 0.4 ± 0.2 |
| E2N wind only | 1.9 ± 0.8 | 0.0 ± 0.0 | 2.2 ± 0.7 | 0.1 ± 0.1 |
| E2N rain only | 0.8 ± 0.3 | 0.3 ± 0.2 | 0.8 ± 0.4 | 0.2 ± 0.2 |
| E2N quiet | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 | 0.0 ± 0.0 |
| E2N storm, alerts-only correlation | 1.7 ± 0.5 | 1.7 ± 0.5 | 2.4 ± 0.7 | 2.4 ± 0.7 |
| E2N storm, raw node alerts (same sim) | 23.9 ± 2.2 | 23.9 ± 2.2 | 27.3 ± 2.3 | 27.3 ± 2.3 |
| **Intrusions (E1, uniform weather)** | | | | |
| detection, confirmed (7 intrusion scenarios) | 1.00 ± 0.01 | 1.00 ± 0.01 | 0.92 ± 0.02 | 0.92 ± 0.02 |
| detection, WATCH or confirmed | 1.00 ± 0.01 | 1.00 ± 0.01 | 0.97 ± 0.01 | 0.97 ± 0.01 |
| walker confirmation delay, mean (s) | 7.6 ± 1.3 | 7.6 ± 1.3 | 10.2 ± 1.8 | 10.2 ± 1.8 |
| walker confirmation delay, median over seeds (s) | 6.5 (0 missed) | 6.5 (0 missed) | 8.5 (0 missed) | 8.5 (0 missed) |
| vehicle_at_gate false confirmed incidents/run | 1.22 ± 0.16 | 1.26 ± 0.16 | 0.00 ± 0.00 | 0.00 ± 0.00 |
| storm_with_intruder detection | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 |
| storm_with_intruder false incidents/run | 0.08 ± 0.08 | 0.08 ± 0.08 | 0.04 ± 0.06 | 0.04 ± 0.06 |
| localisation error (m) | 5.3 ± 0.2 | 5.3 ± 0.2 | 7.4 ± 0.2 | 7.4 ± 0.2 |
| raw alerts per run (identical simulation check) | 24.1 ± 0.2 | 24.1 ± 0.2 | 17.2 ± 0.2 | 17.2 ± 0.2 |
| **Failed nodes (E5, walk + climb): detection** | | | | |
| 0 failed nodes | 0.99 ± 0.01 | 0.99 ± 0.01 | 0.81 ± 0.05 | 0.81 ± 0.05 |
| 1 failed node | 0.94 ± 0.03 | 0.94 ± 0.03 | 0.72 ± 0.06 | 0.72 ± 0.06 |
| 2 failed nodes | 0.90 ± 0.05 | 0.90 ± 0.05 | 0.71 ± 0.07 | 0.71 ± 0.07 |
| 3 failed nodes | 0.78 ± 0.07 | 0.78 ± 0.07 | 0.55 ± 0.07 | 0.55 ± 0.07 |
| **Node spacing, random placement (E3R): detection** | | | | |
| 6 nodes | 0.88 ± 0.04 | 0.88 ± 0.04 | 0.61 ± 0.06 | 0.61 ± 0.06 |
| 8 nodes | 0.95 ± 0.02 | 0.95 ± 0.02 | 0.74 ± 0.04 | 0.74 ± 0.04 |
| 10 nodes | 0.98 ± 0.01 | 0.98 ± 0.01 | 0.85 ± 0.03 | 0.84 ± 0.03 |
| 12 nodes | 0.99 ± 0.01 | 0.99 ± 0.01 | 0.93 ± 0.02 | 0.93 ± 0.02 |
| 16 nodes | 0.98 ± 0.01 | 0.98 ± 0.01 | 0.97 ± 0.02 | 0.97 ± 0.02 |

**Stress: a stationary cutter (climbing_cutting) for 3 min from minute 10 of a 30-min storm** (alerts + telemetry; n/a = not run). Held = a confirmed incident within the match tolerance during >= 90% of [start + 60 s, end]; lost = not held.

| Weather / cutter position / metric | DJ v1 | DJ v2 | rect v1 | rect v2 |
|---|---|---|---|---|
| uniform (E2), at a node: confirmed detection | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 |
| uniform (E2), at a node: confirmation delay (s) | 4.4 ± 0.3 | 4.6 ± 0.4 | 4.3 ± 0.3 | 4.4 ± 0.3 |
| uniform (E2), at a node: confirmed share of [60 s, end] | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 |
| uniform (E2), at a node: runs with confirmation lost after 60 s | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.00 ± 0.00 |
| uniform (E2), midway between nodes: confirmed detection | 1.00 ± 0.00 | 1.00 ± 0.00 | 0.86 ± 0.10 | 0.14 ± 0.10 |
| uniform (E2), midway between nodes: confirmation delay (s) | 6.6 ± 0.7 | 7.0 ± 0.8 | 59.3 ± 15.5 | 49.4 ± 48.7 |
| uniform (E2), midway between nodes: confirmed share of [60 s, end] | 1.00 ± 0.00 | 1.00 ± 0.00 | 0.70 ± 0.11 | 0.12 ± 0.09 |
| uniform (E2), midway between nodes: runs with confirmation lost after 60 s | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.46 ± 0.14 | 0.92 ± 0.08 |
| non-uniform (E2N), at a node: confirmed detection | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 |
| non-uniform (E2N), at a node: confirmation delay (s) | 4.0 ± 0.4 | 4.6 ± 0.6 | 3.8 ± 0.4 | 4.3 ± 0.4 |
| non-uniform (E2N), at a node: confirmed share of [60 s, end] | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 | 1.00 ± 0.00 |
| non-uniform (E2N), at a node: runs with confirmation lost after 60 s | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.00 ± 0.00 |
| non-uniform (E2N), midway between nodes: confirmed detection | 1.00 ± 0.00 | 1.00 ± 0.00 | 0.98 ± 0.04 | 0.28 ± 0.13 |
| non-uniform (E2N), midway between nodes: confirmation delay (s) | 5.7 ± 0.9 | 6.3 ± 0.8 | 45.8 ± 12.2 | 55.7 ± 31.6 |
| non-uniform (E2N), midway between nodes: confirmed share of [60 s, end] | 1.00 ± 0.00 | 1.00 ± 0.00 | 0.86 ± 0.07 | 0.16 ± 0.10 |
| non-uniform (E2N), midway between nodes: runs with confirmation lost after 60 s | 0.00 ± 0.00 | 0.00 ± 0.00 | 0.30 ± 0.13 | 0.90 ± 0.09 |
