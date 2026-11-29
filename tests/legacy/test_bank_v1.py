"""Unit and distributional tests for real Bank module."""

import pytest
import numpy as np
from bank import Bank, BankConfig, Transaction, CheckFailureReason, TransferResult


def test_bank_5_field_contract():
    bank = Bank(seed=123)
    tx = bank.next_transaction()
    
    assert isinstance(tx, Transaction)
    assert tx.tx_id == 0
    assert 0 <= tx.sender < 300
    assert 0 <= tx.receiver < 300
    assert tx.sender != tx.receiver
    assert tx.weight in [6, 7, 8, 9]
    assert isinstance(tx.valid, bool)


def test_six_checks_fail_independently():
    bank = Bank(seed=42)
    s, r = 10, 20
    
    # 1. Invalid signature
    res1 = bank.process_and_execute(
        tx_id=1, sender=s, receiver=r, weight=8, amount=100.0, fee=10.0,
        nonce=bank.accounts[s].nonce, sig_valid=False, sender_active=True, receiver_active=True
    )
    assert not res1.truth_valid
    assert res1.failure_reason == CheckFailureReason.INVALID_SIGNATURE

    # 2. Sender inactive
    res2 = bank.process_and_execute(
        tx_id=2, sender=s, receiver=r, weight=8, amount=100.0, fee=10.0,
        nonce=bank.accounts[s].nonce, sig_valid=True, sender_active=False, receiver_active=True
    )
    assert not res2.truth_valid
    assert res2.failure_reason == CheckFailureReason.SENDER_INACTIVE

    # 3. Nonce mismatch
    res3 = bank.process_and_execute(
        tx_id=3, sender=s, receiver=r, weight=8, amount=100.0, fee=10.0,
        nonce=bank.accounts[s].nonce + 99, sig_valid=True, sender_active=True, receiver_active=True
    )
    assert not res3.truth_valid
    assert res3.failure_reason == CheckFailureReason.NONCE_MISMATCH

    # 4. Insufficient balance
    res4 = bank.process_and_execute(
        tx_id=4, sender=s, receiver=r, weight=8, amount=bank.accounts[s].balance + 1000.0, fee=10.0,
        nonce=bank.accounts[s].nonce, sig_valid=True, sender_active=True, receiver_active=True
    )
    assert not res4.truth_valid
    assert res4.failure_reason == CheckFailureReason.INSUFFICIENT_BALANCE

    # 5. Receiver inactive
    res5 = bank.process_and_execute(
        tx_id=5, sender=s, receiver=r, weight=8, amount=100.0, fee=10.0,
        nonce=bank.accounts[s].nonce, sig_valid=True, sender_active=True, receiver_active=False
    )
    assert not res5.truth_valid
    assert res5.failure_reason == CheckFailureReason.RECEIVER_INACTIVE

    # 6. Daily limit exceeded
    res6 = bank.process_and_execute(
        tx_id=6, sender=s, receiver=r, weight=8, amount=bank.config.daily_transfer_limit + 500.0, fee=10.0,
        nonce=bank.accounts[s].nonce, sig_valid=True, sender_active=True, receiver_active=True
    )
    assert not res6.truth_valid
    assert res6.failure_reason == CheckFailureReason.DAILY_LIMIT_EXCEEDED


def test_bank_statistics_10k():
    bank = Bank(seed=42)
    n = 10_000
    txs = bank.generate_batch(n)

    invalids = [not t.valid for t in txs]
    company7_txs = [(t.sender == 7 or t.receiver == 7) for t in txs]
    company7_invalids = [not t.valid for t in txs if (t.sender == 7 or t.receiver == 7)]
    non_c7_invalids = [not t.valid for t in txs if not (t.sender == 7 or t.receiver == 7)]

    overall_invalid_rate = np.mean(invalids)
    c7_appearance_rate = np.mean(company7_txs)
    c7_invalid_rate = np.mean(company7_invalids)
    non_c7_invalid_rate = np.mean(non_c7_invalids)

    assert 0.045 <= overall_invalid_rate <= 0.065
    assert 0.030 <= c7_appearance_rate <= 0.050
    assert 0.11 <= c7_invalid_rate <= 0.19
    assert 0.040 <= non_c7_invalid_rate <= 0.060


def test_bank_determinism():
    b1 = Bank(seed=999)
    b2 = Bank(seed=999)

    t1 = b1.generate_batch(100)
    t2 = b2.generate_batch(100)

    for a, b in zip(t1, t2):
        assert a == b


def _find_engine_repo():
    """Locate Sarthak's validator module, or None in a standalone package."""
    import os
    from pathlib import Path

    here = Path(__file__).resolve().parent
    candidates = [
        Path(os.environ.get("TRUSTCHAIN_REPO", "")),
        here.parent / "Sarthak's Work",
        here.parent.parent / "Sarthak's Work",
        Path.cwd() / "Sarthak's Work",
    ]
    for c in candidates:
        if (c / "validators" / "engine.py").exists():
            return c
    return None


def test_plug_into_simulation_engine():
    import sys

    repo = _find_engine_repo()
    if repo is None:
        pytest.skip("Sarthak's validator module not present; set TRUSTCHAIN_REPO to run this test")
    sys.path.insert(0, str(repo))
    from validators.config import Config
    from validators.registry import load_registry
    from validators.engine import SimulationEngine

    cfg = Config(run_length=10, window_size=5, seed=42)
    reg = load_registry(config=cfg)
    bank = Bank(seed=42)
    eng = SimulationEngine(registry=reg, config=cfg, seed=42, planned_run=10)

    for _ in range(10):
        tx = bank.next_transaction()
        res = eng.process_transaction(
            tx_id=tx.tx_id,
            sender=tx.sender,
            receiver=tx.receiver,
            weight=tx.weight,
            truth_valid=tx.valid,
        )
        assert res.outcome in [-1, 0, 1]


def test_valid_transfers_need_no_state_rescue():
    """A valid transfer must pass on the state it was built against.

    Guards the honesty fix: no balance top-up and no daily_spent reset may be
    what makes a transfer pass, and a failed transfer must leave state alone.
    """
    bank = Bank(seed=7)
    for _ in range(2000):
        raw = bank.generate_raw_transaction()
        _, sender, receiver, _, amount, fee, _, _, _, _ = raw
        acc = bank.accounts[sender]
        pre_balance, pre_spent, pre_nonce = acc.balance, acc.daily_spent, acc.nonce

        res = bank.process_and_execute(*raw)

        if res.truth_valid:
            # It passed on its own merits, not because state was repaired.
            assert amount + fee <= pre_balance + 1e-9
            assert pre_spent + amount <= bank.config.daily_transfer_limit + 1e-9
            assert acc.balance == pre_balance - (amount + fee)
            assert acc.daily_spent == pre_spent + amount
            assert acc.nonce == pre_nonce + 1
        else:
            # A rejected transfer must not have been topped up or reset.
            assert acc.balance == pre_balance
            assert acc.daily_spent == pre_spent
            assert acc.nonce == pre_nonce
