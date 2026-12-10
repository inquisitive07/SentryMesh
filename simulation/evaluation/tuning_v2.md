# Correlator config v2: tuning record (seeds 1-20 only)

Produced with `python -m evaluation.tune_v2 build` then `eval <candidates.yaml> --no-ao` (one candidate per call),
before any v2 run on the evaluation seeds 101-150. Objective and constraints were declared in PROGRESS.md before the
first candidate was scored.

- Tuning set, both sites, seeds 1-20: storm_30min under uniform weather and two tuning non-uniform settings
  (T1: front 8 m/s, shelter 4 dB, patch_std 0.7, 50 m cells, drift 3 m/s; T2: 3 m/s, 2 dB, 0.3, 120 m, 1 m/s;
  E2N's constants 5 / 3 / 0.5 / 80 / 2 were not used); the 9 E1 scenarios (uniform); storm_with_intruder under
  T1 and T2 (guard).
- Objective = mean storm false alarms/h (alerts + telemetry) over the 6 storm cells (3 weathers x 2 sites).
- Constraints vs v1, each site: E1 confirmed detection >= v1 - 0.02, WATCH-or-confirmed >= v1 - 0.01, median walker
  confirmation delay <= v1 + 1.0 s, vehicle_at_gate false incidents <= v1, guard detection >= v1 - 0.05.
- A = local-peak test on each node's rise over its own rolling median (`baseline_window_s`);
  B = class consistency in weather (`consistency_share`).

| candidate | objective | uniform dj | T1 dj | T2 dj | uniform rect | T1 rect | T2 rect | E1 det dj/rect | WATCH dj/rect | walk median s dj/rect | vehicle FI dj/rect | guard det dj/rect | constraints |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| v1 (no change) | 2.92 | 0.0 | 6.2 | 3.0 | 0.0 | 6.6 | 1.7 | 0.986 / 0.936 | 0.986 / 0.968 | 6.8 / 9.5 | 0.85 / 0.00 | 1.000 / 1.000 | ok |
| B only, share 0.6 | 0.92 | 0.0 | 1.6 | 1.1 | 0.0 | 2.0 | 0.8 | 0.986 / 0.936 | 0.986 / 0.968 | 6.8 / 9.5 | 0.85 / 0.00 | 1.000 / 1.000 | ok |
| A only, 60 s | 1.52 | 0.0 | 3.3 | 2.0 | 0.0 | 3.3 | 0.5 | 0.986 / 0.936 | 0.986 / 0.968 | 6.8 / 9.5 | 0.85 / 0.00 | 1.000 / 1.000 | ok |
| A 60 s + B 0.6 | 0.50 | 0.0 | 0.8 | 0.7 | 0.0 | 1.4 | 0.1 | 0.986 / 0.936 | 0.986 / 0.968 | 6.8 / 9.5 | 0.85 / 0.00 | 1.000 / 1.000 | ok |
| A 30 s + B 0.6 | 0.48 | 0.0 | 1.2 | 0.2 | 0.0 | 1.3 | 0.2 | 0.986 / 0.936 | 0.986 / 0.968 | 6.8 / 9.5 | 0.85 / 0.00 | 1.000 / 1.000 | ok |
| A 120 s + B 0.6 | 0.48 | 0.0 | 0.8 | 0.7 | 0.0 | 1.2 | 0.2 | 0.986 / 0.936 | 0.986 / 0.968 | 6.8 / 9.5 | 0.85 / 0.00 | 1.000 / 1.000 | ok |
| **A 60 s + B 0.7 (chosen = v2)** | 0.43 | 0.0 | 0.6 | 0.6 | 0.0 | 1.3 | 0.1 | 0.986 / 0.936 | 0.986 / 0.968 | 6.8 / 9.5 | 0.85 / 0.00 | 1.000 / 1.000 | ok |
| A 60 s + B 0.8 | 0.42 | 0.0 | 0.6 | 0.6 | 0.0 | 1.2 | 0.1 | 0.986 / 0.936 | 0.986 / 0.968 | 6.8 / 9.5 | 0.85 / 0.00 | 1.000 / 1.000 | ok |

Choice: A 60 s + B 0.8 (0.42) and A 60 s + B 0.7 (0.43) tie within the declared 0.05/h band and are equally
simple; the less strict share (0.7) was taken, as it risks less detection in cases the tuning set does not cover
(an intruder whose class flips between ticks). The baseline window (30/60/120 s) made no difference beyond the tie
band; 60 s kept. No constraint was binding for any candidate: the E1 metrics (uniform weather) and the guard were
identical to v1, because both changes act only during environmental periods. So the tuning set showed no detection
cost; the evaluation on seeds 101-150 (including E2N, E5, E3R) is the real test.
v1 replayed by the same harness gives exactly the v1 numbers (switches off = v1 behaviour).
