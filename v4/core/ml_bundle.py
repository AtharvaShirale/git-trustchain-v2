"""Self-contained copy of the model classes used by the bundled joblib file.

The artifact ``bank/models/trustchain_histgb_v2.joblib`` was trained with the
classes in ``trustchain.ml.scorer``. When the bank app runs on its own (only the
``bank/`` folder plus its dependencies), that package may not exist, and
``joblib.load`` fails with ``ModuleNotFoundError: trustchain.ml.scorer``.

This module holds the original ``OfflineTrustModelBundle`` and
``PlattCalibrator`` definitions so the artifact can always be unpickled. It also
registers the classes under the module names stored inside the pickle, but only
when the real ``trustchain.ml.scorer`` module cannot be imported.
"""

from __future__ import annotations

import sys
import types
from dataclasses import dataclass
from typing import Any, Dict, Tuple

import numpy as np
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

EXPECTED_SKLEARN = "1.8.0"


class PlattCalibrator:
    """Logistic (Platt) probability calibrator over the raw probability logits."""

    def __init__(self) -> None:
        self._lr = LogisticRegression(C=1e6, solver="lbfgs")

    def fit(self, raw_probs: np.ndarray, y: np.ndarray, sample_weight=None) -> "PlattCalibrator":
        clipped = np.clip(raw_probs, 1e-6, 1.0 - 1e-6)
        logits = np.log(clipped / (1.0 - clipped)).reshape(-1, 1)
        self._lr.fit(logits, y, sample_weight=sample_weight)
        return self

    def predict_proba(self, raw_probs: np.ndarray) -> np.ndarray:
        clipped = np.clip(raw_probs, 1e-6, 1.0 - 1e-6)
        logits = np.log(clipped / (1.0 - clipped)).reshape(-1, 1)
        return self._lr.predict_proba(logits)[:, 1]


class IsotonicCalibrator:
    """Isotonic probability calibrator (kept for bundles that use it)."""

    def __init__(self) -> None:
        self._iso = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")

    def fit(self, raw_probs: np.ndarray, y: np.ndarray) -> "IsotonicCalibrator":
        self._iso.fit(raw_probs, y)
        return self

    def predict_proba(self, raw_probs: np.ndarray) -> np.ndarray:
        return np.clip(self._iso.predict(raw_probs), 0.0, 1.0)


@dataclass
class OfflineTrustModelBundle:
    """Serializable inference bundle (no labels or ground truth inside)."""

    model_version: str
    schema_version: str
    target_name: str
    feature_names: Tuple[str, ...]
    calibration_method: str
    estimator: Any
    calibrator: Any
    metadata: Dict[str, Any]

    def predict_p_bad(self, feature_matrix: np.ndarray) -> np.ndarray:
        raw_p = self.estimator.predict_proba(feature_matrix)[:, 1]
        if self.calibrator is not None:
            cal_p = self.calibrator.predict_proba(raw_p)
        else:
            cal_p = raw_p
        return np.clip(np.asarray(cal_p, dtype=np.float64), 0.0, 1.0)


def install_offline_module_aliases() -> bool:
    """Make the pickled class paths importable when ``trustchain`` is absent.

    Returns True when the local classes were registered, False when the real
    ``trustchain.ml.scorer`` module is available (then it is used as-is).
    """
    sys.modules.setdefault("core.ml_bundle", sys.modules[__name__])
    try:
        import trustchain.ml.scorer as real_scorer  # noqa: F401

        if hasattr(real_scorer, "OfflineTrustModelBundle") and hasattr(
            real_scorer, "PlattCalibrator"
        ):
            return False
    except Exception:
        pass

    scorer = sys.modules.get("trustchain.ml.scorer")
    if scorer is None:
        scorer = types.ModuleType("trustchain.ml.scorer")
        scorer.__path__ = []  # type: ignore[attr-defined]

    ml_pkg = sys.modules.get("trustchain.ml")
    if ml_pkg is None:
        ml_pkg = types.ModuleType("trustchain.ml")
        ml_pkg.__path__ = []  # type: ignore[attr-defined]

    root = sys.modules.get("trustchain")
    if root is None:
        root = types.ModuleType("trustchain")
        root.__path__ = []  # type: ignore[attr-defined]

    scorer.PlattCalibrator = PlattCalibrator  # type: ignore[attr-defined]
    scorer.IsotonicCalibrator = IsotonicCalibrator  # type: ignore[attr-defined]
    scorer.OfflineTrustModelBundle = OfflineTrustModelBundle  # type: ignore[attr-defined]
    ml_pkg.scorer = scorer  # type: ignore[attr-defined]
    root.ml = ml_pkg  # type: ignore[attr-defined]

    sys.modules["trustchain"] = root
    sys.modules["trustchain.ml"] = ml_pkg
    sys.modules["trustchain.ml.scorer"] = scorer
    return True
