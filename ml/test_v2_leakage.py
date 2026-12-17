"""Step 1 verification: zero-leakage provenance tests for v2 across every CV fold."""
import numpy as np
from sklearn.model_selection import StratifiedGroupKFold

from augment_dataset import build_fold_training_data, load_esc_demo_clips, load_real_with_activity
from features_v2 import N_MELS
import real_eval as R


def _all_splits(y, rnd, takes):
    sgkf = StratifiedGroupKFold(n_splits=5)
    return [
        ("LORO", True, [(r, np.flatnonzero(rnd != r), np.flatnonzero(rnd == r)) for r in R.ROUNDS]),
        ("A->B", True, [("A->B", np.flatnonzero(np.isin(rnd, R.MORNING)), np.flatnonzero(np.isin(rnd, R.AFTERNOON)))]),
        ("B->A", True, [("B->A", np.flatnonzero(np.isin(rnd, R.AFTERNOON)), np.flatnonzero(np.isin(rnd, R.MORNING)))]),
        ("5Fold-Take", False, [(f"G{k}", tr, te) for k, (tr, te) in enumerate(sgkf.split(np.zeros((len(y), 1)), y, groups=takes))]),
    ]


def test_v2_zero_leakage_across_all_folds():
    rows, _ = load_real_with_activity()
    y = np.array([R.RCLS.index(r["cls"]) for r in rows], dtype=np.int64)
    rnd = np.array([r["round"] for r in rows])
    takes = np.array([r["take"] for r in rows])
    esc_clips = load_esc_demo_clips()

    M_dummy = np.zeros((len(rows), N_MELS, 30), dtype=np.float32)
    X_dummy = np.zeros((len(rows), 180), dtype=np.float32)
    noise_takes_all = set(takes[y == 0])
    rng = np.random.default_rng(42)

    for suite, check_round, folds in _all_splits(y, rnd, takes):
        for fname, tr_idx, te_idx in folds:
            tr_takes = set(takes[tr_idx])
            te_takes = set(takes[te_idx])
            tr_rounds = set(rnd[tr_idx])
            te_rounds = set(rnd[te_idx])

            assert tr_takes.isdisjoint(te_takes), f"{suite}/{fname}: train/test take overlap"
            if check_round:
                assert tr_rounds.isdisjoint(te_rounds), f"{suite}/{fname}: train/test round overlap"

            _, _, _, _, st, meta = build_fold_training_data(
                rows, y, tr_idx, M_dummy, X_dummy, esc_clips, rng,
                n_aug=1, n_esc_aug=1, return_meta=True,
            )
            assert len(meta) == st["total"]

            for item in meta:
                if item["kind"] in ("real", "real_aug"):
                    assert item["source_take"] in tr_takes, f"{suite}/{fname}: leaked source_take {item['source_take']}"
                    assert item["source_take"] not in te_takes, f"{suite}/{fname}: test take in train"
                    if check_round:
                        assert item["source_round"] in tr_rounds
                        assert item["source_round"] not in te_rounds
                if item["mixup_take"] is not None:
                    assert item["mixup_take"] in tr_takes, f"{suite}/{fname}: leaked mixup_take {item['mixup_take']}"
                    assert item["mixup_take"] not in te_takes
                if item["noise_take"] is not None:
                    assert item["noise_take"] in tr_takes, f"{suite}/{fname}: leaked noise_take {item['noise_take']}"
                    assert item["noise_take"] not in te_takes
                    assert item["noise_take"] in noise_takes_all
