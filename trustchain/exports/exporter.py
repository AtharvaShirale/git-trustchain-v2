"""Versioned public-safe data contract exporters for TrustChain V2."""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List
import numpy as np
import pandas as pd

from trustchain.config import V2Config
from trustchain.simulation import SimulationRunResult


def sanitize_for_json(obj: Any) -> Any:
    """Recursively convert NaN/Inf and NumPy scalars into RFC-8259 compliant JSON values."""
    if isinstance(obj, dict):
        return {str(k): sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [sanitize_for_json(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [sanitize_for_json(v) for v in obj.tolist()]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        val = float(obj)
        return val if math.isfinite(val) else None
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return obj


def export_trust_scores_csv(run: SimulationRunResult, out_path: Path) -> Path:
    """Export compatibility trust_scores.csv with exact columns: window,validator_id,p_bad."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(run.trust_rows)[["window", "validator_id", "p_bad"]]
    df.to_csv(out_path, index=False, lineterminator="\n")
    return out_path


def export_trust_schedule_metadata(run: SimulationRunResult, out_path: Path) -> Path:
    """Export extended causal application mapping (window -> applied_from_slot -> p_bad)."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(run.trust_rows)
    df.to_parquet(out_path, index=False)
    return out_path


def export_versioned_json(payload: Dict[str, Any], out_path: Path, run_id: str, model_version: str = "histgb_bad240_v2.0") -> Path:
    """Write a version-stamped JSON artifact safely for analytics/UI."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    envelope = {
        "schema_version": V2Config().schema_version,
        "run_id": run_id,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "model_version": model_version,
        "target_definition": "Bad-240 operational unreliability (proposer-selection evaluation on Bad-200)",
        **payload,
    }
    out_path.write_text(json.dumps(sanitize_for_json(envelope), indent=2, allow_nan=False), encoding="utf-8")
    return out_path
