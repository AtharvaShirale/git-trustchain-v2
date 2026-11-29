#!/usr/bin/env python3
"""Trust Scorer for TrustChain validators.

Reads windows.parquet (or accepts an engine reference / window features dataframe)
and outputs trust_scores.csv with columns:
  window, validator_id, p_bad

Strictly causal:
  - Window 0 uses a neutral prior (0.20, representing the 20% bad proportion in population).
  - Score for window w uses ONLY windows < w.
  - Employs the 27 history-feature model (base 9 features + rolling-3 mean + expanding mean).
  - Trained ONLY on labels/train_labels.csv (no sealed sheet used or required).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Optional, Union

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier

# Ensure predictable performance with 1 thread
os.environ.setdefault("OMP_NUM_THREADS", "1")

PACKAGE_ROOT = Path(__file__).resolve().parent

FEATURES = [
    "uptime",
    "latency_rel_mean",
    "latency_rel_p95",
    "approve_rate",
    "agree_accept",
    "agree_reject",
    "disagree_rate",
    "bias_score_max",
    "bias_n_flagged",
]

HISTORY_SPAN = 3
HISTORY_FEATURES = (
    FEATURES
    + [f"{f}_roll{HISTORY_SPAN}" for f in FEATURES]
    + [f"{f}_expmean" for f in FEATURES]
)

NEUTRAL_PRIOR = 0.20


def add_history_features(df: pd.DataFrame, span: int = HISTORY_SPAN) -> pd.DataFrame:
    """Add causal per-validator aggregates of the 9 factors (past windows only).

    Optimized fast path for standard regular validator grid layouts, falling back to groupby.
    """
    out = df.sort_values(["window", "validator_id"]).reset_index(drop=True).copy()
    val_ids = np.sort(out["validator_id"].unique())
    w_ids = np.sort(out["window"].unique())
    W = len(w_ids)
    V = len(val_ids)

    # Check if df is a complete regular grid: W windows x V validators
    is_grid = (
        len(out) == W * V
        and (out["validator_id"].to_numpy().reshape(W, V) == val_ids).all()
        and (out["window"].to_numpy().reshape(W, V) == w_ids[:, None]).all()
    )

    if is_grid:
        for f in FEATURES:
            mat = out[f].to_numpy(dtype=np.float64).reshape(W, V)
            r_mat = np.empty_like(mat)
            r_mat[0] = mat[0]
            if W > 1:
                r_mat[1] = (mat[0] + mat[1]) / 2.0
            for w in range(2, W):
                r_mat[w] = (mat[w - 2] + mat[w - 1] + mat[w]) / 3.0

            e_mat = np.cumsum(mat, axis=0) / np.arange(1, W + 1, dtype=np.float64)[:, None]
            out[f"{f}_roll{span}"] = r_mat.reshape(-1)
            out[f"{f}_expmean"] = e_mat.reshape(-1)
        return out

    # Fallback to standard groupby transform
    out_gb = df.sort_values(["validator_id", "window"]).reset_index(drop=True).copy()
    grouped = out_gb.groupby("validator_id", sort=False)
    for feature in FEATURES:
        out_gb[f"{feature}_roll{span}"] = grouped[feature].transform(
            lambda s: s.rolling(span, min_periods=1).mean()
        )
        out_gb[f"{feature}_expmean"] = grouped[feature].transform(
            lambda s: s.expanding().mean()
        )
    return out_gb.sort_values(["window", "validator_id"]).reset_index(drop=True)


def new_model(seed: int = 0, max_iter: int = 50) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(
        max_iter=max_iter,
        learning_rate=0.08,
        max_leaf_nodes=31,
        min_samples_leaf=20,
        l2_regularization=1.0,
        class_weight="balanced",
        random_state=seed,
    )


def load_train_labels(labels_path: Optional[Union[str, Path]] = None) -> pd.DataFrame:
    if labels_path:
        path = Path(labels_path)
    else:
        path = PACKAGE_ROOT / "labels" / "train_labels.csv"
        if not path.exists():
            alt_path = PACKAGE_ROOT / "data" / "train_labels.csv"
            if alt_path.exists():
                path = alt_path

    if not path.exists():
        raise FileNotFoundError(f"Training labels not found at {path}")

    return pd.read_csv(path)[["validator_id", "is_bad_200"]]


def compute_trust_scores_from_windows(
    windows_df: pd.DataFrame,
    labels_df: Optional[pd.DataFrame] = None,
    seed: int = 0,
) -> pd.DataFrame:
    """Compute strictly causal trust scores for all windows in windows_df."""
    if labels_df is None:
        labels_df = load_train_labels()

    train_ids = set(labels_df["validator_id"].tolist())
    train_labels_map = dict(zip(labels_df["validator_id"], labels_df["is_bad_200"].astype(int)))

    # Compute causal history features across all windows
    windows_with_hist = add_history_features(windows_df)
    unique_windows = sorted(windows_df["window"].unique())

    all_rows = []

    for w in unique_windows:
        w_rows = windows_with_hist[windows_with_hist["window"] == w].sort_values("validator_id")
        n_validators = len(w_rows)

        if w == 0:
            # Window 0: Neutral prior for all validators
            p_bad = np.full(n_validators, NEUTRAL_PRIOR, dtype=np.float64)
        else:
            # Strictly past windows: windows < w
            past = windows_with_hist[windows_with_hist["window"] < w]
            # Restrict training rows to validators in the training set
            past_train = past[past["validator_id"].isin(train_ids)].copy()

            if past_train.empty:
                p_bad = np.full(n_validators, NEUTRAL_PRIOR, dtype=np.float64)
            else:
                past_train["target"] = past_train["validator_id"].map(train_labels_map)
                y_train = past_train["target"].to_numpy(dtype=np.int64)

                if len(np.unique(y_train)) < 2:
                    p_bad = np.full(n_validators, NEUTRAL_PRIOR, dtype=np.float64)
                else:
                    X_train = past_train[HISTORY_FEATURES].to_numpy(dtype=np.float64)
                    model = new_model(seed=seed)
                    model.fit(X_train, y_train)

                    X_curr = w_rows[HISTORY_FEATURES].to_numpy(dtype=np.float64)
                    p_bad = model.predict_proba(X_curr)[:, 1]

        # Clip p_bad to valid [0.0, 1.0] range
        p_bad = np.clip(p_bad, 0.0, 1.0)

        for vid, p in zip(w_rows["validator_id"], p_bad):
            all_rows.append({
                "window": int(w),
                "validator_id": int(vid),
                "p_bad": float(np.round(p, 4)),
            })

    return pd.DataFrame(all_rows)


def main():
    parser = argparse.ArgumentParser(description="Score validators causally from window features.")
    parser.add_argument("--windows", type=str, default=None, help="Path to windows.parquet")
    parser.add_argument("--labels", type=str, default=None, help="Path to train_labels.csv")
    parser.add_argument("--output", type=str, default="trust_scores.csv", help="Path to output trust_scores.csv")
    parser.add_argument("--seed", type=int, default=0, help="Random seed for model training")
    args = parser.parse_args()

    if args.windows:
        windows_path = Path(args.windows)
    else:
        candidates = [
            PACKAGE_ROOT.parent / "Sarthak's Work" / "outputs" / "sample_experiment" / "windows.parquet",
            PACKAGE_ROOT / "data" / "windows.parquet",
        ]
        windows_path = next((c for c in candidates if c.exists()), None)
        if not windows_path:
            raise FileNotFoundError("Could not find a windows.parquet file. Please specify --windows.")

    print(f"Loading window features from {windows_path}...")
    windows_df = pd.read_parquet(windows_path)
    
    labels_df = load_train_labels(args.labels)
    print(f"Loaded {len(labels_df)} training labels.")

    print(f"Computing causal trust scores across {windows_df['window'].nunique()} windows...")
    scores_df = compute_trust_scores_from_windows(windows_df, labels_df=labels_df, seed=args.seed)

    out_path = Path(args.output)
    scores_df.to_csv(out_path, index=False)
    print(f"Successfully wrote {len(scores_df)} scores to {out_path}.")


if __name__ == "__main__":
    main()
