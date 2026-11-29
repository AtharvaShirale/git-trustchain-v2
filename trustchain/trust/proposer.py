"""Weighted Random and Argmax Proposer Selection with Rule #1 Raw-Stake Guard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Optional
import numpy as np

from trustchain.validators.registry import PublicValidatorTable

PolicyName = Literal["traditional", "trustchain"]
SelectionMode = Literal["weighted_draw", "argmax"]


@dataclass(frozen=True)
class ProposerSelectionRecord:
    slot_idx: int
    policy: PolicyName
    mode: SelectionMode
    proposer_id: int
    raw_stake: float
    raw_stake_int: int
    effective_trust: float
    proposer_weight: float
    selection_probability: float
    u_draw: float
    trust_version: int
    all_weights: np.ndarray
    all_probabilities: np.ndarray


def compute_proposer_weights(
    public_table: PublicValidatorTable,
    effective_trust: np.ndarray,
    active_mask: np.ndarray,
    policy: PolicyName,
    expected_raw_stake_int: Optional[np.ndarray] = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute exact non-compounding proposer weights and normalized probabilities.

    Rule #1: raw_stake is read-only and never modified.
    Traditional PoS: weight_i = raw_stake_i
    TrustChain:      weight_i = raw_stake_i * effective_trust_i
    """
    if expected_raw_stake_int is not None and not np.array_equal(public_table.stake_int, expected_raw_stake_int):
        raise RuntimeError("Rule #1 violation: public stake_int modified")

    active = active_mask.astype(bool)
    raw = public_table.stake
    if np.any(raw[active] < 0):
        raise ValueError("Negative stake encountered")

    if policy == "traditional":
        weights = np.where(active, raw, 0.0)
    elif policy == "trustchain":
        eff = np.asarray(effective_trust, dtype=np.float64)
        if np.any(np.isnan(eff[active])) or np.any(eff[active] < 0.0):
            raise ValueError("Invalid negative or NaN effective_trust")
        weights = np.where(active, raw * eff, 0.0)
    else:
        raise ValueError(f"Unknown policy: {policy}")

    total_w = float(np.sum(weights))
    if total_w <= 0.0:
        raise RuntimeError("Zero total eligible proposer weight; cannot select proposer")

    probs = weights / total_w
    return weights, probs


def select_proposer(
    slot_idx: int,
    public_table: PublicValidatorTable,
    effective_trust: np.ndarray,
    active_mask: np.ndarray,
    policy: PolicyName,
    u_draw: float,
    trust_version: int,
    mode: SelectionMode = "weighted_draw",
    expected_raw_stake_int: Optional[np.ndarray] = None,
) -> ProposerSelectionRecord:
    """Select one proposer deterministically using shared u_draw in [0, 1)."""
    weights, probs = compute_proposer_weights(
        public_table=public_table,
        effective_trust=effective_trust,
        active_mask=active_mask,
        policy=policy,
        expected_raw_stake_int=expected_raw_stake_int,
    )

    if mode == "weighted_draw":
        u_clamped = float(np.clip(u_draw, 0.0, np.nextafter(1.0, 0.0)))
        cdf = np.cumsum(probs, dtype=np.float64)
        cdf[-1] = 1.0  # guard float rounding at right boundary
        idx = int(np.searchsorted(cdf, u_clamped, side="right"))
        idx = min(idx, len(probs) - 1)
    elif mode == "argmax":
        # Stable tie-breaking to smallest validator_id
        idx = int(np.argmax(weights))
    else:
        raise ValueError(f"Unknown selection mode: {mode}")

    vid = int(public_table.validator_id[idx])
    eff_val = 1.0 if policy == "traditional" else float(effective_trust[idx])

    return ProposerSelectionRecord(
        slot_idx=slot_idx,
        policy=policy,
        mode=mode,
        proposer_id=vid,
        raw_stake=float(public_table.stake[idx]),
        raw_stake_int=int(public_table.stake_int[idx]),
        effective_trust=eff_val,
        proposer_weight=float(weights[idx]),
        selection_probability=float(probs[idx]),
        u_draw=float(u_draw),
        trust_version=trust_version,
        all_weights=weights,
        all_probabilities=probs,
    )
