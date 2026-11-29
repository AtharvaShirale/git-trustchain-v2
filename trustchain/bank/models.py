"""Data contracts and domain models for TrustChain V2 Bank, Mempool, and Ledger."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


class CheckFailureReason(str, Enum):
    NONE = "none"
    INVALID_SIGNATURE = "invalid_signature"
    SENDER_INACTIVE = "sender_inactive"
    NONCE_MISMATCH = "nonce_mismatch"
    INSUFFICIENT_BALANCE = "insufficient_balance"
    RECEIVER_INACTIVE = "receiver_inactive"
    DAILY_LIMIT_EXCEEDED = "daily_limit_exceeded"
    DUPLICATE_TX = "duplicate_tx"
    INVALID_PARTIES = "invalid_parties"
    INVALID_AMOUNT = "invalid_amount"


class TxStatus(str, Enum):
    SUBMITTED = "submitted"
    WAITING = "waiting"
    INCLUDED = "included"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    UNDECIDED = "undecided"
    COMMITTED = "committed"
    EXPIRED = "expired"


@dataclass(frozen=True)
class ExogenousRequest:
    """Shared external demand request identical across both comparison chains."""

    req_id: int
    arrival_ms: float
    request_day: int
    sender: int
    receiver: int
    intended_amount_minor: int
    fee_minor: int
    weight: int
    fault_kind: CheckFailureReason


@dataclass
class V2Transaction:
    """Immutable materialized transaction inside a chain's mempool and blocks."""

    tx_id: int
    req_id: int
    sender: int
    receiver: int
    amount_minor: int
    fee_minor: int
    nonce: int
    arrival_ms: float
    weight: int
    sig_valid: bool
    sender_active: bool
    receiver_active: bool
    materialized_day: int
    injected_fault: CheckFailureReason  # Evaluation provenance only; never read by runtime

    status: TxStatus = TxStatus.WAITING
    admitted_slot: int = 0
    attempt_count: int = 0
    first_included_slot: Optional[int] = None
    last_included_slot: Optional[int] = None
    decision_ms: Optional[float] = None
    commit_ms: Optional[float] = None
    consensus_outcome: Optional[int] = None  # 1=accept, 0=reject, -1=undecided
    committed: bool = False
    failure_reason: CheckFailureReason = CheckFailureReason.NONE
