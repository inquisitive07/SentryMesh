# Fair Comparison: v1 vs v2 (data d2343da2c17c, 3304 windows / 56 takes)

Note: `ml/real/` has been reused across Phases 5a-5e and v2 development, so these splits are not a fresh unseen test set.
Both models were evaluated with identical splits, 3-window smoothing, 5 s event averaging (9 windows), 4-group mapping, abstention (`>= 0.6`), and threat scoring (`1 - P(noise)`), using the local ESC-50 clips in `ml/demo_clips/` (853 windows; full `ml/data/ESC-50` is not present on disk).

## Headline Comparison (5 s Event / Window)

| Split | Model | 5-cls win | 5-cls 5s evt | 4-grp win | 4-grp 5s evt | 4-grp ans>=0.6 (share) | Threat acc | Threat AUC (5s evt) |
|---|---|---|---|---|---|---|---|---|
| LORO | v1 | 0.472 | 0.488 | 0.505 | 0.526 | 0.596 (65%) | 0.813 | 0.846 |
| LORO | v2 | 0.573 | 0.605 | 0.604 | 0.634 | 0.746 (50%) | 0.863 | 0.867 |
| LORO | **delta (v2-v1)** | +0.101 | +0.117 | +0.099 | **+0.108** | +0.150 | +0.050 | **+0.021** |
| A->B | v1 | 0.421 | 0.436 | 0.535 | 0.573 | 0.647 (63%) | 0.870 | 0.840 |
| A->B | v2 | 0.443 | 0.434 | 0.541 | 0.544 | 0.627 (54%) | 0.843 | 0.820 |
| A->B | **delta (v2-v1)** | +0.022 | -0.002 | +0.007 | **-0.028** | -0.020 | -0.027 | **-0.019** |
| B->A | v1 | 0.365 | 0.349 | 0.442 | 0.436 | 0.513 (63%) | 0.777 | 0.835 |
| B->A | v2 | 0.470 | 0.482 | 0.514 | 0.522 | 0.652 (36%) | 0.868 | 0.892 |
| B->A | **delta (v2-v1)** | +0.105 | +0.133 | +0.072 | **+0.086** | +0.139 | +0.091 | **+0.057** |

## Per-Round LORO Breakdown (5 s Event)

| Round | v1 5-cls | v2 5-cls | delta | v1 4-grp | v2 4-grp | delta | v1 Threat AUC | v2 Threat AUC | delta |
|---|---|---|---|---|---|---|---|---|---|
| R1 | 0.378 | 0.510 | +0.132 | 0.419 | 0.587 | +0.168 | 0.860 | 0.812 | -0.048 |
| R4 | 0.358 | 0.494 | +0.136 | 0.421 | 0.552 | +0.131 | 0.715 | 0.977 | +0.262 |
| R5 | 0.599 | 0.724 | +0.125 | 0.639 | 0.713 | +0.074 | 0.922 | 0.955 | +0.033 |
| R6 | 0.617 | 0.691 | +0.074 | 0.625 | 0.684 | +0.059 | 0.904 | 0.797 | -0.107 |

## Reference: Saved Phase 5e v1 (with full 2,000-clip ESC-50)

| Split | v1 (Phase 5e) 4-grp 5s evt | v2 (this run) 4-grp 5s evt | delta | v1 Threat AUC | v2 Threat AUC | delta |
|---|---|---|---|---|---|---|
| LORO | 0.566 | 0.634 | +0.068 | 0.867 | 0.867 | -0.000 |
| A->B | 0.495 | 0.544 | +0.049 | 0.835 | 0.820 | -0.014 |
| B->A | 0.521 | 0.522 | +0.002 | 0.881 | 0.892 | +0.011 |