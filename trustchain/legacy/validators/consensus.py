"""Consensus and Decision Time module for TrustChain.
Evaluates the 2/3 stake consensus rule and computes the exact simulation timestamp
(decision_ms) when the transaction outcome became mathematically certain.
"""

from dataclasses import dataclass
from typing import Optional, Dict, Any
import numpy as np

from .config import Config
from .registry import ValidatorRegistry


@dataclass
class ConsensusResult:
    outcome: int               # 1 = accepted, 0 = rejected, -1 = skipped
    skipped: bool              # True if online stake < 2/3 of total active stake
    decision_ms: float         # Timestamp (ms) when outcome became certain; NaN if skipped
    yes_stake_share: float     # YES stake / total active stake
    no_stake_share: float      # NO stake / total active stake
    online_stake_share: float  # Online stake / total active stake
    yes_stake_int: int         # Total YES stake (scaled int)
    no_stake_int: int          # Total NO stake (scaled int)
    online_stake_int: int      # Total online stake (scaled int)
    total_stake_int: int       # Total active stake (scaled int)
    timeline: Optional[Dict[str, Any]] = None  # Detailed arrival timeline for demo


def evaluate_consensus(
    registry: ValidatorRegistry,
    votes: np.ndarray,
    latencies: np.ndarray,
    online: np.ndarray,
    active: np.ndarray,
    config: Optional[Config] = None,
    include_timeline: bool = False,
) -> ConsensusResult:
    """Evaluate consensus and calculate decision_ms.
    
    Quorum & Decision Rules:
      1. Skipped: if 3 * online_stake < 2 * total_stake
      2. Accepted: if 3 * yes_stake >= 2 * total_stake, else Rejected
      3. Decision time:
         Online votes sorted by arrival time:
         - Accepted: first moment 3 * cum_yes >= 2 * total_stake
         - Rejected: first moment 3 * cum_no > total_stake (YES can no longer reach 2/3);
           or if that never triggers, the moment the last online vote arrives.
    """
    cfg = config or registry.config

    # Active validators only
    active_mask = active
    total_stake_int = int(np.sum(registry.stake_int[active_mask]))
    if total_stake_int == 0:
        return ConsensusResult(
            outcome=-1,
            skipped=True,
            decision_ms=float("nan"),
            yes_stake_share=0.0,
            no_stake_share=0.0,
            online_stake_share=0.0,
            yes_stake_int=0,
            no_stake_int=0,
            online_stake_int=0,
            total_stake_int=0,
        )

    # Online active voters
    voter_mask = online & active_mask
    online_stake_int = int(np.sum(registry.stake_int[voter_mask]))
    online_stake_share = online_stake_int / total_stake_int

    # 1. Skipped check: 3 * online_stake < 2 * total_stake
    if cfg.quorum_denominator * online_stake_int < cfg.quorum_numerator * total_stake_int:
        return ConsensusResult(
            outcome=-1,
            skipped=True,
            decision_ms=float("nan"),
            yes_stake_share=0.0,
            no_stake_share=0.0,
            online_stake_share=online_stake_share,
            yes_stake_int=0,
            no_stake_int=0,
            online_stake_int=online_stake_int,
            total_stake_int=total_stake_int,
        )

    # Tally votes
    yes_voters = voter_mask & votes
    no_voters = voter_mask & (~votes)
    yes_stake_int = int(np.sum(registry.stake_int[yes_voters]))
    no_stake_int = int(np.sum(registry.stake_int[no_voters]))

    yes_stake_share = yes_stake_int / total_stake_int
    no_stake_share = no_stake_int / total_stake_int

    # 2. Outcome determination
    is_accepted = (cfg.quorum_denominator * yes_stake_int >= cfg.quorum_numerator * total_stake_int)
    outcome = 1 if is_accepted else 0

    # 3. Decision time calculation
    online_indices = np.where(voter_mask)[0]
    online_lats = latencies[online_indices]
    online_votes = votes[online_indices]
    online_stakes = registry.stake_int[online_indices]

    # Sort voters by arrival time
    sort_order = np.argsort(online_lats)
    sorted_lats = online_lats[sort_order]
    sorted_votes = online_votes[sort_order]
    sorted_stakes = online_stakes[sort_order]

    # Cumulative stakes
    cum_yes = np.cumsum(np.where(sorted_votes, sorted_stakes, 0))
    cum_no = np.cumsum(np.where(~sorted_votes, sorted_stakes, 0))

    timeline = None
    if include_timeline:
        timeline = {
            "validator_id": registry.validator_id[online_indices][sort_order],
            "latency_ms": sorted_lats,
            "vote": sorted_votes,
            "cum_yes_share": cum_yes / total_stake_int,
            "cum_no_share": cum_no / total_stake_int,
        }

    # Threshold checks
    if outcome == 1:
        # First index where 3 * cum_yes >= 2 * total_stake
        idx_accepted = np.where(cfg.quorum_denominator * cum_yes >= cfg.quorum_numerator * total_stake_int)[0]
        decision_ms = float(sorted_lats[idx_accepted[0]])
    else:
        # First index where 3 * cum_no > total_stake
        # Note: 3 * cum_no > total_stake means remaining stake < 2/3 total, so YES can never reach 2/3
        idx_rejected = np.where(cfg.quorum_denominator * cum_no > total_stake_int)[0]
        if len(idx_rejected) > 0:
            decision_ms = float(sorted_lats[idx_rejected[0]])
        else:
            # If threshold was never crossed, outcome became certain at last online vote
            decision_ms = float(sorted_lats[-1])

    return ConsensusResult(
        outcome=outcome,
        skipped=False,
        decision_ms=decision_ms,
        yes_stake_share=yes_stake_share,
        no_stake_share=no_stake_share,
        online_stake_share=online_stake_share,
        yes_stake_int=yes_stake_int,
        no_stake_int=no_stake_int,
        online_stake_int=online_stake_int,
        total_stake_int=total_stake_int,
        timeline=timeline,
    )
