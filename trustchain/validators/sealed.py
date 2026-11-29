"""Sealed ground-truth integrity verification and restricted post-reveal helper."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Optional
import pandas as pd

from trustchain.config import PathConfig


def verify_sealed_hash(
    csv_path: Optional[Path] = None,
    sha_path: Optional[Path] = None,
) -> tuple[bool, str, str]:
    """Verify sealed/answer_sheet.csv against its committed SHA-256 hash."""
    paths = PathConfig()
    c_path = Path(csv_path) if csv_path else paths.sealed_answer_sheet
    s_path = Path(sha_path) if sha_path else paths.sealed_sha256

    computed = hashlib.sha256(c_path.read_bytes()).hexdigest().lower()
    expected = s_path.read_text(encoding="utf-8").strip().split()[0].lower()
    return (computed == expected), computed, expected


def load_train_labels_only(labels_path: Optional[Path] = None) -> pd.DataFrame:
    """Load ONLY the 700 permitted offline training labels (never sealed test IDs)."""
    path = Path(labels_path) if labels_path else PathConfig().train_labels
    if not path.exists():
        raise FileNotFoundError(f"Training labels file not found: {path}")
    return pd.read_csv(path)


def load_held_out_ids(test_ids_path: Optional[Path] = None) -> set[int]:
    """Load the 300 held-out validator IDs (ID list only, no labels)."""
    path = Path(test_ids_path) if test_ids_path else PathConfig().test_validator_ids
    if not path.exists():
        raise FileNotFoundError(f"Held-out validator IDs file not found: {path}")
    df = pd.read_csv(path)
    return set(df["validator_id"].astype(int).tolist())


def load_sealed_for_authorized_reveal(
    authorized: bool = False,
    csv_path: Optional[Path] = None,
    sha_path: Optional[Path] = None,
) -> pd.DataFrame:
    """Explicitly gated loader for post-reveal evaluation scripts only."""
    if not authorized:
        raise PermissionError(
            "Sealed ground truth cannot be accessed outside explicit post-reveal evaluation."
        )
    ok, comp, exp = verify_sealed_hash(csv_path, sha_path)
    if not ok:
        raise RuntimeError(f"Sealed SHA-256 verification failed: {comp} != {exp}")
    c_path = Path(csv_path) if csv_path else PathConfig().sealed_answer_sheet
    return pd.read_csv(c_path)
