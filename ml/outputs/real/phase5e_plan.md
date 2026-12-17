# Phase 5e plan: mic model, honest improvement without new data (declared 2026-12-17, BEFORE any evaluation)

Nothing below (splits, metrics, recipe, thresholds, deployment rule) is changed after results are seen.
Data reuse: `ml/real/` (R1, R4 = spot A; R5, R6 = spot B; data hash d2343da2c17c) was already used in Phases
5a-5d (real_eval, improve, threat_eval, embeddings) to pick the current recipe. These results are therefore not a
fresh test set; this is stated in the report.

## Splits (same as before)
- LORO: 4 folds, train on 3 rounds, test on the 4th. Spot A->B (train R1,R4; test R5,R6) and B->A.
- Nothing from a test round is used for training, augmentation or background mixing (noise pools = training rounds).

## Recipes compared (identical splits, identical ESC-50 mixes per fold: same rng draws for both)
- **current** = deployed: HGB(max_iter 250, lr 0.08, balanced, random_state 42) on 30 MFCC features; device
  windows x3 weight + ESC-50 clean + ESC-50 mixed with training-round noise (improve.mixed_features, 1 copy).
- **new** = current + 2 augmented copies of every training-round device window (weight 1 each). Each copy:
  time shift (window start moved by U(-0.5, +0.5) s within its take, clipped to the take), speed U(-5%, +5%)
  (read round(1 s x (1+s)) of the take, linearly resampled to 1 s), gain U(-6, +6) dB, and with probability 0.5
  mixing with a random noise window (another window, training rounds only) at SNR U(5, 20) dB; clipped to +-1
  (ADC rail). Same features, same HGB, same weights for the original windows. rng seeds: ESC mix 0, aug 1.

## Decisions / metrics (all on held-out windows only)
- Window level = 3-window causal smoothing (what the deployed bridge uses; as in all earlier reports).
- 5 s event level = mean of class probabilities over the last 9 windows (5 s at 50% overlap) ending at each
  window, same take only (fewer at the start of a take). One decision per window.
- 5-class: noise, walk, dig, cut, vehicle. 4-class: background = noise; person = walk; tool = dig + cut;
  vehicle = vehicle; grouped probabilities summed, then argmax.
- Reported: accuracy + macro-F1 for 5-class and 4-class x window / 5 s event x LORO / A->B / B->A.
- Threat vs no-threat AUC: score = 1 - P(noise), at window (smooth3) and 5 s event level.
- Abstention: top-class probability threshold 0.6 on the 5 s event, 4-class grouped (what the bridge will show;
  5-class also reported). Report share answered and accuracy on answered events.

## Deployment rule (declared)
Deploy v2 only if new beats current on LORO 5 s event-level 4-class accuracy by >= 0.03 AND new >= current on
A->B 5 s event-level 4-class accuracy. If deployed: retrain on all data (augmenting all device windows, noise
from all rounds) -> models/acoustic_device_v2.joblib + card; v1 kept; bridge --model v1|v2 (default v2).
Either way the bridge gets the 4-class display (5 s event average of sound windows, reset on a quiet window like
the smoother) with confidence, "type unclear" under 0.6; alert gate and threat score unchanged.

## Outputs
`ml/phase5e.py` (eval | train), `ml/outputs/real/phase5e.json`, `ml/outputs/real/phase5e.md`, `ml/test_phase5e.py`.
