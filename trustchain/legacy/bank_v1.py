"""Production Bank module for TrustChain.

Manages 300 company accounts (Company 7 is XYZ): balances, nonces, active flags
and daily transfer limits. Every transaction is generated **honestly**: the
sender must be able to afford it under its real balance and remaining daily
limit. Nothing is topped up and no limit is reset mid-transaction to make a
transfer pass.

Failure injection models invalid *attempts* (bad signature, wrong nonce, an
amount above balance or above the daily limit, an inactive party), chosen so
that exactly one check fails. Account state is never mutated to force an
outcome; the only legitimate state changes are:

* a successful transfer (sender pays amount + fee, nonce + 1, receiver credited),
* ``advance_day()`` at a modelled calendar-day boundary, which resets each
  account's ``daily_spent`` and credits modelled ``daily_income`` (companies
  earn revenue). ``next_transaction()`` calls it after ``txs_per_day`` rounds.

Six checks, in order: signature, sender active, nonce match, balance covers
amount + fee, receiver active, daily transfer limit.

Output contract: ``(tx_id, sender, receiver, weight, truth_valid)`` with senders
and receivers integers 0..299 and ``sender != receiver``.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional

import numpy as np


class CheckFailureReason(str, Enum):
    NONE = "none"
    INVALID_SIGNATURE = "invalid_signature"
    SENDER_INACTIVE = "sender_inactive"
    NONCE_MISMATCH = "nonce_mismatch"
    INSUFFICIENT_BALANCE = "insufficient_balance"
    RECEIVER_INACTIVE = "receiver_inactive"
    DAILY_LIMIT_EXCEEDED = "daily_limit_exceeded"


@dataclass(frozen=True)
class Transaction:
    """The five-field contract consumed by the validator module."""

    tx_id: int
    sender: int
    receiver: int
    weight: int
    valid: bool  # == truth_valid


@dataclass(frozen=True)
class TransferResult:
    """Everything the UI needs to display one transfer attempt."""

    tx_id: int
    sender: int
    receiver: int
    amount: float
    fee: float
    weight: int
    truth_valid: bool
    failure_reason: CheckFailureReason
    sender_balance_after: float
    receiver_balance_after: float
    nonce_after: int


@dataclass
class BankConfig:
    n_companies: int = 300
    target_company_id: int = 7  # XYZ

    # Balances / limits. Sized so a company's limit is a real constraint but
    # not the binding one at the modelled tx rate (300 companies x 250 tx/day
    # capacity vs 1000 tx/day demanded); otherwise the most popular senders
    # would be starved and the Zipf sender distribution would be distorted.
    initial_balance: float = 10_000_000.0
    daily_income: float = 5_000_000.0   # credited at each day rollover
    daily_transfer_limit: float = 5_000_000.0
    transfer_fee: float = 10.0
    min_amount: float = 100.0
    max_amount: float = 20_000.0
    txs_per_day: int = 1_000   # one window == one modelled day

    # Target invalid rates
    p_invalid_general: float = 0.05
    p_invalid_company7: float = 0.15

    # Weight distribution (matches fake_bank / project spec): 6 base,
    # +2 for a batch transaction, +1 for a large one -> 6, 7, 8 or 9.
    base_weight: int = 6
    p_batch: float = 0.10
    batch_extra_weight: int = 2
    p_large: float = 0.05
    large_extra_weight: int = 1


@dataclass
class Account:
    company_id: int
    balance: float
    nonce: int = 0
    active: bool = True
    daily_spent: float = 0.0


class Bank:
    """Simulated bank for 300 company accounts with real feasibility rules."""

    def __init__(self, config: Optional[BankConfig] = None, seed: Optional[int] = 42):
        self.config = config or BankConfig()
        self.seed = seed
        self.rng = np.random.default_rng(seed)
        self.tx_counter = 0
        self.day = 0
        self.txs_today = 0

        companies = np.arange(self.config.n_companies)
        zipf = 1.0 / (companies + 1.0)
        self.company_probs = zipf / zipf.sum()

        self.accounts: Dict[int, Account] = {
            i: Account(
                company_id=i,
                balance=self.config.initial_balance,
                nonce=0,
                active=True,
                daily_spent=0.0,
            )
            for i in range(self.config.n_companies)
        }

    # ------------------------------------------------------------------ state
    def advance_day(self) -> None:
        """Model a calendar-day rollover: reset daily spend, credit income."""
        self.day += 1
        self.txs_today = 0
        for acc in self.accounts.values():
            acc.daily_spent = 0.0
            acc.balance += self.config.daily_income

    def reset_daily_limits(self) -> None:
        """Backwards-compatible alias: roll the day over."""
        self.advance_day()

    # ------------------------------------------------------------ feasibility
    def _remaining_limit(self, acc: Account) -> float:
        return self.config.daily_transfer_limit - acc.daily_spent

    def _spendable(self, acc: Account) -> float:
        """Largest amount whose amount + fee fits the balance."""
        return acc.balance - self.config.transfer_fee

    def max_affordable(self, acc: Account) -> float:
        """Largest valid amount under BOTH the balance and the daily limit."""
        return min(self.config.max_amount, self._spendable(acc), self._remaining_limit(acc))

    def can_transfer(self, acc: Account) -> bool:
        return self.max_affordable(acc) >= self.config.min_amount

    def _pick_sender(self) -> Optional[int]:
        """Sample a sender that can actually afford a transfer right now."""
        for _ in range(50):
            sender = int(self.rng.choice(self.config.n_companies, p=self.company_probs))
            if self.can_transfer(self.accounts[sender]):
                return sender
        return None

    def _pick_receiver(self, sender: int) -> int:
        probs = self.company_probs.copy()
        probs[sender] = 0.0
        probs /= probs.sum()
        return int(self.rng.choice(self.config.n_companies, p=probs))

    # -------------------------------------------------------------- generation
    def generate_raw_transaction(self):
        """Build the next candidate transaction without mutating account state.

        Returns the bundle consumed by :meth:`process_and_execute`.
        """
        tx_id = self.tx_counter
        self.tx_counter += 1

        sender = self._pick_sender()
        if sender is None:
            # Every account is temporarily capped (limit or balance). Roll the
            # modelled day over so fresh limits/income apply, then retry once.
            self.advance_day()
            sender = self._pick_sender()
            if sender is None:  # pragma: no cover - unreachable with defaults
                raise RuntimeError("no account can afford a transfer after a day rollover")

        receiver = self._pick_receiver(sender)
        sender_acc = self.accounts[sender]

        weight = self.config.base_weight
        if self.rng.random() < self.config.p_batch:
            weight += self.config.batch_extra_weight
        if self.rng.random() < self.config.p_large:
            weight += self.config.large_extra_weight

        is_company7 = sender == self.config.target_company_id or receiver == self.config.target_company_id
        p_invalid = (
            self.config.p_invalid_company7 if is_company7 else self.config.p_invalid_general
        )
        inject_failure = bool(self.rng.random() < p_invalid)

        fee = self.config.transfer_fee
        affordable = self.max_affordable(sender_acc)
        remaining = self._remaining_limit(sender_acc)
        spendable = self._spendable(sender_acc)

        # Checks that can be failed in isolation for THIS account right now.
        candidates = [1, 2, 3, 5]  # signature, sender inactive, nonce, receiver inactive
        if spendable > remaining:  # a limit-only breach is expressible
            candidates.append(6)
        candidates.append(4)       # balance breach is always expressible

        fail_check = int(self.rng.choice(candidates)) if inject_failure else 0

        nonce = sender_acc.nonce
        sig_valid = True
        sender_active = True
        receiver_active = True

        if fail_check == 0:
            amount = float(self.rng.uniform(self.config.min_amount, affordable))
        elif fail_check == 1:
            amount = float(self.rng.uniform(self.config.min_amount, affordable))
            sig_valid = False
        elif fail_check == 2:
            amount = float(self.rng.uniform(self.config.min_amount, affordable))
            sender_active = False
        elif fail_check == 3:
            amount = float(self.rng.uniform(self.config.min_amount, affordable))
            nonce = sender_acc.nonce + 1
        elif fail_check == 4:
            amount = sender_acc.balance + 1_000.0  # clearly unaffordable
        elif fail_check == 5:
            amount = float(self.rng.uniform(self.config.min_amount, affordable))
            receiver_active = False
        else:  # 6: above the remaining daily limit but within the balance
            low = remaining + max(fee, 1.0)
            high = spendable
            amount = float(self.rng.uniform(low, high)) if high > low else spendable

        return (
            tx_id,
            sender,
            receiver,
            weight,
            amount,
            fee,
            nonce,
            sig_valid,
            sender_active,
            receiver_active,
        )

    # --------------------------------------------------------------- checks
    def process_and_execute(
        self,
        tx_id: int,
        sender: int,
        receiver: int,
        weight: int,
        amount: float,
        fee: float,
        nonce: int,
        sig_valid: bool,
        sender_active: bool,
        receiver_active: bool,
    ) -> TransferResult:
        """Apply the six checks in order, then execute only if all pass."""
        sender_acc = self.accounts[sender]
        receiver_acc = self.accounts[receiver]

        failure_reason = CheckFailureReason.NONE
        truth_valid = True

        if not sig_valid:
            failure_reason = CheckFailureReason.INVALID_SIGNATURE
        elif not (sender_active and sender_acc.active):
            failure_reason = CheckFailureReason.SENDER_INACTIVE
        elif nonce != sender_acc.nonce:
            failure_reason = CheckFailureReason.NONCE_MISMATCH
        elif sender_acc.balance < amount + fee:
            failure_reason = CheckFailureReason.INSUFFICIENT_BALANCE
        elif not (receiver_active and receiver_acc.active):
            failure_reason = CheckFailureReason.RECEIVER_INACTIVE
        elif sender_acc.daily_spent + amount > self.config.daily_transfer_limit:
            failure_reason = CheckFailureReason.DAILY_LIMIT_EXCEEDED
        else:
            sender_acc.balance -= amount + fee
            sender_acc.daily_spent += amount
            sender_acc.nonce += 1
            receiver_acc.balance += amount

        truth_valid = failure_reason is CheckFailureReason.NONE

        return TransferResult(
            tx_id=tx_id,
            sender=sender,
            receiver=receiver,
            amount=amount,
            fee=fee,
            weight=weight,
            truth_valid=truth_valid,
            failure_reason=failure_reason,
            sender_balance_after=sender_acc.balance,
            receiver_balance_after=receiver_acc.balance,
            nonce_after=sender_acc.nonce,
        )

    # ------------------------------------------------------------- public API
    def next_transfer_result(self) -> TransferResult:
        if self.txs_today >= self.config.txs_per_day:
            self.advance_day()
        result = self.process_and_execute(*self.generate_raw_transaction())
        self.txs_today += 1
        return result

    def next_transaction(self) -> Transaction:
        """Drop-in replacement for ``fake_bank.next_transaction()``."""
        res = self.next_transfer_result()
        return Transaction(
            tx_id=res.tx_id,
            sender=res.sender,
            receiver=res.receiver,
            weight=res.weight,
            valid=res.truth_valid,
        )

    def generate_batch(self, count: int) -> List[Transaction]:
        return [self.next_transaction() for _ in range(count)]
