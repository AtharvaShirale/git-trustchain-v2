"""Validator Registry for TrustChain.
Loads the 1000 validators from Excel, validates population rules,
pre-computes vectorized arrays, and manages public vs secret data.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional
import numpy as np
import pandas as pd

from .config import Config


REQUIRED_COLUMNS = [
    "validator_id",
    "join_window",
    "stake",
    "region",
    "behavior_type",
    "availability_class",
    "base_availability",
    "recover_prob",
    "down_prob",
    "error_rate",
    "base_latency_ms",
    "latency_multiplier",
    "bias_enabled",
    "bias_target",
    "bias_direction",
    "bias_strength",
    "turn_tx",
]

EXPECTED_TYPE_COUNTS = {
    "honest": 760,
    "honest_unreliable_offline": 20,
    "honest_unreliable_slow": 20,
    "biased": 100,
    "always_yes": 50,
    "always_no": 50,
}


@dataclass
class ValidatorRegistry:
    """Holds all validator properties in vectorized numpy arrays for fast execution."""
    config: Config
    n_validators: int

    # Public properties
    validator_id: np.ndarray        # shape (N,), int64
    stake: np.ndarray               # shape (N,), float64
    stake_int: np.ndarray           # shape (N,), int64 (scaled by stake_scale)
    join_window: np.ndarray         # shape (N,), int64
    region: np.ndarray              # shape (N,), int64

    # Secret behaviour properties
    behavior_type: np.ndarray       # shape (N,), object / str
    availability_class: np.ndarray  # shape (N,), object / str
    base_availability: np.ndarray   # shape (N,), float64
    recover_prob: np.ndarray        # shape (N,), float64
    down_prob: np.ndarray           # shape (N,), float64
    error_rate: np.ndarray          # shape (N,), float64
    base_latency_ms: np.ndarray     # shape (N,), float64
    latency_multiplier: np.ndarray  # shape (N,), float64
    bias_enabled: np.ndarray        # shape (N,), bool
    bias_target: np.ndarray         # shape (N,), int64
    bias_direction: np.ndarray      # shape (N,), int64: +1 (positive), -1 (negative), 0 (none)
    bias_strength: np.ndarray       # shape (N,), float64
    turn_tx: np.ndarray             # shape (N,), int64
    turn_fraction: np.ndarray       # shape (N,), float64: e.g. 0.30 for late turners

    # Type masks
    is_honest: np.ndarray
    is_honest_unreliable_offline: np.ndarray
    is_honest_unreliable_slow: np.ndarray
    is_biased: np.ndarray
    is_always_yes: np.ndarray
    is_always_no: np.ndarray
    is_bad_200: np.ndarray
    is_bad_240: np.ndarray

    # Group stakes (cached)
    total_stake: float
    total_stake_int: int


def load_registry(excel_path: Optional[str] = None, config: Optional[Config] = None) -> ValidatorRegistry:
    """Load validators from Excel and validate all population constraints."""
    if config is None:
        config = Config()

    target_path = Path(excel_path or config.excel_path)
    if not target_path.exists():
        # Fallback to secondary search location
        alt_path = Path("TrustChain_Project_Pack/01_project_details/validator_properties.xlsx")
        if alt_path.exists():
            target_path = alt_path
        else:
            raise FileNotFoundError(f"Validator properties Excel not found at {target_path} or {alt_path}")

    df = pd.read_excel(target_path)

    # 1. Check all required columns exist
    missing_cols = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing_cols:
        raise ValueError(f"Missing required columns in validator properties sheet: {missing_cols}")

    # 2. Check total validator count and IDs
    n = len(df)
    if n != config.n_validators:
        raise ValueError(f"Expected {config.n_validators} validators, found {n}")

    expected_ids = np.arange(config.n_validators, dtype=np.int64)
    if not np.array_equal(df["validator_id"].values, expected_ids):
        raise ValueError("Validator IDs must be contiguous integers from 0 to N-1")

    # 3. Check behavior type counts
    actual_counts = df["behavior_type"].value_counts().to_dict()
    for b_type, exp_cnt in EXPECTED_TYPE_COUNTS.items():
        act_cnt = actual_counts.get(b_type, 0)
        if act_cnt != exp_cnt:
            raise ValueError(f"Behavior type '{b_type}' count mismatch: expected {exp_cnt}, got {act_cnt}")

    # 4. Check bad 200 stake share is between 0.15 and 0.30
    bad_200_mask = df["behavior_type"].isin(["biased", "always_yes", "always_no"])
    total_stake = float(df["stake"].sum())
    bad_200_stake = float(df.loc[bad_200_mask, "stake"].sum())
    bad_200_share = bad_200_stake / total_stake
    if not (0.15 <= bad_200_share <= 0.30):
        raise ValueError(f"Bad 200 stake share out of bounds [0.15, 0.30]: got {bad_200_share:.4f}")

    # 5. Check late turners
    late_turners_mask = (df["behavior_type"] == "biased") & (df["turn_tx"] > 0)
    if late_turners_mask.sum() != 20:
        raise ValueError(f"Expected 20 late turners, found {late_turners_mask.sum()}")

    # Extract arrays
    validator_id = df["validator_id"].values.astype(np.int64)
    stake = df["stake"].values.astype(np.float64)
    stake_int = np.round(stake * config.stake_scale).astype(np.int64)
    join_window = df["join_window"].values.astype(np.int64)
    region = df["region"].values.astype(np.int64)

    behavior_type = df["behavior_type"].values
    availability_class = df["availability_class"].values
    base_availability = df["base_availability"].values.astype(np.float64)
    recover_prob = df["recover_prob"].values.astype(np.float64)
    down_prob = df["down_prob"].values.astype(np.float64)
    error_rate = df["error_rate"].values.astype(np.float64)
    base_latency_ms = df["base_latency_ms"].values.astype(np.float64)
    latency_multiplier = df["latency_multiplier"].values.astype(np.float64)
    bias_enabled = df["bias_enabled"].values.astype(bool)
    bias_target = df["bias_target"].values.astype(np.int64)

    # Convert direction string to integer: 'positive' -> 1, 'negative' -> -1, others -> 0
    dir_map = {"positive": 1, "negative": -1, "none": 0}
    bias_direction = np.array([dir_map.get(str(d).lower(), 0) for d in df["bias_direction"]], dtype=np.int64)

    bias_strength = df["bias_strength"].values.astype(np.float64)
    turn_tx = df["turn_tx"].values.astype(np.int64)
    turn_fraction = np.where(turn_tx > 0, turn_tx / 1_000_000.0, 0.0).astype(np.float64)

    # Masks
    is_honest = (behavior_type == "honest")
    is_honest_unreliable_offline = (behavior_type == "honest_unreliable_offline")
    is_honest_unreliable_slow = (behavior_type == "honest_unreliable_slow")
    is_biased = (behavior_type == "biased")
    is_always_yes = (behavior_type == "always_yes")
    is_always_no = (behavior_type == "always_no")

    is_bad_200 = is_biased | is_always_yes | is_always_no
    is_bad_240 = is_bad_200 | is_honest_unreliable_offline | is_honest_unreliable_slow

    total_stake_int = int(np.sum(stake_int))

    return ValidatorRegistry(
        config=config,
        n_validators=n,
        validator_id=validator_id,
        stake=stake,
        stake_int=stake_int,
        join_window=join_window,
        region=region,
        behavior_type=behavior_type,
        availability_class=availability_class,
        base_availability=base_availability,
        recover_prob=recover_prob,
        down_prob=down_prob,
        error_rate=error_rate,
        base_latency_ms=base_latency_ms,
        latency_multiplier=latency_multiplier,
        bias_enabled=bias_enabled,
        bias_target=bias_target,
        bias_direction=bias_direction,
        bias_strength=bias_strength,
        turn_tx=turn_tx,
        turn_fraction=turn_fraction,
        is_honest=is_honest,
        is_honest_unreliable_offline=is_honest_unreliable_offline,
        is_honest_unreliable_slow=is_honest_unreliable_slow,
        is_biased=is_biased,
        is_always_yes=is_always_yes,
        is_always_no=is_always_no,
        is_bad_200=is_bad_200,
        is_bad_240=is_bad_240,
        total_stake=total_stake,
        total_stake_int=total_stake_int,
    )


def get_public_validators(registry: ValidatorRegistry) -> pd.DataFrame:
    """Return only the public columns (validator_id, stake, join_window, region)."""
    return pd.DataFrame({
        "validator_id": registry.validator_id,
        "stake": registry.stake,
        "join_window": registry.join_window,
        "region": registry.region,
    })
