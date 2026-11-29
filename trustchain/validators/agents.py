"""Validator voting and proposer block-construction agents for TrustChain V2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Set, Tuple
import numpy as np

from trustchain.config import V2Config
from trustchain.bank import CheckFailureReason, ExogenousRequest, Ledger, LedgerOverlay, Mempool, V2Transaction
from trustchain.validators.registry import ValidatorWorldRegistry


@dataclass
class BlockBuildResult:
    txs: List[V2Transaction]
    broadcast_offset_ms: float
    proposer_status: str  # "built" | "missed_offline" | "empty_always_no" | "empty_mempool"


def _iter_candidates(
    mempool: Mempool,
    ledger: Ledger,
    overlay: LedgerOverlay,
) -> Tuple[List[V2Transaction], Set[int]]:
    """Collect frozen unsettled retries plus available waiting requests."""
    unsettled = mempool.unsettled_transactions()
    blocked_senders: Set[int] = {t.sender for t in unsettled}
    return unsettled, blocked_senders


def build_proposed_block(
    proposer_id: int,
    proposer_online: bool,
    registry: ValidatorWorldRegistry,
    mempool: Mempool,
    ledger: Ledger,
    rng: np.random.Generator,
    exogenous_progress: float,
    config: Optional[V2Config] = None,
) -> BlockBuildResult:
    """Construct a proposed block according to the selected proposer's behaviour."""
    cfg = config or registry.config
    if not proposer_online:
        return BlockBuildResult(txs=[], broadcast_offset_ms=0.0, proposer_status="missed_offline")

    if mempool.size() == 0:
        return BlockBuildResult(
            txs=[],
            broadcast_offset_ms=cfg.normal_proposer_build_ms,
            proposer_status="empty_mempool",
        )

    b_type = str(registry.behavior_type[proposer_id])
    max_b = cfg.max_block_size

    if b_type == "always_no":
        return BlockBuildResult(
            txs=[],
            broadcast_offset_ms=cfg.normal_proposer_build_ms,
            proposer_status="empty_always_no",
        )

    overlay = ledger.create_overlay()
    unsettled, blocked_senders = _iter_candidates(mempool, ledger, overlay)
    waiting_reqs = mempool.waiting_requests()
    chosen: List[V2Transaction] = []

    def _try_materialize_unvalidated(req: ExogenousRequest) -> Optional[V2Transaction]:
        if req.sender in blocked_senders:
            return None
        cand = mempool.preview_candidate(req, overlay, ledger)
        # Advance overlay sequentially if valid so subsequent same-sender requests get consistent nonces
        ledger.apply_to_overlay(cand, overlay)
        return cand

    if b_type == "always_yes":
        # Packs up to B transactions in arrival order WITHOUT filtering invalid ones (wastes block space)
        for t in unsettled:
            if len(chosen) >= max_b:
                break
            chosen.append(t)
            ledger.apply_to_overlay(t, overlay)
        for req in waiting_reqs:
            if len(chosen) >= max_b:
                break
            cand = _try_materialize_unvalidated(req)
            if cand is not None:
                chosen.append(cand)
        for t in chosen:
            mempool.commit_selection_from_queue(t)
        return BlockBuildResult(
            txs=chosen,
            broadcast_offset_ms=cfg.normal_proposer_build_ms,
            proposer_status="built" if chosen else "empty_mempool",
        )

    bias_active = (
        bool(registry.bias_enabled[proposer_id])
        and (registry.turn_fraction[proposer_id] == 0.0 or exogenous_progress >= registry.turn_fraction[proposer_id])
    )

    if b_type == "biased" and bias_active:
        target = int(registry.bias_target[proposer_id])
        strength = float(registry.bias_strength[proposer_id])
        direction = int(registry.bias_direction[proposer_id])

        if direction >= 0:
            # Positive bias: prioritize target-company requests FIRST without ledger filtering
            for t in unsettled:
                if len(chosen) >= max_b:
                    break
                if t.sender == target or t.receiver == target:
                    chosen.append(t)
                    ledger.apply_to_overlay(t, overlay)
            for req in waiting_reqs:
                if len(chosen) >= max_b:
                    break
                if req.sender == target or req.receiver == target:
                    cand = _try_materialize_unvalidated(req)
                    if cand is not None:
                        chosen.append(cand)
            chosen_ids = {t.tx_id for t in chosen}

            # Remaining non-target requests: skip rivals with probability strength, check others honestly
            for t in unsettled:
                if len(chosen) >= max_b:
                    break
                if t.tx_id in chosen_ids or rng.random() < strength:
                    continue
                ok, _ = ledger.apply_to_overlay(t, overlay)
                if ok:
                    chosen.append(t)
            for req in waiting_reqs:
                if len(chosen) >= max_b:
                    break
                if req.req_id in chosen_ids or req.sender in blocked_senders:
                    continue
                if rng.random() < strength:
                    continue
                cand = mempool.preview_candidate(req, overlay, ledger)
                ok, _ = ledger.apply_to_overlay(cand, overlay)
                if ok:
                    chosen.append(cand)
        else:
            # Alternative / negative bias: skip target and rival requests with probability strength
            for t in unsettled:
                if len(chosen) >= max_b:
                    break
                touches_target = t.sender == target or t.receiver == target
                skip_p = strength if touches_target else (0.25 * strength)
                if rng.random() < skip_p:
                    continue
                ok, _ = ledger.apply_to_overlay(t, overlay)
                if ok:
                    chosen.append(t)
            for req in waiting_reqs:
                if len(chosen) >= max_b:
                    break
                if req.sender in blocked_senders:
                    continue
                touches_target = req.sender == target or req.receiver == target
                skip_p = strength if touches_target else (0.25 * strength)
                if rng.random() < skip_p:
                    continue
                cand = mempool.preview_candidate(req, overlay, ledger)
                ok, _ = ledger.apply_to_overlay(cand, overlay)
                if ok:
                    chosen.append(cand)

        for t in chosen:
            mempool.commit_selection_from_queue(t)
        return BlockBuildResult(
            txs=chosen,
            broadcast_offset_ms=cfg.normal_proposer_build_ms,
            proposer_status="built" if chosen else "empty_mempool",
        )

    # Honest, offline-when-online, slow, or pre-turn biased proposer:
    # Legitimately validates transactions against a read-only ledger overlay in arrival order
    err_rate = float(registry.error_rate[proposer_id])
    for t in unsettled:
        if len(chosen) >= max_b:
            break
        ok, _ = ledger.check_tx(t, overlay=overlay)
        include = ok ^ (rng.random() < err_rate)
        if include:
            chosen.append(t)
            if ok:
                ledger.apply_to_overlay(t, overlay)

    for req in waiting_reqs:
        if len(chosen) >= max_b:
            break
        if req.sender in blocked_senders:
            continue
        cand = mempool.preview_candidate(req, overlay, ledger)
        ok, _ = ledger.check_tx(cand, overlay=overlay)
        include = ok ^ (rng.random() < err_rate)
        if include:
            chosen.append(cand)
            if ok:
                ledger.apply_to_overlay(cand, overlay)

    for t in chosen:
        mempool.commit_selection_from_queue(t)

    if b_type == "honest_unreliable_slow":
        broadcast_ms = cfg.normal_proposer_build_ms + cfg.slow_proposer_extra_build_ms * float(
            registry.latency_multiplier[proposer_id]
        )
    else:
        broadcast_ms = cfg.normal_proposer_build_ms

    return BlockBuildResult(
        txs=chosen,
        broadcast_offset_ms=broadcast_ms,
        proposer_status="built" if chosen else "empty_mempool",
    )


def compute_block_votes(
    registry: ValidatorWorldRegistry,
    block_txs: List[V2Transaction],
    ledger: Ledger,
    bad_day: np.ndarray,
    rng: np.random.Generator,
    exogenous_progress: float,
    config: Optional[V2Config] = None,
) -> Tuple[np.ndarray, np.ndarray, List[CheckFailureReason]]:
    """Compute vectorized validator votes (N, B) derived from deterministic ledger validation."""
    cfg = config or registry.config
    n = registry.n_validators
    b = len(block_txs)

    if b == 0:
        return np.empty((n, 0), dtype=bool), np.empty(0, dtype=bool), []

    overlay = ledger.create_overlay()
    ledger_valid = np.zeros(b, dtype=bool)
    ledger_reasons: List[CheckFailureReason] = []
    senders = np.empty(b, dtype=np.int64)
    receivers = np.empty(b, dtype=np.int64)

    for j, tx in enumerate(block_txs):
        ok, reason = ledger.apply_to_overlay(tx, overlay)
        ledger_valid[j] = ok
        ledger_reasons.append(reason)
        senders[j] = tx.sender
        receivers[j] = tx.receiver

    eps = np.where(
        bad_day,
        np.minimum(cfg.bad_day_error_mult * registry.error_rate, cfg.bad_day_error_cap),
        registry.error_rate,
    )
    flip = rng.random((n, b)) < eps[:, None]
    votes = ledger_valid[None, :] ^ flip

    if np.any(registry.is_always_yes):
        votes[registry.is_always_yes, :] = True
    if np.any(registry.is_always_no):
        votes[registry.is_always_no, :] = False

    bias_active_validators = registry.bias_enabled & (
        (registry.turn_fraction == 0.0) | (exogenous_progress >= registry.turn_fraction)
    )
    if np.any(bias_active_validators):
        b_idx = np.where(bias_active_validators)[0]
        targets = registry.bias_target[b_idx][:, None]
        involved = (targets == senders[None, :]) | (targets == receivers[None, :])
        if np.any(involved):
            u_bias = rng.random((len(b_idx), b))
            hit = involved & (u_bias < registry.bias_strength[b_idx][:, None])
            pos_mask = hit & (registry.bias_direction[b_idx][:, None] > 0)
            neg_mask = hit & (registry.bias_direction[b_idx][:, None] < 0)
            sub_votes = votes[b_idx, :]
            sub_votes = np.where(pos_mask, True, np.where(neg_mask, False, sub_votes))
            votes[b_idx, :] = sub_votes

    return votes, ledger_valid, ledger_reasons
