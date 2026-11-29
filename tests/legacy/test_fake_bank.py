"""Unit tests for fake_bank.py (Step 3 of Implementation Plan)."""

import pytest
import numpy as np
from validators.config import Config
from validators.fake_bank import StandInBank, Transaction


def test_transaction_fields():
    config = Config()
    bank = StandInBank(config=config, seed=123)
    tx = bank.next_transaction()

    assert isinstance(tx, Transaction)
    assert tx.tx_id == 0
    assert 0 <= tx.sender < config.n_companies
    assert 0 <= tx.receiver < config.n_companies
    assert tx.sender != tx.receiver
    assert tx.weight in [6, 7, 8, 9]
    assert isinstance(tx.valid, bool)


def test_fake_bank_statistics_10k():
    config = Config()
    bank = StandInBank(config=config, seed=42)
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

    # Done when: 10,000 transactions show about 5% invalid (overall ~5.4%),
    # about 15% for company 7, and company 7 in about 4% of transactions.
    assert 0.045 <= overall_invalid_rate <= 0.065
    assert 0.030 <= c7_appearance_rate <= 0.050
    assert 0.11 <= c7_invalid_rate <= 0.19
    assert 0.040 <= non_c7_invalid_rate <= 0.060


def test_deterministic_seed():
    config = Config()
    bank1 = StandInBank(config=config, seed=999)
    bank2 = StandInBank(config=config, seed=999)

    txs1 = bank1.generate_batch(100)
    txs2 = bank2.generate_batch(100)

    for t1, t2 in zip(txs1, txs2):
        assert t1 == t2
