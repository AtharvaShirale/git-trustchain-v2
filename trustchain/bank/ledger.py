"""Exact-accounting Banking Ledger with decoupled read-only check() and commit().

Uses exact integer minor units (scale = 100) to guarantee zero float drift.
Preserves the six validity checks in exact logical order:
  1. Signature validity
  2. Sender active
  3. Correct nonce
  4. Balance >= amount + fee
  5. Receiver active
  6. Daily transfer limit
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Set, Tuple

from trustchain.config import BankConfig
from trustchain.bank.models import CheckFailureReason, TxStatus, V2Transaction


@dataclass
class AccountState:
    company_id: int
    balance_minor: int
    nonce: int = 0
    active: bool = True
    daily_spent_minor: int = 0


class LedgerOverlay:
    """Copy-on-write snapshot overlay for deterministic intra-block checking."""

    def __init__(self, ledger: "Ledger"):
        self._ledger = ledger
        self._accounts: Dict[int, AccountState] = {}
        self._seen_tx_ids: Set[int] = set(ledger.committed_tx_ids)

    def get_account(self, company_id: int) -> AccountState:
        if company_id not in self._accounts:
            src = self._ledger.accounts[company_id]
            self._accounts[company_id] = AccountState(
                company_id=src.company_id,
                balance_minor=src.balance_minor,
                nonce=src.nonce,
                active=src.active,
                daily_spent_minor=src.daily_spent_minor,
            )
        return self._accounts[company_id]

    def mark_seen(self, tx_id: int) -> None:
        self._seen_tx_ids.add(tx_id)

    def is_seen(self, tx_id: int) -> bool:
        return tx_id in self._seen_tx_ids


class Ledger:
    """Authoritative chain-local banking ledger for 300 company accounts."""

    def __init__(self, config: Optional[BankConfig] = None):
        self.config = config or BankConfig()
        init_bal = self.config.initial_balance_minor
        self.accounts: Dict[int, AccountState] = {
            i: AccountState(company_id=i, balance_minor=init_bal, nonce=0, active=True, daily_spent_minor=0)
            for i in range(self.config.n_companies)
        }
        self.current_day: int = 0
        self.initial_supply_minor: int = self.config.n_companies * init_bal
        self.total_income_issued_minor: int = 0
        self.total_fees_collected_minor: int = 0
        self.total_committed_volume_minor: int = 0
        self.committed_count: int = 0
        self.committed_tx_ids: Set[int] = set()

    def add_manual_account(self, account_id: int) -> None:
        if account_id in self.accounts or account_id < self.config.n_companies:
            raise ValueError("The manual account ID is unavailable.")
        self.accounts[account_id] = AccountState(company_id=account_id, balance_minor=0)

    def create_overlay(self) -> LedgerOverlay:
        """Create a lightweight read-only copy-on-write snapshot overlay."""
        return LedgerOverlay(self)

    def advance_day_to(self, target_day: int) -> None:
        """Advance the modelled calendar day identically to the shared demand clock."""
        while self.current_day < target_day:
            self.current_day += 1
            income = self.config.daily_income_minor
            for account_id, acc in self.accounts.items():
                acc.daily_spent_minor = 0
                if account_id < self.config.n_companies:
                    acc.balance_minor += income
            self.total_income_issued_minor += self.config.n_companies * income

    def check_tx(
        self,
        tx: V2Transaction,
        overlay: Optional[LedgerOverlay] = None,
    ) -> Tuple[bool, CheckFailureReason]:
        """Strictly read-only validity check against ledger (or block overlay)."""
        if tx.sender not in self.accounts or tx.receiver not in self.accounts or tx.sender == tx.receiver:
            return False, CheckFailureReason.INVALID_PARTIES
        if tx.amount_minor <= 0 or tx.fee_minor < 0:
            return False, CheckFailureReason.INVALID_AMOUNT

        if overlay is not None:
            if overlay.is_seen(tx.tx_id):
                return False, CheckFailureReason.DUPLICATE_TX
            sender_acc = overlay.get_account(tx.sender)
            receiver_acc = overlay.get_account(tx.receiver)
        else:
            if tx.tx_id in self.committed_tx_ids:
                return False, CheckFailureReason.DUPLICATE_TX
            sender_acc = self.accounts[tx.sender]
            receiver_acc = self.accounts[tx.receiver]

        # Six checks in exact established order
        if not tx.sig_valid:
            return False, CheckFailureReason.INVALID_SIGNATURE
        if not (tx.sender_active and sender_acc.active):
            return False, CheckFailureReason.SENDER_INACTIVE
        if tx.nonce != sender_acc.nonce:
            return False, CheckFailureReason.NONCE_MISMATCH
        if sender_acc.balance_minor < tx.amount_minor + tx.fee_minor:
            return False, CheckFailureReason.INSUFFICIENT_BALANCE
        if not (tx.receiver_active and receiver_acc.active):
            return False, CheckFailureReason.RECEIVER_INACTIVE
        if sender_acc.daily_spent_minor + tx.amount_minor > self.config.daily_transfer_limit_minor:
            return False, CheckFailureReason.DAILY_LIMIT_EXCEEDED

        return True, CheckFailureReason.NONE

    def apply_to_overlay(self, tx: V2Transaction, overlay: LedgerOverlay) -> Tuple[bool, CheckFailureReason]:
        """Validate tx sequentially against overlay and update overlay if valid."""
        ok, reason = self.check_tx(tx, overlay=overlay)
        if not ok:
            return False, reason
        sender_acc = overlay.get_account(tx.sender)
        receiver_acc = overlay.get_account(tx.receiver)
        sender_acc.balance_minor -= tx.amount_minor + tx.fee_minor
        sender_acc.daily_spent_minor += tx.amount_minor
        sender_acc.nonce += 1
        receiver_acc.balance_minor += tx.amount_minor
        overlay.mark_seen(tx.tx_id)
        return True, CheckFailureReason.NONE

    def commit_tx(self, tx: V2Transaction, commit_ms: float) -> Tuple[bool, CheckFailureReason]:
        """Commit an accepted transaction ONLY if deterministic ledger checks pass.

        If consensus erroneously accepted an invalid transaction, preserve ledger
        safety by refusing state mutation while reporting the check failure.
        """
        ok, reason = self.check_tx(tx, overlay=None)
        if not ok:
            tx.committed = False
            tx.failure_reason = reason
            return False, reason

        sender_acc = self.accounts[tx.sender]
        receiver_acc = self.accounts[tx.receiver]
        sender_acc.balance_minor -= tx.amount_minor + tx.fee_minor
        sender_acc.daily_spent_minor += tx.amount_minor
        sender_acc.nonce += 1
        receiver_acc.balance_minor += tx.amount_minor

        self.committed_tx_ids.add(tx.tx_id)
        self.total_fees_collected_minor += tx.fee_minor
        self.total_committed_volume_minor += tx.amount_minor
        self.committed_count += 1

        tx.committed = True
        tx.commit_ms = commit_ms
        tx.status = TxStatus.COMMITTED
        tx.failure_reason = CheckFailureReason.NONE
        return True, CheckFailureReason.NONE

    def verify_conservation(self) -> Tuple[bool, int]:
        """Verify: sum(balances) + fees == initial_supply + income_issued, no negative balances."""
        balances = [acc.balance_minor for acc in self.accounts.values()]
        if any(b < 0 for b in balances):
            return False, -1
        lhs = sum(balances) + self.total_fees_collected_minor
        rhs = self.initial_supply_minor + self.total_income_issued_minor
        return (lhs == rhs), (lhs - rhs)
