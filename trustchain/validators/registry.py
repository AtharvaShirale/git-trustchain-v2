"""Validator Registry and Public/Private Separation for TrustChain V2.

Strictly separates:
1. PublicValidatorTable (from validators_public.csv): visible to Trust Engine,
   Proposer Selection, and Public APIs.
2. ValidatorWorldRegistry (from validator_properties.xlsx): used ONLY inside
   the private simulation engine, offline training pipeline, and restricted
   post-reveal evaluation.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import base64
import io
import os
from pathlib import Path
from typing import Dict, Optional, Tuple
import numpy as np
import pandas as pd

from trustchain.config import PathConfig, V2Config

REQUIRED_EXCEL_COLUMNS = (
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
)

EXPECTED_TYPE_COUNTS: Dict[str, int] = {
    "honest": 760,
    "honest_unreliable_offline": 20,
    "honest_unreliable_slow": 20,
    "biased": 100,
    "always_yes": 50,
    "always_no": 50,
}


@dataclass(frozen=True)
class PublicValidatorTable:
    """Public-only validator attributes exposed to Trust Engine & UI."""

    n_validators: int
    validator_id: np.ndarray     # int64, 0..999
    stake: np.ndarray            # float64, unscaled stake
    stake_int: np.ndarray        # int64, round(stake * stake_scale)
    join_window: np.ndarray      # int64
    region: np.ndarray           # int64
    total_stake: float
    total_stake_int: int


@dataclass
class ValidatorWorldRegistry:
    """Private simulation population properties (never exposed to runtime ML/UI)."""

    config: V2Config
    n_validators: int
    scenario_name: str

    # Public properties
    validator_id: np.ndarray
    stake: np.ndarray
    stake_int: np.ndarray
    join_window: np.ndarray
    region: np.ndarray

    # Private simulation properties
    behavior_type: np.ndarray
    availability_class: np.ndarray
    base_availability: np.ndarray
    recover_prob: np.ndarray
    down_prob: np.ndarray
    error_rate: np.ndarray
    base_latency_ms: np.ndarray
    latency_multiplier: np.ndarray
    bias_enabled: np.ndarray
    bias_target: np.ndarray
    bias_direction: np.ndarray
    bias_strength: np.ndarray
    turn_tx: np.ndarray
    turn_fraction: np.ndarray

    # Behaviour masks
    is_honest: np.ndarray
    is_honest_unreliable_offline: np.ndarray
    is_honest_unreliable_slow: np.ndarray
    is_biased: np.ndarray
    is_always_yes: np.ndarray
    is_always_no: np.ndarray
    is_bad_200: np.ndarray
    is_bad_240: np.ndarray

    total_stake: float
    total_stake_int: int

    def to_public(self) -> PublicValidatorTable:
        """Return an isolated public-only view with zero private attributes."""
        return PublicValidatorTable(
            n_validators=self.n_validators,
            validator_id=self.validator_id.copy(),
            stake=self.stake.copy(),
            stake_int=self.stake_int.copy(),
            join_window=self.join_window.copy(),
            region=self.region.copy(),
            total_stake=float(self.total_stake),
            total_stake_int=int(self.total_stake_int),
        )


def load_public_validators(
    public_csv: Optional[Path] = None,
    config: Optional[V2Config] = None,
) -> PublicValidatorTable:
    """Load strictly public validator data (safe for runtime Trust/Proposer/UI)."""
    cfg = config or V2Config()
    path = Path(public_csv) if public_csv else PathConfig().public_validators
    if not path.exists():
        raise FileNotFoundError(f"Public validator CSV not found at {path}")

    df = pd.read_csv(path)
    expected_cols = ["validator_id", "stake", "join_window", "region"]
    if list(df.columns) != expected_cols:
        raise ValueError(f"Public validator CSV columns mismatch: {list(df.columns)} != {expected_cols}")
    if len(df) != cfg.n_validators:
        raise ValueError(f"Expected {cfg.n_validators} validators, found {len(df)}")

    vid = df["validator_id"].to_numpy(dtype=np.int64)
    if not np.array_equal(vid, np.arange(cfg.n_validators, dtype=np.int64)):
        raise ValueError("Validator IDs must be contiguous 0..N-1")

    stake = df["stake"].to_numpy(dtype=np.float64)
    stake_int = np.round(stake * cfg.stake_scale).astype(np.int64)
    return PublicValidatorTable(
        n_validators=len(df),
        validator_id=vid,
        stake=stake,
        stake_int=stake_int,
        join_window=df["join_window"].to_numpy(dtype=np.int64),
        region=df["region"].to_numpy(dtype=np.int64),
        total_stake=float(np.sum(stake)),
        total_stake_int=int(np.sum(stake_int)),
    )


def load_world_registry(
    excel_path: Optional[Path] = None,
    config: Optional[V2Config] = None,
    scenario: str = "baseline",
) -> ValidatorWorldRegistry:
    """Load private validator simulation registry without mutating source files."""
    cfg = config or V2Config()
    env_excel_b64 = os.environ.get("TRUSTCHAIN_PRIVATE_EXCEL_B64", "").strip()
    env_excel_path = os.environ.get("TRUSTCHAIN_PRIVATE_EXCEL_PATH", "").strip()
    def _read_excel_auto(file_path: Path) -> pd.DataFrame:
        raw = file_path.read_bytes()
        # Support plaintext Base64 Secret Files (e.g., Render /etc/secrets/validator_properties.b64)
        if file_path.suffix.lower() in {".b64", ".txt"} or not raw.startswith((b"PK\x03\x04", b"\xd0\xcf\x11\xe0")):
            decoded = base64.b64decode(raw.decode("ascii").strip())
            return pd.read_excel(io.BytesIO(decoded))
        return pd.read_excel(io.BytesIO(raw))

    if excel_path is not None:
        path = Path(excel_path)
        if not path.exists():
            raise FileNotFoundError(f"Private validator properties Excel not found at {path}")
        df = _read_excel_auto(path)
    elif env_excel_path:
        path = Path(env_excel_path)
        if not path.exists():
            raise FileNotFoundError(f"Private validator properties Excel not found at {path}")
        df = _read_excel_auto(path)
    elif env_excel_b64:
        raw_bytes = base64.b64decode(env_excel_b64)
        df = pd.read_excel(io.BytesIO(raw_bytes))
    else:
        path = PathConfig().private_excel
        if not path.exists():
            raise FileNotFoundError(f"Private validator properties Excel not found at {path}")
        df = _read_excel_auto(path)
    missing = [c for c in REQUIRED_EXCEL_COLUMNS if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required columns in validator spreadsheet: {missing}")
    if len(df) != cfg.n_validators:
        raise ValueError(f"Expected {cfg.n_validators} validators, found {len(df)}")

    vid = df["validator_id"].to_numpy(dtype=np.int64)
    if not np.array_equal(vid, np.arange(cfg.n_validators, dtype=np.int64)):
        raise ValueError("Validator IDs must be contiguous 0..N-1")

    counts = df["behavior_type"].value_counts().to_dict()
    for b_type, exp in EXPECTED_TYPE_COUNTS.items():
        if counts.get(b_type, 0) != exp:
            raise ValueError(f"Behavior type '{b_type}' mismatch: expected {exp}, got {counts.get(b_type, 0)}")

    late_mask = (df["behavior_type"] == "biased") & (df["turn_tx"] > 0)
    if int(late_mask.sum()) != 20:
        raise ValueError(f"Expected 20 late turners, found {int(late_mask.sum())}")

    stake = df["stake"].to_numpy(dtype=np.float64)
    stake_int = np.round(stake * cfg.stake_scale).astype(np.int64)
    total_stake = float(np.sum(stake))
    total_stake_int = int(np.sum(stake_int))

    bad_200_mask = df["behavior_type"].isin(["biased", "always_yes", "always_no"]).to_numpy()
    bad_200_share = float(np.sum(stake[bad_200_mask]) / total_stake)
    if scenario == "baseline" and not (0.15 <= bad_200_share <= 0.30):
        raise ValueError(f"Baseline Bad-200 stake share out of [0.15, 0.30]: {bad_200_share:.4f}")

    dir_map = {"positive": 1, "negative": -1, "none": 0}
    bias_direction = np.array([dir_map.get(str(d).lower(), 0) for d in df["bias_direction"]], dtype=np.int64)
    behavior_type = df["behavior_type"].to_numpy()
    turn_tx = df["turn_tx"].to_numpy(dtype=np.int64)
    turn_fraction = np.where(turn_tx > 0, cfg.late_turn_fraction, 0.0).astype(np.float64)

    is_honest = behavior_type == "honest"
    is_offline = behavior_type == "honest_unreliable_offline"
    is_slow = behavior_type == "honest_unreliable_slow"
    is_biased = behavior_type == "biased"
    is_always_yes = behavior_type == "always_yes"
    is_always_no = behavior_type == "always_no"
    is_bad_200 = is_biased | is_always_yes | is_always_no
    is_bad_240 = is_bad_200 | is_offline | is_slow

    return ValidatorWorldRegistry(
        config=cfg,
        n_validators=len(df),
        scenario_name=scenario,
        validator_id=vid,
        stake=stake,
        stake_int=stake_int,
        join_window=df["join_window"].to_numpy(dtype=np.int64),
        region=df["region"].to_numpy(dtype=np.int64),
        behavior_type=behavior_type,
        availability_class=df["availability_class"].to_numpy(),
        base_availability=df["base_availability"].to_numpy(dtype=np.float64),
        recover_prob=df["recover_prob"].to_numpy(dtype=np.float64),
        down_prob=df["down_prob"].to_numpy(dtype=np.float64),
        error_rate=df["error_rate"].to_numpy(dtype=np.float64),
        base_latency_ms=df["base_latency_ms"].to_numpy(dtype=np.float64),
        latency_multiplier=df["latency_multiplier"].to_numpy(dtype=np.float64),
        bias_enabled=df["bias_enabled"].to_numpy(dtype=bool),
        bias_target=df["bias_target"].to_numpy(dtype=np.int64),
        bias_direction=bias_direction,
        bias_strength=df["bias_strength"].to_numpy(dtype=np.float64),
        turn_tx=turn_tx,
        turn_fraction=turn_fraction,
        is_honest=is_honest,
        is_honest_unreliable_offline=is_offline,
        is_honest_unreliable_slow=is_slow,
        is_biased=is_biased,
        is_always_yes=is_always_yes,
        is_always_no=is_always_no,
        is_bad_200=is_bad_200,
        is_bad_240=is_bad_240,
        total_stake=total_stake,
        total_stake_int=total_stake_int,
    )


def apply_scenario_overrides(
    base: ValidatorWorldRegistry,
    scenario: str,
    target_bad_200_share: Optional[float] = None,
) -> ValidatorWorldRegistry:
    """Create an in-memory scenario-configured copy of the validator registry.

    Never mutates the original registry or baseline spreadsheet. Scenario-specific
    stake distributions bypass baseline bounds intentionally while preserving
    validator identities and exact integer stake totals.
    """
    stake = base.stake.copy()
    join_window = base.join_window.copy()
    bias_target = base.bias_target.copy()
    bias_direction = base.bias_direction.copy()
    turn_fraction = base.turn_fraction.copy()

    if scenario == "bad_rich":
        share = target_bad_200_share if target_bad_200_share is not None else 0.42
        stake = _rebalance_bad200_stake(base, share)
    elif scenario == "bad_poor":
        share = target_bad_200_share if target_bad_200_share is not None else 0.08
        stake = _rebalance_bad200_stake(base, share)
    elif scenario == "multi_company_bias":
        # Distribute biased validators deterministically across 4 popular target companies (7, 1, 2, 3)
        targets = [7, 1, 2, 3]
        biased_idx = np.where(base.is_biased)[0]
        for k, idx in enumerate(biased_idx):
            bias_target[idx] = targets[k % len(targets)]
    elif scenario == "late_turners":
        # Double late-turner cohort: 40 of 100 biased validators activate at 30% progress
        biased_idx = np.where(base.is_biased)[0]
        turn_fraction[biased_idx[:40]] = base.config.late_turn_fraction
    elif scenario == "mid_run_joiners":
        # Exogenous deterministic joining schedule: 40 honest + 10 biased join at windows 15 and 22
        honest_idx = np.where(base.is_honest)[0]
        biased_idx = np.where(base.is_biased & (base.turn_fraction == 0.0))[0]
        join_window[honest_idx[-40:-20]] = 15
        join_window[honest_idx[-20:]] = 22
        join_window[biased_idx[-10:-5]] = 15
        join_window[biased_idx[-5:]] = 22
    elif scenario == "alternative_bias":
        # Different bias form: negative rejection bias + rival-account skipping
        # (not tailored solely around positive approval on account 7).
        biased_idx = np.where(base.is_biased)[0]
        bias_direction[biased_idx] = -1
    elif scenario in ("baseline", "argmax_vs_draw", "overload_8rps"):
        pass
    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    stake_int = np.round(stake * base.config.stake_scale).astype(np.int64)
    return replace(
        base,
        scenario_name=scenario,
        stake=stake,
        stake_int=stake_int,
        join_window=join_window,
        bias_target=bias_target,
        bias_direction=bias_direction,
        turn_fraction=turn_fraction,
        total_stake=float(np.sum(stake)),
        total_stake_int=int(np.sum(stake_int)),
    )


def _rebalance_bad200_stake(base: ValidatorWorldRegistry, target_share: float) -> np.ndarray:
    if not (0.01 <= target_share <= 0.90):
        raise ValueError(f"target_bad_200_share out of safe range [0.01, 0.90]: {target_share}")
    total = float(np.sum(base.stake))
    bad_stake = float(np.sum(base.stake[base.is_bad_200]))
    good_stake = float(np.sum(base.stake[~base.is_bad_200]))
    stake = base.stake.copy()
    stake[base.is_bad_200] *= (target_share * total) / bad_stake
    stake[~base.is_bad_200] *= ((1.0 - target_share) * total) / good_stake
    return stake
