"""Sealed Answer Sheet and Public Validator Data module for TrustChain.
Generates the secret ground-truth answer sheet with its SHA-256 hash for Aditya's
final verification, while publishing only public columns for the rest of the team.
"""

from pathlib import Path
from typing import Optional, Tuple
import hashlib
import numpy as np
import pandas as pd

from .config import Config
from .registry import ValidatorRegistry, load_registry, get_public_validators


def create_sealed_answer_sheet(
    registry: Optional[ValidatorRegistry] = None,
    out_dir: Optional[str] = None,
    config: Optional[Config] = None,
) -> Tuple[str, str]:
    """Generate the private ground truth answer sheet and write its SHA-256 hash.
    
    Returns:
      (csv_path, sha256_hash)
    """
    cfg = config or (registry.config if registry else Config())
    reg = registry or load_registry(config=cfg)

    target_dir = Path(out_dir or cfg.sealed_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    csv_path = target_dir / "answer_sheet.csv"
    sha_path = target_dir / "answer_sheet.csv.sha256"

    # Assemble ground truth DataFrame
    df = pd.DataFrame({
        "validator_id": reg.validator_id,
        "behavior_type": reg.behavior_type,
        "stake": reg.stake,
        "bias_target": reg.bias_target,
        "bias_direction": reg.bias_direction,
        "bias_strength": reg.bias_strength,
        "turn_fraction": reg.turn_fraction,
        "error_rate": reg.error_rate,
        "is_bad_200": reg.is_bad_200,
        "is_bad_240": reg.is_bad_240,
    })

    # Write CSV with consistent line endings
    df.to_csv(csv_path, index=False, lineterminator="\n")

    # Compute SHA-256
    with open(csv_path, "rb") as f:
        file_bytes = f.read()
        sha256_hash = hashlib.sha256(file_bytes).hexdigest()

    # Write SHA-256 file
    with open(sha_path, "w", encoding="utf-8") as f:
        f.write(f"{sha256_hash}  answer_sheet.csv\n")

    return str(csv_path), sha256_hash


def create_public_validators(
    registry: Optional[ValidatorRegistry] = None,
    out_path: Optional[str] = None,
    config: Optional[Config] = None,
) -> str:
    """Generate the public validator file (validator_id, stake, join_window, region)."""
    cfg = config or (registry.config if registry else Config())
    reg = registry or load_registry(config=cfg)

    dest_path = Path(out_path or "validators_public.csv")
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    df_public = get_public_validators(reg)
    df_public.to_csv(dest_path, index=False, lineterminator="\n")

    return str(dest_path)


def verify_sealed_answer_sheet(csv_path: str, sha_path: str) -> bool:
    """Verify that answer_sheet.csv matches its stored SHA-256 hash."""
    with open(csv_path, "rb") as f:
        computed_hash = hashlib.sha256(f.read()).hexdigest()

    with open(sha_path, "r", encoding="utf-8") as f:
        line = f.read().strip()
        expected_hash = line.split()[0]

    return computed_hash.lower() == expected_hash.lower()
