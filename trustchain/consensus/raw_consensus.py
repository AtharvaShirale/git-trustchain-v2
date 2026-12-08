"""Exact Raw-Stake Consensus Engine for TrustChain V2.

Consensus Rules (immutable, never weighted by trust):
  S = sum(raw active integer stake)
  Accept:    3 * cum_yes >= 2 * S   (earliest crossing moment)
  Reject:    3 * cum_no  >  S       (earliest crossing where YES cannot reach 2/3)
  Undecided: neither condition reached by voting deadline D (stays in mempool)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional
import numpy as np

from trustchain.config import V2Config
from trustchain.validators.registry import ValidatorWorldRegistry


@dataclass
class TxConsensusResult:
    tx_index: int
    outcome: int                # 1 = ACCEPT, 0 = REJECT, -1 = UNDECIDED
    decision_ms: float          # slot-relative decision timestamp (deadline_ms if undecided)
    yes_stake_int: int
    no_stake_int: int
    seen_stake_int: int
    total_active_stake_int: int
    yes_share: float
    no_share: float
    seen_share: float
    timeline: Optional[Dict[str, Any]] = None
    deciding_validator_id: Optional[int] = None


@dataclass
class BlockConsensusResult:
    tx_results: List[TxConsensusResult]
    on_time_mask: np.ndarray        # shape (N,), bool
    on_time_count: int
    online_active_count: int
    on_time_stake_int: int
    online_active_stake_int: int
    total_active_stake_int: int


def evaluate_block_consensus(
    registry: ValidatorWorldRegistry,
    votes_matrix: np.ndarray,
    bundle_reply_ms: np.ndarray,
    online: np.ndarray,
    active: np.ndarray,
    deadline_ms: float,
    config: Optional[V2Config] = None,
    include_timelines: bool = False,
    expected_raw_stake_int: Optional[np.ndarray] = None,
    timeline_indices: Optional[tuple[int, ...]] = None,
) -> BlockConsensusResult:
    """Evaluate exact integer 2/3 raw-stake consensus across all transactions in a block."""
    cfg = config or registry.config
    if expected_raw_stake_int is not None:
        if not np.array_equal(registry.stake_int, expected_raw_stake_int):
            raise RuntimeError("Rule #1 violation: raw consensus stake_int mutated during simulation")

    active_mask = active.astype(bool)
    total_active_stake_int = int(np.sum(registry.stake_int[active_mask]))
    online_active_mask = online.astype(bool) & active_mask
    online_active_count = int(np.sum(online_active_mask))
    online_active_stake_int = int(np.sum(registry.stake_int[online_active_mask]))

    on_time_mask = online_active_mask & (bundle_reply_ms <= deadline_ms)
    on_time_indices = np.where(on_time_mask)[0]
    on_time_count = len(on_time_indices)
    on_time_stake_int = int(np.sum(registry.stake_int[on_time_indices])) if on_time_count > 0 else 0

    n_txs = votes_matrix.shape[1]
    if n_txs == 0:
        return BlockConsensusResult(
            tx_results=[],
            on_time_mask=on_time_mask,
            on_time_count=on_time_count,
            online_active_count=online_active_count,
            on_time_stake_int=on_time_stake_int,
            online_active_stake_int=online_active_stake_int,
            total_active_stake_int=total_active_stake_int,
        )

    q_num = cfg.quorum_numerator
    q_den = cfg.quorum_denominator

    accept_threshold = q_num * total_active_stake_int
    reject_threshold = (q_den - q_num) * total_active_stake_int
    available = q_den * on_time_stake_int
    if total_active_stake_int <= 0 or not on_time_count:
        seen_share = (on_time_stake_int / total_active_stake_int) if total_active_stake_int > 0 else 0.0
        undecided_list = [
            TxConsensusResult(
                tx_index=j,
                outcome=-1,
                decision_ms=float(deadline_ms),
                yes_stake_int=0,
                no_stake_int=0,
                seen_stake_int=on_time_stake_int,
                total_active_stake_int=total_active_stake_int,
                yes_share=0.0,
                no_share=0.0,
                seen_share=seen_share,
                timeline=None,
            )
            for j in range(n_txs)
        ]
        return BlockConsensusResult(
            tx_results=undecided_list,
            on_time_mask=on_time_mask,
            on_time_count=on_time_count,
            online_active_count=online_active_count,
            on_time_stake_int=on_time_stake_int,
            online_active_stake_int=online_active_stake_int,
            total_active_stake_int=total_active_stake_int,
        )

    # Deterministic sort by (reply_ms, validator_id) so ties are handled identically across runs
    ot_reply = bundle_reply_ms[on_time_indices]
    ot_ids = registry.validator_id[on_time_indices]
    order = np.lexsort((ot_ids, ot_reply))
    sorted_idx = on_time_indices[order]
    sorted_reply = ot_reply[order]
    sorted_ids = ot_ids[order]
    sorted_stakes = registry.stake_int[sorted_idx]

    sorted_votes = votes_matrix[sorted_idx, :]  # shape (K, B)
    tx_results: List[TxConsensusResult] = []

    stakes_col = sorted_stakes[:, None]
    cum_yes_all = np.cumsum(np.where(sorted_votes, stakes_col, 0), axis=0, dtype=np.int64)
    cum_no_all = np.cumsum(np.where(~sorted_votes, stakes_col, 0), axis=0, dtype=np.int64)
    seen_share = on_time_stake_int / total_active_stake_int

    for j in range(n_txs):
        cum_yes = cum_yes_all[:, j]
        cum_no = cum_no_all[:, j]
        yes_total = int(cum_yes[-1])
        no_total = int(cum_no[-1])

        acc_hits = np.where(q_den * cum_yes >= accept_threshold)[0]
        rej_hits = np.where(q_den * cum_no > reject_threshold)[0]

        deciding_index = None
        if available >= accept_threshold and len(acc_hits) > 0:
            outcome = 1
            deciding_index = acc_hits[0]
        elif available > reject_threshold and len(rej_hits) > 0:
            outcome = 0
            deciding_index = rej_hits[0]
        else:
            outcome = -1
        decision_ms = float(deadline_ms if deciding_index is None else sorted_reply[deciding_index])

        timeline = None
        if include_timelines and (timeline_indices is None or j in timeline_indices):
            timeline = {
                "validator_id": sorted_ids.tolist(),
                "reply_ms": np.round(sorted_reply, 3).tolist(),
                "vote": sorted_votes[:, j].astype(bool).tolist(),
                "cum_yes_share": np.round(cum_yes / total_active_stake_int, 6).tolist(),
                "cum_no_share": np.round(cum_no / total_active_stake_int, 6).tolist(),
            }

        tx_results.append(
            TxConsensusResult(
                tx_index=j,
                outcome=outcome,
                decision_ms=decision_ms,
                yes_stake_int=yes_total,
                no_stake_int=no_total,
                seen_stake_int=on_time_stake_int,
                total_active_stake_int=total_active_stake_int,
                yes_share=yes_total / total_active_stake_int,
                no_share=no_total / total_active_stake_int,
                seen_share=seen_share,
                timeline=timeline,
                deciding_validator_id=None if deciding_index is None else int(sorted_ids[deciding_index]),
            )
        )

    return BlockConsensusResult(
        tx_results=tx_results,
        on_time_mask=on_time_mask,
        on_time_count=on_time_count,
        online_active_count=online_active_count,
        on_time_stake_int=on_time_stake_int,
        online_active_stake_int=online_active_stake_int,
        total_active_stake_int=total_active_stake_int,
    )
