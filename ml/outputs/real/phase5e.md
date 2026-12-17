# Phase 5e results (data d2343da2c17c, 3304 windows; plan: phase5e_plan.md)

## Accuracy / macro-F1 (held-out; window = 3-window smoothing, event = 5 s mean of 9 windows)

| recipe | classes | LORO window | LORO 5 s event | A->B window | A->B 5 s event | B->A window | B->A 5 s event |
|---|---|---|---|---|---|---|---|
| current | 5 | 0.51 / 0.49 | 0.53 / 0.51 | 0.40 / 0.38 | 0.42 / 0.39 | 0.38 / 0.31 | 0.40 / 0.32 |
| current | 4 | 0.55 / 0.50 | 0.57 / 0.50 | 0.47 / 0.42 | 0.50 / 0.42 | 0.49 / 0.42 | 0.52 / 0.45 |
| new | 5 | 0.48 / 0.45 | 0.49 / 0.46 | 0.38 / 0.36 | 0.39 / 0.36 | 0.41 / 0.34 | 0.43 / 0.34 |
| new | 4 | 0.51 / 0.46 | 0.51 / 0.46 | 0.45 / 0.41 | 0.47 / 0.41 | 0.50 / 0.43 | 0.53 / 0.45 |

## Threat vs no-threat AUC (score = 1 - P(noise)): window / 5 s event

| recipe | LORO | A->B | B->A |
|---|---|---|---|
| current | 0.85 / 0.87 | 0.81 / 0.83 | 0.87 / 0.88 |
| new | 0.81 / 0.83 | 0.83 / 0.85 | 0.77 / 0.78 |

## Abstention on the 5 s event (top probability >= 0.6): share answered / accuracy on answered

| recipe | classes | LORO | A->B | B->A |
|---|---|---|---|---|
| current | 5 | 0.38 / 0.73 | 0.24 / 0.57 | 0.41 / 0.49 |
| current | 4 | 0.47 / 0.72 | 0.40 / 0.62 | 0.43 / 0.60 |
| new | 5 | 0.40 / 0.67 | 0.28 / 0.58 | 0.49 / 0.57 |
| new | 4 | 0.49 / 0.63 | 0.42 / 0.53 | 0.51 / 0.66 |

LORO 5 s event 4-class accuracy per held-out round: current R1 0.41, R4 0.59, R5 0.65, R6 0.62; new R1 0.38, R4 0.47, R5 0.66, R6 0.54

## Declared rule: LORO 5 s event 4-class delta -0.054 (need >= +0.03), A->B delta -0.029 (need >= 0) -> **keep v1**
