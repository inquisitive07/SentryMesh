"""Shared inference helpers used by training evaluation and by ml_node.py:
temperature scaling, the model artifact wrapper, and the confidence + consecutive-window gate."""
from collections import deque

import joblib
import numpy as np

from ml.common import CLASSES, MODEL_FILE

NORMAL = "normal_noise"


def apply_temperature(proba, temperature):
    """Post-hoc calibration: p^(1/T) renormalised. T > 1 softens over-confident forests. C-portable (powf)."""
    q = np.power(np.clip(proba, 1e-9, 1.0), 1.0 / temperature)
    return q / q.sum(axis=-1, keepdims=True)


def full_proba(model, X, n_classes=len(CLASSES)):
    """predict_proba with one column per class even if a class was absent from training."""
    p = model.predict_proba(X)
    out = np.zeros((len(X), n_classes))
    out[:, np.asarray(model.classes_, dtype=int)] = p
    return out


class IntrusionClassifier:
    """Loads ml/models/sentrymesh_rf.joblib (or a train_state file) and predicts from raw 19-feature vectors."""

    def __init__(self, path=MODEL_FILE):
        b = joblib.load(path)
        self.model, self.scaler = b["model"], b["scaler"]
        self.temperature = float(b["temperature"])
        self.classes = list(b["classes"])
        self.threshold = float(b.get("threshold", 0.60))
        self.n_consec = int(b.get("n_consec", 2))
        self.feature_names = list(b["feature_names"])
        self.trained_on_synthetic = bool(b.get("trained_on_synthetic", False))

    def predict_proba(self, X):
        X = np.atleast_2d(np.asarray(X, dtype=np.float64))
        return apply_temperature(full_proba(self.model, self.scaler.transform(X), len(self.classes)), self.temperature)

    def predict(self, X):
        p = self.predict_proba(X)
        idx = p.argmax(axis=1)
        return idx, p[np.arange(len(p)), idx], p


class ConsecutiveGate:
    """False-alarm gating, one update per 1 s window (0.5 s hop).

    1. A window whose top probability is below `threshold` is treated as normal_noise (low_confidence=True).
    2. An alert becomes active only after `n_consec` consecutive windows agree on the SAME non-normal class.
    3. `onset` is True on the first window of a new alert (or when the active class changes).
    """

    def __init__(self, threshold=0.60, n_consec=2, normal=NORMAL):
        self.threshold, self.n_consec, self.normal = threshold, n_consec, normal
        self.history = deque(maxlen=n_consec)
        self._active = None

    def reset(self):
        self.history.clear()
        self._active = None

    def update(self, label, confidence):
        low = confidence < self.threshold
        raw = self.normal if low else label
        self.history.append((raw, float(confidence)))
        labels = [h[0] for h in self.history]
        active = len(labels) == self.n_consec and labels[0] != self.normal and len(set(labels)) == 1
        if active:
            out_label, out_conf = labels[0], float(np.mean([h[1] for h in self.history]))
        else:
            out_label, out_conf = self.normal, float(confidence)
        onset = active and self._active != out_label
        self._active = out_label if active else None
        return {"label": out_label, "confidence": out_conf, "active": active, "onset": onset, "low_confidence": low}
