"""Shared constants for the SentryMesh ML pipeline."""
from pathlib import Path

ML_DIR = Path(__file__).resolve().parent

# Exact enum strings from schema.IntrusionClass. The ORDER defines the class index used everywhere.
CLASSES = ["normal_noise", "walk_run", "vehicle", "digging", "climbing_cutting"]

FS = 4000            # Hz, every signal is resampled to this rate
WINDOW = FS          # 1 second
HOP = FS // 2        # 0.5 s hop = 50% overlap

RAW_DIR = ML_DIR / "data" / "raw"
SYNTH_DIR = ML_DIR / "data" / "synthetic"
PROCESSED_DIR = ML_DIR / "data" / "processed"
MODELS_DIR = ML_DIR / "models"
EVAL_DIR = ML_DIR / "evaluation"

FEATURES_FILE = PROCESSED_DIR / "features.npz"
META_FILE = PROCESSED_DIR / "meta.json"
TRAIN_STATE_FILE = MODELS_DIR / "train_state.joblib"
MODEL_FILE = MODELS_DIR / "sentrymesh_rf.joblib"
HEADER_FILE = MODELS_DIR / "sentrymesh_model.h"
