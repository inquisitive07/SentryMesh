# Correlator config v3: tuning record (seeds 1-20 only, MEASURED node classifier)

Produced with `python -m evaluation.tune_v3 build|eval|table` (cached simulations in `results_tuning_v3/`, gitignored),
before any v3 run on the final evaluation seeds 201-250. The design, objective and constraints were written in
PROGRESS.md (Phase 4c) after the Step 1 diagnosis and before any v3 candidate was scored. Every number below comes
from the stored replays (`results_tuning_v3/res/`, summaries `summary_*.json`).

Tuning set (per classifier, both sites, seeds 1-20): storm_30min under uniform, T1, T2 (tune_v2's tuning weather, not
E2N's constants) = objective; the 9 E1 scenarios (uniform); storm_with_intruder under T1/T2 (guard); both stationary-
cutter stress scenarios under uniform, T1, T2. Measured = `evaluation/measured_confusion.yaml`; assumed = 0.80 diagonal.
The harness reproduces tune_v2's assumed-classifier numbers exactly (v1 2.92, v2 0.43 FA/h).

## Step 1: diagnosis (measured classifier): which v2 mechanism costs detection?

| measured classifier, seeds 1-20 | v1 | A only (60 s median) | B only (share 0.7) | A+B (= v2) |
|---|---|---|---|---|
| E1 confirmed detection, DJ / rect | 0.99 / 0.90 | 0.99 / 0.90 | 0.84 / 0.75 | 0.83 / 0.75 |
| E1 WATCH-or-confirmed, DJ / rect | 0.99 / 0.96 | 0.99 / 0.96 | 0.88 / 0.88 | 0.88 / 0.88 |
| storm_with_intruder T1/T2 detection | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 0.88 | 1.00 / 0.90 |
| cutter at a node: confirmation lost after 60 s, DJ / rect | 0.00 / 0.00 | 0.00 / 0.00 | 0.17 / 0.48 | 0.15 / 0.47 |
| cutter midway: confirmed detection, DJ / rect | 1.00 / 0.88 | 1.00 / 0.68 | 1.00 / 0.50 | 1.00 / 0.33 |
| cutter midway: confirmation lost after 60 s, DJ / rect | 0.00 / 0.38 | 0.00 / 0.65 | 0.18 / 0.93 | 0.13 / 0.93 |

- **B (class consistency, share 0.7) causes the E1 loss**; A alone changes no E1 number. Per scenario (B only vs v1):
  vehicle_at_gate 1.00 -> 0.23 (DJ) / 0.95 -> 0.23 (rect); storm_with_intruder 1.00 -> 0.90 / 0.85; all others equal.
  Why: a vehicle raises most nodes of the small site at a low level while only the 2-3 nearest classify it, and the
  measured classifier splits a vehicle between vehicle (0.34) and climbing_cutting (0.34) per tick, so the per-tick
  "3 nodes agree" test fails and the weather flag turns on during the approach (t 12-31 s of 90). The vehicle's
  class share (~0.40) then fails 0.7 and is no higher than the share weather gives "vehicle" (0.40): with this
  classifier no class-share threshold separates a vehicle from weather.
- **Cutter at a node lost**: B (0.17 / 0.48 with B only, 0.00 with A only). **Cutter midway (rect)**: both; A only
  0.38 -> 0.65 (its 60 s median absorbs the stationary source, as in diag_v2_cutter.md), B only 0.93.

## Steps 2-4: candidates (measured classifier)

Screen on E1 + guard (cheap; constraints only). B' = class weather share (measured normal_noise row: walk .10,
vehicle .40, digging .18, cutting .32) + margin m; sNN = fixed share; C = source agreement over 5 s, min share 0.25.

| screen (E1 + guard, measured) | E1 det DJ / rect | WATCH DJ / rect | vehicle false inc. | guard det | E1 constraints |
|---|---|---|---|---|---|
| v1 | 0.99 / 0.90 | 0.99 / 0.96 | 0.35 / 0.00 | 1.00 / 1.00 | ok |
| v2 | 0.83 / 0.75 | 0.88 / 0.88 | 0.35 / 0.00 | 1.00 / 0.90 | det dj,det re,watch dj,watch re,guard re |
| m15 | 0.97 / 0.82 | 0.98 / 0.93 | 0.35 / 0.00 | 1.00 / 1.00 | det re,watch dj,watch re |
| s50 | 0.98 / 0.86 | 0.98 / 0.95 | 0.35 / 0.00 | 1.00 / 1.00 | det re |
| C5_25 | 0.83 / 0.75 | 0.87 / 0.87 | 0.45 / 0.00 | 1.00 / 0.90 | det dj,det re,watch dj,watch re,veh dj,guard re |
| m15_C5_25 | 0.96 / 0.82 | 0.97 / 0.92 | 0.45 / 0.00 | 1.00 / 1.00 | det dj,det re,watch dj,watch re,veh dj |
| s50_C5_25 | 0.95 / 0.85 | 0.96 / 0.95 | 0.45 / 0.00 | 1.00 / 1.00 | det dj,det re,watch dj,watch re,veh dj |
| m05 | 0.99 / 0.87 | 0.99 / 0.96 | 0.35 / 0.00 | 1.00 / 1.00 | det re |
| m10 | 0.99 / 0.86 | 0.99 / 0.96 | 0.35 / 0.00 | 1.00 / 1.00 | det re |
| s40 | 0.99 / 0.88 | 0.99 / 0.96 | 0.35 / 0.00 | 1.00 / 1.00 | ok |
| s45 | 0.99 / 0.87 | 0.99 / 0.96 | 0.35 / 0.00 | 1.00 / 1.00 | det re |

C did not stop the weather flag during the vehicle approach (near nodes still split vehicle/cutting; DJ vehicle
false incidents 0.35 -> 0.45), so it was dropped. Only s40 meets the E1 constraints; it was evaluated in full with
the A' variants, then A' without B:

| candidate | objective | uniform dj | T1 dj | T2 dj | uniform re | T1 re | T2 re | det dj/re | watch dj/re | walk dj/re | veh dj/re | guard dj/re | det_node dj/re | lost_node dj/re | det_mid dj/re | lost_mid dj/re | violations |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| v1 | 15.32 | 0.1 | 34.0 | 13.8 | 0.1 | 29.3 | 14.6 | 0.99 / 0.90 | 0.99 / 0.96 | 6.5 / 30.0 | 0.35 / 0.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0.00 / 0.00 | 1.00 / 0.88 | 0.00 / 0.38 | ok |
| v2 | 3.92 | 0.0 | 10.2 | 4.1 | 0.0 | 6.1 | 3.1 | 0.83 / 0.75 | 0.88 / 0.88 | 6.5 / 30.0 | 0.35 / 0.00 | 1.00 / 0.90 | 1.00 / 0.97 | 0.15 / 0.47 | 1.00 / 0.33 | 0.13 / 0.93 | det dj,det re,watch dj,watch re,lost_node dj,lost_node re,lost_mid dj,lost_mid re,guard re |
| s40 | 6.70 | 0.0 | 18.6 | 5.5 | 0.0 | 11.0 | 5.1 | 0.99 / 0.88 | 0.99 / 0.96 | 6.5 / 30.0 | 0.35 / 0.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0.00 / 0.00 | 1.00 / 0.50 | 0.00 / 0.85 | lost_mid re |
| s40_frz300 | 7.30 | 0.0 | 19.3 | 6.2 | 0.0 | 12.4 | 5.9 | 0.99 / 0.88 | 0.99 / 0.96 | 6.5 / 30.0 | 0.35 / 0.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0.00 / 0.00 | 1.00 / 0.88 | 0.00 / 0.53 | lost_mid re |
| frz300_noB | 11.58 | 0.0 | 26.6 | 11.2 | 0.0 | 21.5 | 10.2 | 0.99 / 0.90 | 0.99 / 0.96 | 6.5 / 30.0 | 0.35 / 0.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0.00 / 0.00 | 1.00 / 0.98 | 0.00 / 0.33 | ok |

| s40_noA (rect storm/stress only) | storm FA/h uniform/T1/T2 rect 0.0/19.3/8.5 | E1 det 0.99 / 0.87 | midway det 0.77 lost 0.68 |
| s40_p10w300 (rect storm/stress only) | storm FA/h uniform/T1/T2 rect 0.0/14.1/7.3 | E1 det 0.99 / 0.88 | midway det 0.90 lost 0.55 |

(s40_p20w180 was screened on E1 only; percentile baselines replay ~3x slower and gave no gain over the freeze.)

- Every candidate with B (s40, s40 + freeze, s40 + percentile, s40 without A) breaks the **midway-cutter constraint
  on the rectangle** (lost <= 0.38 + 0.05): B removes the cutter's confirmations when weather votes mix into its
  track. The only feasible candidate is **frz300_noB = A (60 s own median) + freeze 300 s, no B**: objective
  15.32 -> 11.58 FA/h (-24%), every constraint met, midway cutter lost 0.38 -> 0.33.
- frz300_noB was added after the s40 family failed; it uses only the declared switches (A', B off as in v1) and the
  pre-declared objective/constraints unchanged.

## Assumed 0.80 classifier check (constraints vs v2's tuning numbers, slack 0.02)

| candidate | objective | uniform dj | T1 dj | T2 dj | uniform re | T1 re | T2 re | det dj/re | watch dj/re | walk dj/re | veh dj/re | guard dj/re | det_node dj/re | lost_node dj/re | det_mid dj/re | lost_mid dj/re | violations |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| v1 | 2.92 | 0.0 | 6.2 | 3.0 | 0.0 | 6.6 | 1.7 | 0.99 / 0.94 | 0.99 / 0.97 | 6.8 / 9.5 | 0.85 / 0.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0.00 / 0.00 | 1.00 / 0.92 | 0.00 / 0.42 | ok |
| v2 | 0.43 | 0.0 | 0.6 | 0.6 | 0.0 | 1.3 | 0.1 | 0.99 / 0.94 | 0.99 / 0.97 | 6.8 / 9.5 | 0.85 / 0.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0.00 / 0.00 | 1.00 / 0.30 | 0.00 / 0.85 | ok |
| frz300_noB | 1.57 | 0.0 | 3.5 | 2.2 | 0.0 | 3.2 | 0.5 | 0.99 / 0.94 | 0.99 / 0.97 | 6.8 / 9.5 | 0.85 / 0.00 | 1.00 / 1.00 | 1.00 / 1.00 | 0.00 / 0.00 | 1.00 / 0.97 | 0.00 / 0.32 | ok |

frz300_noB passes every constraint vs v2 (and improves the rect midway cutter 0.85 -> 0.32 lost); its storm FA/h
(1.57) is above v2's (0.43) but below v1's (2.92): the objective is not a constraint for the assumed classifier.

## Choice: v3 = v1 + `weather.baseline_window_s: 60` + `weather.baseline_freeze_s: 300` (frozen_config_v3.yaml)

Trade-off stated plainly: with the measured classifier v3 keeps v1's detection (every constraint) and cuts tuning-set
storm false alarms by a quarter; v2 cuts them by three quarters but loses vehicles, walkers in storms and stationary
cutters. A class-consistency rule cannot work while the node classifier confuses vehicle and cutting with weather
as much as the measured one does; better classes (calibration, more field data) are the lever, not this threshold.
Final evaluation, once: seeds 201-250 (`--seeds v3eval`), table `evaluation/v3_compare.md`.
