"""Fit and calibrate the Version 4 reliability scorer on causal validator observations."""
import hashlib
import importlib.util
import json
import os
from functools import lru_cache
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier
from threadpoolctl import threadpool_limits

from .ml_bundle import OfflineTrustModelBundle, PlattCalibrator

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data/training/manifest.json"
BASE = ("uptime", "latency_rel_mean", "latency_rel_p95", "approve_rate", "agree_accept",
        "agree_reject", "disagree_rate", "bias_score_max", "bias_n_flagged")
FEATURES = tuple(name + suffix for suffix in ("", "_roll3", "_expmean") for name in BASE)
SNAPSHOT_INTERVAL = 100


def training_inputs():
    data = os.environ.get("EDI_TRAINING_DATA")
    script = os.environ.get("EDI_TRAINING_SCRIPT")
    if not data and not script:
        return MANIFEST, fit_reliability
    if not (data and script and Path(data).is_file() and Path(script).is_file()):
        raise ValueError("Custom retraining requires both a data file and an adapter script.")
    spec = importlib.util.spec_from_file_location("edi_training_recipe", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not callable(getattr(module, "train", None)):
        raise ValueError("Custom training adapter must provide train().")
    return Path(data), module.train


def archived_features(path):
    """Construct lagged features within one split and validator, in window order."""
    frame = pq.read_table(path, columns=["window", "validator_id", "truth_label_good", *BASE]).to_pandas()
    frame.sort_values(["validator_id", "window"], inplace=True, ignore_index=True)
    if frame.duplicated(["validator_id", "window"]).any():
        raise ValueError(f"Duplicate validator window in {path}")
    group = frame.groupby("validator_id", sort=False)
    counts = (group.cumcount().to_numpy() + 1)[:, None]
    current = frame[list(BASE)].to_numpy(dtype=np.float32)
    previous = group[list(BASE)].shift(1, fill_value=0).to_numpy(dtype=np.float32)
    older = group[list(BASE)].shift(2, fill_value=0).to_numpy(dtype=np.float32)
    recent = (current + previous + older) / np.minimum(counts, 3)
    expanding = group[list(BASE)].cumsum().to_numpy() / counts
    labels = frame["truth_label_good"].to_numpy()
    if not np.isin(labels, [0, 1]).all():
        raise ValueError(f"Missing binary training labels in {path}")
    return np.column_stack((current, recent, expanding)).astype("float32"), (1-labels).astype("uint8")


@lru_cache(maxsize=1)
def archive(manifest):
    splits = {part["split"]: part for part in json.loads(manifest.read_text())["files"]}
    result = []
    for number in range(1, 6):
        part = splits[f"train_{number:02d}"]
        path = manifest.parent / part["file"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != part["sha256"]:
            raise ValueError(f"Training data fingerprint mismatch: {path.name}")
        features, labels = archived_features(path)
        # Ten disjoint, stratified slices. One complete warm-up covers every archived row.
        folds = np.empty(len(labels), dtype=np.uint8)
        rng = np.random.default_rng(20260205 + number)
        for label in (0, 1):
            indices = rng.permutation(np.flatnonzero(labels == label))
            folds[indices] = np.arange(len(indices)) % 10
        result.append((features, labels, folds))
    return result


def fit_reliability(manifest, windows, previous_bundle, round_number):
    if previous_bundle is not None and tuple(previous_bundle.feature_names) != FEATURES:
        raise ValueError("Unexpected ML feature order")
    fold = max(0, round_number // 1000 - 1) % 10
    fit_x, fit_y, cal_x, cal_y = [], [], [], []
    for number, (features, labels, folds) in enumerate(archive(manifest), start=1):
        selected = folds == fold
        xs, ys = (cal_x, cal_y) if number == 5 else (fit_x, fit_y)
        xs.append(features[selected])
        ys.append(labels[selected])

    archive_fit_rows = len(np.concatenate(fit_y))
    archive_cal_rows = len(cal_y[0])
    # Reserve a fixed group of validators for calibrating the live domain.
    # IDs select disjoint folds only; neither IDs nor role labels enter the predictor.
    for features, labels, calibrate in windows:
        fit_x.append(features[~calibrate])
        fit_y.append(labels[~calibrate])
        cal_x.append(features[calibrate])
        cal_y.append(labels[calibrate])
    x, y = np.concatenate(fit_x), np.concatenate(fit_y)
    cx, cy = np.concatenate(cal_x), np.concatenate(cal_y)
    weights = np.ones(len(y))
    if len(y) > archive_fit_rows:
        weights[archive_fit_rows:] = archive_fit_rows / (len(y) - archive_fit_rows)
    cw = np.ones(len(cy))
    if len(cy) > archive_cal_rows:
        cw[archive_cal_rows:] = archive_cal_rows / (len(cy) - archive_cal_rows)
    estimator = HistGradientBoostingClassifier(max_iter=120, learning_rate=.06, max_leaf_nodes=31,
        min_samples_leaf=30, l2_regularization=1.0, class_weight="balanced", early_stopping=False, random_state=42)
    with threadpool_limits(limits=2):
        estimator.fit(x, y, sample_weight=weights)
        calibrator = PlattCalibrator()
        calibrator.fit(estimator.predict_proba(cx)[:, 1], cy, sample_weight=cw)
    return OfflineTrustModelBundle(
        model_version=f"edi-v4-r{round_number:07d}", schema_version="2.0",
        target_name="unreliable_validator", feature_names=FEATURES,
        calibration_method="platt_sigmoid", estimator=estimator, calibrator=calibrator,
        metadata=dict(sklearn_version=sklearn.__version__, round=round_number, archive_fold=fold,
                      archive_fit_rows=archive_fit_rows, archive_calibration_rows=archive_cal_rows,
                      live_fit_rows=len(y)-archive_fit_rows, live_calibration_rows=len(cy)-archive_cal_rows,
                      live_labels="offline simulator role; honest=0, simulated unreliable roles=1"))


if __name__ == "__main__":
    import joblib
    output = ROOT / "models/trustchain_v4.joblib"
    bundle = fit_reliability(MANIFEST, (), None, 0)
    temp = output.with_suffix(".tmp")
    joblib.dump(bundle, temp)
    temp.replace(output)
    print(bundle.model_version, bundle.metadata)
