"""Offline Calibrated HistGradientBoosting Trust Scorer and Causal History Tracker.

Enforces:
- Primary algorithm: HistGradientBoostingClassifier (scikit-learn).
- Primary target: Bad-240 operational unreliability (0 = reliable, 1 = unreliable).
- 27 features: 9 current completed-window factors + 9 rolling-3 + 9 expanding mean.
- Strictly offline training on 700 permitted training validator IDs using fresh V2 runs.
- Grouped out-of-fold calibration comparison by validator_id, including identity.
- Runtime inference loads saved Joblib artifact ONLY: no label file, no sealed sheet, no refit.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import base64
import hashlib
import io
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    precision_recall_fscore_support,
    roc_auc_score,
)
from sklearn.model_selection import GroupKFold

from trustchain.config import PathConfig, V2Config
from trustchain.config.secret_loader import decode_b64_payload, read_binary_or_b64_file


class IncrementalHistoryTracker:
    """Maintains per-run, per-validator causal rolling-3 and expanding means in O(N)."""

    def __init__(self, n_validators: int, config: Optional[V2Config] = None):
        self.config = config or V2Config()
        self.n = int(n_validators)
        self.base_cols = list(self.config.base_features)
        self.k_features = len(self.base_cols)
        self.span = int(self.config.history_span)

        self._ring: List[np.ndarray] = []
        self._cum_sum = np.zeros((self.n, self.k_features), dtype=np.float64)
        self._count = 0

    def fork(self) -> IncrementalHistoryTracker:
        fork = IncrementalHistoryTracker(self.n, self.config)
        fork._ring = self._ring.copy()
        fork._cum_sum[:] = self._cum_sum
        fork._count = self._count
        return fork

    def push_window(self, window_df: pd.DataFrame) -> np.ndarray:
        """Push one completed window (sorted by validator_id 0..N-1) and return (N, 27) matrix."""
        ordered = window_df.sort_values("validator_id")
        base_mat = ordered[self.base_cols].to_numpy(dtype=np.float64)
        if base_mat.shape != (self.n, self.k_features):
            raise ValueError(f"Expected shape ({self.n}, {self.k_features}), got {base_mat.shape}")

        self._ring.append(base_mat)
        if len(self._ring) > self.span:
            self._ring.pop(0)

        self._cum_sum += base_mat
        self._count += 1

        roll_mat = np.mean(np.stack(self._ring, axis=0), axis=0)
        exp_mat = self._cum_sum / float(self._count)
        return np.hstack([base_mat, roll_mat, exp_mat])


class PlattCalibrator:
    """Lightweight logistic/Platt probability calibrator over log-odds or scores."""

    def __init__(self) -> None:
        self._lr = LogisticRegression(C=1e6, solver="lbfgs")

    def fit(self, raw_probs: np.ndarray, y: np.ndarray) -> "PlattCalibrator":
        clipped = np.clip(raw_probs, 1e-6, 1.0 - 1e-6)
        logits = np.log(clipped / (1.0 - clipped)).reshape(-1, 1)
        self._lr.fit(logits, y)
        return self

    def predict_proba(self, raw_probs: np.ndarray) -> np.ndarray:
        clipped = np.clip(raw_probs, 1e-6, 1.0 - 1e-6)
        logits = np.log(clipped / (1.0 - clipped)).reshape(-1, 1)
        return self._lr.predict_proba(logits)[:, 1]


class IsotonicCalibrator:
    """Out-of-fold isotonic probability calibrator."""

    def __init__(self) -> None:
        self._iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")

    def fit(self, raw_probs: np.ndarray, y: np.ndarray) -> "IsotonicCalibrator":
        self._iso.fit(raw_probs, y)
        return self

    def predict_proba(self, raw_probs: np.ndarray) -> np.ndarray:
        return np.clip(self._iso.predict(raw_probs), 0.0, 1.0)


@dataclass
class OfflineTrustModelBundle:
    """Serializable production inference bundle (contains zero labels or ground truth)."""

    model_version: str
    schema_version: str
    target_name: str
    feature_names: Tuple[str, ...]
    calibration_method: str
    estimator: HistGradientBoostingClassifier
    calibrator: Any
    metadata: Dict[str, Any]

    def predict_p_bad(self, feature_matrix: np.ndarray) -> np.ndarray:
        raw_p = self.estimator.predict_proba(feature_matrix)[:, 1]
        if self.calibrator is not None:
            cal_p = self.calibrator.predict_proba(raw_p)
        else:
            cal_p = raw_p
        return np.clip(np.asarray(cal_p, dtype=np.float64), 0.0, 1.0)


class OfflineTrustScorer:
    """Runtime inference-only scorer loading a verified Joblib artifact."""

    def __init__(
        self,
        bundle: OfflineTrustModelBundle,
        config: Optional[V2Config] = None,
    ):
        self.bundle = bundle
        self.config = config or V2Config()
        expected = tuple(self.config.history_features)
        if tuple(bundle.feature_names) != expected:
            # Support matched reduced feature bundles (e.g. 21-feature no-bias ablation)
            missing = [f for f in bundle.feature_names if f not in expected]
            if missing:
                raise ValueError(f"Incompatible model features: {missing}")
        self._feature_indices = [expected.index(f) for f in bundle.feature_names]

    @classmethod
    def load(
        cls,
        model_path: Optional[Path] = None,
        config: Optional[V2Config] = None,
    ) -> "OfflineTrustScorer":
        env_model_b64 = os.environ.get("TRUSTCHAIN_MODEL_B64", "").strip()
        env_model = os.environ.get("TRUSTCHAIN_MODEL_PATH", "").strip()
        if model_path is None and not env_model and env_model_b64:
            bundle = joblib.load(io.BytesIO(decode_b64_payload(env_model_b64, source_name="TRUSTCHAIN_MODEL_B64")))
        else:
            path = Path(model_path) if model_path else (Path(env_model) if env_model else PathConfig().default_model_path)
            if not path.exists():
                raise FileNotFoundError(
                    f"Trained model artifact not found at {path}. "
                    f"Train it first with: python scripts/train_scorer.py"
                )
            if path.suffix.lower() in {".b64", ".txt"}:
                raw_bytes = read_binary_or_b64_file(path, source_name="TRUSTCHAIN_MODEL_PATH")
                bundle = joblib.load(io.BytesIO(raw_bytes))
            else:
                bundle = joblib.load(path)
        if not isinstance(bundle, OfflineTrustModelBundle):
            raise TypeError(f"Unexpected artifact type for model bundle: {type(bundle)}")
        return cls(bundle=bundle, config=config)

    def score_feature_matrix(self, full_27_matrix: np.ndarray) -> np.ndarray:
        """Predict p_bad = P(Bad-240 unreliable) for one completed window."""
        x = full_27_matrix[:, self._feature_indices]
        return self.bundle.predict_p_bad(x)


def make_histgb_estimator(seed: int = 42, max_iter: int = 120) -> HistGradientBoostingClassifier:
    """Create the primary HistGradientBoostingClassifier.

    Note: early_stopping is explicitly disabled so internal random splits never
    undermine validator-grouped out-of-fold validation or calibration.
    """
    return HistGradientBoostingClassifier(
        max_iter=max_iter,
        learning_rate=0.06,
        max_leaf_nodes=31,
        min_samples_leaf=30,
        l2_regularization=1.0,
        class_weight="balanced",
        early_stopping=False,
        random_state=seed,
    )


def fit_and_calibrate_offline_model(
    train_df: pd.DataFrame,
    feature_names: Sequence[str],
    target_col: str = "target_bad_240",
    seed: int = 42,
    n_splits: int = 5,
    training_provenance: Optional[Dict[str, Any]] = None,
    model_version: str = "histgb_bad240_v2.0",
) -> Tuple[OfflineTrustModelBundle, Dict[str, Any]]:
    """Train HistGradientBoosting on permitted training validators with grouped OOF calibration."""
    feat_tuple = tuple(feature_names)
    X = train_df[list(feat_tuple)].to_numpy(dtype=np.float64)
    y = train_df[target_col].to_numpy(dtype=np.int64)
    groups = train_df["validator_id"].to_numpy(dtype=np.int64)

    gkf = GroupKFold(n_splits=n_splits)
    oof_raw = np.zeros(len(y), dtype=np.float64)

    for fold_idx, (tr_idx, val_idx) in enumerate(gkf.split(X, y, groups)):
        est = make_histgb_estimator(seed=seed + fold_idx)
        est.fit(X[tr_idx], y[tr_idx])
        oof_raw[val_idx] = est.predict_proba(X[val_idx])[:, 1]

    # Evaluate uncalibrated, Platt, and Isotonic calibration on grouped OOF predictions
    brier_raw = float(brier_score_loss(y, oof_raw))

    # Nested grouped cross-validation inside OOF predictions to select calibrator cleanly
    platt_oof = np.zeros_like(oof_raw)
    iso_oof = np.zeros_like(oof_raw)
    for _, (tr_idx, val_idx) in enumerate(gkf.split(X, y, groups)):
        p_cal = PlattCalibrator().fit(oof_raw[tr_idx], y[tr_idx])
        i_cal = IsotonicCalibrator().fit(oof_raw[tr_idx], y[tr_idx])
        platt_oof[val_idx] = p_cal.predict_proba(oof_raw[val_idx])
        iso_oof[val_idx] = i_cal.predict_proba(oof_raw[val_idx])

    brier_platt = float(brier_score_loss(y, platt_oof))
    brier_iso = float(brier_score_loss(y, iso_oof))

    if brier_iso <= brier_platt and brier_iso < brier_raw:
        cal_name = "isotonic"
        calibrator = IsotonicCalibrator().fit(oof_raw, y)
        oof_cal = iso_oof
        brier_cal = brier_iso
    elif brier_platt < brier_raw:
        cal_name = "platt_sigmoid"
        calibrator = PlattCalibrator().fit(oof_raw, y)
        oof_cal = platt_oof
        brier_cal = brier_platt
    else:
        cal_name = "none"
        calibrator = None
        oof_cal = oof_raw
        brier_cal = brier_raw

    # Fit final production estimator on all permitted training rows
    final_est = make_histgb_estimator(seed=seed)
    final_est.fit(X, y)

    oof_pred = (oof_cal >= 0.5).astype(int)
    prec, rec, f1, _ = precision_recall_fscore_support(y, oof_pred, average="binary", zero_division=0)
    cm = confusion_matrix(y, oof_pred).tolist()
    val_metrics = {
        "oof_roc_auc": float(roc_auc_score(y, oof_cal)),
        "oof_pr_auc": float(average_precision_score(y, oof_cal)),
        "oof_brier_uncalibrated": brier_raw,
        "oof_brier_platt": brier_platt,
        "oof_brier_isotonic": brier_iso,
        "oof_brier_selected": brier_cal,
        "oof_precision_at_0_5": float(prec),
        "oof_recall_at_0_5": float(rec),
        "oof_f1_at_0_5": float(f1),
        "oof_confusion_matrix": cm,
        "n_train_rows": int(len(y)),
        "n_train_validators": int(len(np.unique(groups))),
    }

    metadata = {
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "model_version": model_version,
        "schema_version": V2Config().schema_version,
        "target": "is_bad_240_dynamic_reliability",
        "feature_names": list(feat_tuple),
        "calibration_method": cal_name,
        "sklearn_version": sklearn.__version__,
        "numpy_version": np.__version__,
        "validation_metrics": val_metrics,
        "provenance": training_provenance or {},
    }

    bundle = OfflineTrustModelBundle(
        model_version=model_version,
        schema_version=V2Config().schema_version,
        target_name="is_bad_240_dynamic_reliability",
        feature_names=feat_tuple,
        calibration_method=cal_name,
        estimator=final_est,
        calibrator=calibrator,
        metadata=metadata,
    )
    return bundle, val_metrics


def save_model_bundle(bundle: OfflineTrustModelBundle, out_path: Path) -> str:
    """Persist Joblib bundle and return its SHA-256 hex digest."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, out_path, compress=3)
    return hashlib.sha256(out_path.read_bytes()).hexdigest()


def non_ml_agreement_scores(window_df: pd.DataFrame) -> np.ndarray:
    """Simple non-ML reliability benchmark derived directly from agreement/uptime."""
    ordered = window_df.sort_values("validator_id")
    disagree = ordered["disagree_rate"].to_numpy(dtype=np.float64)
    uptime = ordered["uptime"].to_numpy(dtype=np.float64)
    # Combine disagreement with uptime shortfall onto [0, 1]
    score = 0.7 * np.clip(disagree * 2.5, 0.0, 1.0) + 0.3 * np.clip(1.0 - uptime, 0.0, 1.0)
    return np.clip(score, 0.0, 1.0)
