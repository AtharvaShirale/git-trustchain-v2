"""Chain-local Mempool managing exogenous request queues, materialization, retries, and expiry.

Policy (Section 6.4 & 7.4):
- External requests enter waiting queues immediately at arrival_ms without
  mutating ledger balances or silently dropping concurrent same-sender requests.
- A request is materialized into an immutable V2Transaction when selected for
  block inclusion (using a deterministic sequential LedgerOverlay so multiple
  valid requests from the same sender can safely occupy the same block).
- Undecided transactions remain in the unsettled retry pool with their exact
  immutable nonce and amount (never rewritten on retry); new queued requests
  for that sender wait behind the unsettled retry until it finalizes.
- Waiting requests exceeding max_tx_age_slots or max_tx_attempts expire
  cleanly using public slot age only.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Dict, List, Optional, Set, Tuple

from trustchain.config import BankConfig, V2Config
from trustchain.bank.models import CheckFailureReason, ExogenousRequest, TxStatus, V2Transaction
from trustchain.bank.ledger import Ledger, LedgerOverlay


class Mempool:
    """Deterministic mempool with non-blocking queues and immutable retry transactions."""

    def __init__(self, bank_config: Optional[BankConfig] = None, sim_config: Optional[V2Config] = None):
        self.bank_cfg = bank_config or BankConfig()
        self.sim_cfg = sim_config or V2Config()
        self._waiting_requests: "OrderedDict[int, ExogenousRequest]" = OrderedDict()
        self._req_admitted_slot: Dict[int, int] = {}
        self._unsettled: "OrderedDict[int, V2Transaction]" = OrderedDict()
        self._unsettled_senders: Set[int] = set()
        self.expired_count: int = 0
        self.rejected_count: int = 0

    def admit_request(self, req: ExogenousRequest, ledger: Ledger, current_slot: int) -> None:
        """Admit a shared external request into the chain-local waiting mempool."""
        self._waiting_requests[req.req_id] = req
        self._req_admitted_slot[req.req_id] = current_slot

    def size(self) -> int:
        return len(self._waiting_requests) + len(self._unsettled)

    def has_unsettled_for_sender(self, sender: int) -> bool:
        return sender in self._unsettled_senders

    def unsettled_transactions(self) -> List[V2Transaction]:
        return list(self._unsettled.values())

    def waiting_requests(self) -> List[ExogenousRequest]:
        return list(self._waiting_requests.values())

    def waiting_request(self, req_id: int) -> Optional[ExogenousRequest]:
        return self._waiting_requests.get(req_id)

    def preview_waiting_transactions(
        self,
        ledger: Ledger,
        limit: Optional[int] = None,
    ) -> List[V2Transaction]:
        """Materialize read-only WAITING previews for unincluded queue requests."""
        out: List[V2Transaction] = []
        overlay = ledger.create_overlay()
        for req in self._waiting_requests.values():
            tx = self.preview_candidate(req, overlay, ledger)
            tx.status = TxStatus.WAITING
            tx.consensus_outcome = None
            out.append(tx)
            if limit is not None and len(out) >= limit:
                break
        return out

    def preview_waiting_request(self, req_id: int, ledger: Ledger) -> Optional[V2Transaction]:
        """Materialize one read-only WAITING preview by request ID."""
        req = self._waiting_requests.get(req_id)
        if req is None:
            return None
        overlay = ledger.create_overlay()
        tx = self.preview_candidate(req, overlay, ledger)
        tx.status = TxStatus.WAITING
        tx.consensus_outcome = None
        return tx

    def preview_candidate(
        self,
        req: ExogenousRequest,
        overlay: LedgerOverlay,
        ledger: Ledger,
    ) -> V2Transaction:
        """Materialize a read-only candidate V2Transaction against a sequential overlay."""
        sender_acc = overlay.get_account(req.sender)
        sig_valid = req.fault_kind != CheckFailureReason.INVALID_SIGNATURE
        sender_active = req.fault_kind != CheckFailureReason.SENDER_INACTIVE
        receiver_active = req.fault_kind != CheckFailureReason.RECEIVER_INACTIVE

        if req.fault_kind == CheckFailureReason.NONCE_MISMATCH:
            nonce = sender_acc.nonce + 1
        else:
            nonce = sender_acc.nonce

        if req.fault_kind == CheckFailureReason.INSUFFICIENT_BALANCE:
            amount_minor = sender_acc.balance_minor + self.bank_cfg.daily_income_minor + 100_000
        elif req.fault_kind == CheckFailureReason.DAILY_LIMIT_EXCEEDED:
            amount_minor = self.bank_cfg.daily_transfer_limit_minor + 50_000
        else:
            amount_minor = req.intended_amount_minor

        admitted_slot = self._req_admitted_slot.get(req.req_id, 0)
        return V2Transaction(
            tx_id=req.req_id,
            req_id=req.req_id,
            sender=req.sender,
            receiver=req.receiver,
            amount_minor=amount_minor,
            fee_minor=req.fee_minor,
            nonce=nonce,
            arrival_ms=req.arrival_ms,
            weight=req.weight,
            sig_valid=sig_valid,
            sender_active=sender_active,
            receiver_active=receiver_active,
            materialized_day=ledger.current_day,
            injected_fault=req.fault_kind,
            status=TxStatus.INCLUDED,
            admitted_slot=admitted_slot,
        )

    def commit_selection_from_queue(self, tx: V2Transaction) -> None:
        """Promote selected candidate out of waiting queue into active block execution."""
        if tx.req_id in self._waiting_requests:
            del self._waiting_requests[tx.req_id]
        elif tx.tx_id in self._unsettled:
            del self._unsettled[tx.tx_id]
            if not any(t.sender == tx.sender for t in self._unsettled.values()):
                self._unsettled_senders.discard(tx.sender)

    def return_undecided(self, tx: V2Transaction) -> None:
        """Keep materialized transaction immutable for subsequent slot retry."""
        tx.status = TxStatus.UNDECIDED
        self._unsettled[tx.tx_id] = tx
        self._unsettled_senders.add(tx.sender)

    def remove_finalized(self, tx_id: int, ledger: Optional[Ledger] = None) -> Optional[V2Transaction]:
        tx = self._unsettled.pop(tx_id, None)
        if tx is not None:
            if not any(t.sender == tx.sender for t in self._unsettled.values()):
                self._unsettled_senders.discard(tx.sender)
        self._req_admitted_slot.pop(tx_id, None)
        return tx

    def expire_stale(self, current_slot: int, ledger: Ledger) -> List[V2Transaction]:
        """Expire unsettled retries and waiting requests exceeding TTL or max attempts."""
        expired: List[V2Transaction] = []

        # 1. Expire unsettled retries exceeding attempt/age limit
        u_ids = [
            tid
            for tid, tx in self._unsettled.items()
            if tx.attempt_count >= self.sim_cfg.max_tx_attempts
            or (current_slot - tx.admitted_slot) >= self.sim_cfg.max_tx_age_slots
        ]
        for tid in u_ids:
            tx = self._unsettled.pop(tid)
            if not any(t.sender == tx.sender for t in self._unsettled.values()):
                self._unsettled_senders.discard(tx.sender)
            self._req_admitted_slot.pop(tid, None)
            tx.status = TxStatus.EXPIRED
            self.expired_count += 1
            expired.append(tx)

        # 2. Expire aged unmaterialized waiting requests
        w_ids = [
            rid
            for rid in self._waiting_requests
            if (current_slot - self._req_admitted_slot.get(rid, current_slot)) >= self.sim_cfg.max_tx_age_slots
        ]
        if w_ids:
            tmp_overlay = ledger.create_overlay()
            for rid in w_ids:
                req = self._waiting_requests.pop(rid)
                tx = self.preview_candidate(req, tmp_overlay, ledger)
                self._req_admitted_slot.pop(rid, None)
                tx.status = TxStatus.EXPIRED
                self.expired_count += 1
                expired.append(tx)

        return expired
