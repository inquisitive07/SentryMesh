# Report figures (deployed models)

Made by `python make_figures_report.py` (in `ml/`) from saved held-out results only: `../threat.json` +
`../threat_scores.npz` (threat_eval.py, mic model v1, threat score = 1 - P(background) >= 0.5), `../phase5e.json`
(current recipe, leave-one-round-out) and `models/piezo_sim_card.json` + the saved vibration model. dpi 200.

- `detection_accuracy.png`: intrusion vs background accuracy of mic model v1 on held-out rounds: 84% per 1 s window, 91% per recording.
- `detection_confusion.png`: 2x2 intrusion/background confusion matrix per 1 s window on held-out rounds (counts and row %).
- `detection_roc.png`: ROC curves for intrusion vs background on held-out rounds (AUC 0.85) and on an unseen spot (A->B 0.81, B->A 0.87).
- `detection_per_take.png`: per recording, 43 of 44 intrusion recordings detected and 8 of 12 background recordings correctly left alone.
- `confident_accuracy.png`: 4-group type (background, person, tool, vehicle) per 5 s event: 72% correct on the 47% of events answered with confidence >= 60% (57% on all events, chance 25%).
- `piezo_accuracy.png`: vibration classifier accuracy 74% and macro-F1 0.75 on its held-out test set of modelled vibration signatures with real sensor noise (not field recordings; on the field-session piezo, not ground-coupled, it scored 0.21).
- `piezo_confusion.png`: 5-class confusion matrix (row %) of the vibration classifier on the same held-out test set.
- `piezo_per_class.png`: per-class recall of the vibration classifier on the same held-out test set (vehicle highest at 90%, walk/run lowest at 62%).
- `piezo_features.png`: the vibration classifier's 10 most important features (crest factor, RMS and dominant frequency lead).

Caveat: `ml/real/` (56 device recordings, one day, two spots) was used for earlier model choices too, so the mic
numbers are held-out by round/spot but not from a fresh data set.
