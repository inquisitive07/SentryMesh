"""Shared settings for the SentryMesh ML pipeline."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "outputs"
ESC50_DIR = DATA_DIR / "ESC-50"          # cloned by build_dataset.py if missing
ESC50_URL = "https://github.com/karolpiczak/ESC-50.git"

# Signal settings: match the ESP32 ADC plan in the methodology (2-4 kHz, 1 s windows, 50% overlap)
FS = 4000
WIN = FS            # 1 s window
HOP = FS // 2       # 50% overlap

# SentryMesh classes (same codes as backend/schema.py)
CLASSES = ["normal_noise", "walk_run", "vehicle", "climbing_cutting"]
# "digging" is in the full design but ESC-50 has no digging sound, so it needs our own field data.

# ESC-50 category -> SentryMesh class (acoustic source)
ESC50_MAP = {
    # environmental / non-threat sounds, incl. livestock and weather
    "rain": "normal_noise", "wind": "normal_noise", "thunderstorm": "normal_noise",
    "crickets": "normal_noise", "insects": "normal_noise", "chirping_birds": "normal_noise",
    "dog": "normal_noise", "cow": "normal_noise",
    "footsteps": "walk_run",
    "engine": "vehicle", "train": "vehicle",
    "hand_saw": "climbing_cutting", "chainsaw": "climbing_cutting",
}

# Alert gate (README 3.5): confidence threshold + consecutive windows
CONF_THRESHOLD = 0.6
CONSECUTIVE = 2

# Model size kept small for the ESP32
RF_PARAMS = dict(n_estimators=25, max_depth=10, min_samples_leaf=2,
                 class_weight="balanced_subsample", random_state=42, n_jobs=-1)
