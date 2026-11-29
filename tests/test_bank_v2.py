"""Tests for Decoupled V2 Bank, Exact Accounting Ledger, Demand, and Mempool (T-L1..T-L7)."""

from __future__ import annotations

import numpy as np
import pytest

from trustchain.bank import (
    CheckFailureReason,
    ExogenousDemandGenerator,
    Ledger,
    Mempool,
    TxStatus,
    V2Transaction,
)
from trustchain.config import BankConfig, V2Config
from trustchain.simulation import SlotSimulatorV2
from trustchain.validators import load_public_validators, load_world_registry


def _make_tx(
    tx_id: int,
    sender: int,
    receiver: int,
    amount_minor: int,
    nonce: int,
    fee_minor: int = 1000,
    sig_valid: bool = True,
    sender_active: bool = True,
    receiver_active: bool = True,
) -> V2Transaction:
    return V2Transaction(
        tx_id=tx_id,
        req_id=tx_id,
        sender=sender,
        receiver=receiver,
        amount_minor=amount_minor,
        fee_minor=fee_minor,
        nonce=nonce,
        arrival_ms=float(tx_id),
        weight=6,
        sig_valid=sig_valid,
        sender_active=sender_active,
        receiver_active=receiver_active,
        materialized_day=0,
        injected_fault=CheckFailureReason.NONE,
    )


def test_tl1_six_checks_exact_order_and_minor_units():
    b_cfg = BankConfig()
    ledger = Ledger(b_cfg)
    s, r = 10, 20

    # All faults enabled simultaneously -> check #1 INVALID_SIGNATURE fires first
    t1 = _make_tx(1, s, r, 10_000, nonce=99, sig_valid=False, sender_active=False, receiver_active=False)
    ok, reason = ledger.check_tx(t1)
    assert not ok and reason == CheckFailureReason.INVALID_SIGNATURE

    # #2 SENDER_INACTIVE precedes #3 NONCE_MISMATCH
    t2 = _make_tx(2, s, r, 10_000, nonce=99, sig_valid=True, sender_active=False, receiver_active=False)
    ok, reason = ledger.check_tx(t2)
    assert not ok and reason == CheckFailureReason.SENDER_INACTIVE

    # #3 NONCE_MISMATCH precedes #4 INSUFFICIENT_BALANCE
    t3 = _make_tx(3, s, r, 10**15, nonce=1, sig_valid=True, sender_active=True, receiver_active=False)
    ok, reason = ledger.check_tx(t3)
    assert not ok and reason == CheckFailureReason.NONCE_MISMATCH

    # #4 INSUFFICIENT_BALANCE includes fee_minor (exact minor units) precedes #5 RECEIVER_INACTIVE
    exact_bal = ledger.accounts[s].balance_minor
    t4 = _make_tx(4, s, r, amount_minor=exact_bal, nonce=0, fee_minor=b_cfg.transfer_fee_minor, receiver_active=False)
    ok, reason = ledger.check_tx(t4)
    assert not ok and reason == CheckFailureReason.INSUFFICIENT_BALANCE

    # #5 RECEIVER_INACTIVE precedes #6 DAILY_LIMIT_EXCEEDED
    over_limit = b_cfg.daily_transfer_limit_minor + 100
    t5 = _make_tx(5, s, r, amount_minor=over_limit, nonce=0, receiver_active=False)
    ok, reason = ledger.check_tx(t5)
    assert not ok and reason == CheckFailureReason.RECEIVER_INACTIVE

    # #6 DAILY_LIMIT_EXCEEDED fires cleanly when previous 5 pass
    t6 = _make_tx(6, s, r, amount_minor=over_limit, nonce=0, receiver_active=True)
    ok, reason = ledger.check_tx(t6)
    assert not ok and reason == CheckFailureReason.DAILY_LIMIT_EXCEEDED


def test_tl2_decoupled_check_read_only_and_conservation():
    b_cfg = BankConfig()
    ledger = Ledger(b_cfg)
    s, r = 11, 22
    pre_s = ledger.accounts[s].balance_minor
    pre_r = ledger.accounts[r].balance_minor

    tx = _make_tx(100, s, r, amount_minor=50_000, fee_minor=b_cfg.transfer_fee_minor, nonce=0)
    ok, reason = ledger.check_tx(tx)
    assert ok and reason == CheckFailureReason.NONE
    # Strictly read-only
    assert ledger.accounts[s].balance_minor == pre_s
    assert ledger.accounts[s].nonce == 0
    assert ledger.accounts[r].balance_minor == pre_r

    # Commit mutates exact minor units and preserves conservation
    ok_c, reason_c = ledger.commit_tx(tx, commit_ms=250.0)
    assert ok_c and reason_c == CheckFailureReason.NONE
    assert ledger.accounts[s].balance_minor == pre_s - 50_000 - b_cfg.transfer_fee_minor
    assert ledger.accounts[r].balance_minor == pre_r + 50_000
    assert ledger.accounts[s].nonce == 1
    assert ledger.total_fees_collected_minor == b_cfg.transfer_fee_minor
    cons_ok, diff = ledger.verify_conservation()
    assert cons_ok and diff == 0

    # Duplicate tx check prevents replay
    ok_dup, reason_dup = ledger.check_tx(tx)
    assert not ok_dup and reason_dup == CheckFailureReason.DUPLICATE_TX


def test_tl3_day_boundary_income_and_limit_reset():
    b_cfg = BankConfig()
    ledger = Ledger(b_cfg)
    s = 7
    ledger.accounts[s].daily_spent_minor = b_cfg.daily_transfer_limit_minor
    ledger.advance_day_to(1)
    assert ledger.current_day == 1
    assert ledger.accounts[s].daily_spent_minor == 0
    assert ledger.accounts[s].balance_minor == b_cfg.initial_balance_minor + b_cfg.daily_income_minor
    cons_ok, diff = ledger.verify_conservation()
    assert cons_ok and diff == 0


def test_tl4_exogenous_demand_statistics_and_weights():
    b_cfg = BankConfig()
    cfg = V2Config()
    reqs = ExogenousDemandGenerator(seed=2025, bank_config=b_cfg, sim_config=cfg).generate_requests(20_000)
    assert len(reqs) == 20_000
    assert all(r.sender != r.receiver for r in reqs)
    assert all(reqs[i].arrival_ms <= reqs[i + 1].arrival_ms for i in range(len(reqs) - 1))

    weights = {r.weight for r in reqs}
    assert weights.issubset({6, 7, 8, 9})

    xyz_reqs = [r for r in reqs if r.sender == 7 or r.receiver == 7]
    non_xyz_reqs = [r for r in reqs if r.sender != 7 and r.receiver != 7]
    xyz_bad = sum(1 for r in xyz_reqs if r.fault_kind != CheckFailureReason.NONE) / len(xyz_reqs)
    gen_bad = sum(1 for r in non_xyz_reqs if r.fault_kind != CheckFailureReason.NONE) / len(non_xyz_reqs)
    assert abs(xyz_bad - 0.15) < 0.03
    assert abs(gen_bad - 0.05) < 0.01


def test_tl5_mempool_queue_materialization_no_nonce_cascade():
    """Multiple requests from the same sender materialize sequentially without nonce cascades."""
    b_cfg = BankConfig()
    cfg = V2Config(arrival_rate_per_sec=7.5, max_tx_age_slots=60)
    reg = load_world_registry(config=cfg)
    pub = load_public_validators(config=cfg)
    reqs = ExogenousDemandGenerator(seed=301, bank_config=b_cfg, sim_config=cfg).generate_requests(3_000)
    sim = SlotSimulatorV2(
        registry=reg,
        public_table=pub,
        requests=reqs,
        policy="traditional",
        seed=301,
        scorer_mode="stake_only",
        config=cfg,
        bank_config=b_cfg,
    )
    res = sim.run_all()
    assert res.conservation_ok and res.conservation_diff_minor == 0
    for tx in res.transactions:
        if tx.status == TxStatus.REJECTED:
            # No valid request may silently cascade into a NONCE_MISMATCH failure
            if tx.injected_fault == CheckFailureReason.NONE:
                assert tx.failure_reason != CheckFailureReason.NONCE_MISMATCH
    valid_req_count = sum(1 for r in reqs if r.fault_kind == CheckFailureReason.NONE)
    assert res.total_committed >= valid_req_count - 20


def test_tl6_undecided_retry_immutability():
    """Undecided txs keep immutable nonce/amount and block newer same-sender queue entries."""
    b_cfg = BankConfig()
    ledger = Ledger(b_cfg)
    mp = Mempool(b_cfg, V2Config(max_tx_attempts=6, max_tx_age_slots=30))
    reqs = ExogenousDemandGenerator(seed=99, bank_config=b_cfg).generate_requests(50)
    r0 = reqs[0]
    mp.admit_request(r0, ledger, current_slot=0)
    ov = ledger.create_overlay()
    tx = mp.preview_candidate(r0, ov, ledger)
    mp.commit_selection_from_queue(tx)
    tx.attempt_count = 1
    mp.return_undecided(tx)
    assert mp.has_unsettled_for_sender(r0.sender)
    assert mp.unsettled_transactions()[0].nonce == 0
    assert mp.unsettled_transactions()[0].status == TxStatus.UNDECIDED
