"""Unit tests for engine.py (Step 9 of Implementation Plan)."""

import pytest
import numpy as np
from validators.config import Config
from validators.registry import load_registry
from validators.engine import SimulationEngine
from validators.fake_bank import StandInBank


def test_engine_determinism():
    # Same seed gives identical results, different seed differs
    config = Config()
    registry = load_registry(config=config)

    engine1 = SimulationEngine(registry=registry, config=config, seed=123, planned_run=100)
    engine2 = SimulationEngine(registry=registry, config=config, seed=123, planned_run=100)
    engine3 = SimulationEngine(registry=registry, config=config, seed=456, planned_run=100)

    for i in range(20):
        r1 = engine1.process_transaction(i, 5, 10, 6, True)
        r2 = engine2.process_transaction(i, 5, 10, 6, True)
        r3 = engine3.process_transaction(i, 5, 10, 6, True)

        assert r1.outcome == r2.outcome
        assert r1.decision_ms == r2.decision_ms
        assert r1.yes_share == r2.yes_share

    # Engine 3 should have different decision times due to different seed
    assert r1.decision_ms != r3.decision_ms


def test_engine_accuracy_and_timing():
    # Plan requirement:
    # "outcome equals truth in at least 99.9% of non-skipped rounds with at most 0.5% skipped;
    # typical decision time between 80 and 200 ms"
    config = Config()
    registry = load_registry(config=config)
    engine = SimulationEngine(registry=registry, config=config, seed=42, planned_run=1000)
    bank = StandInBank(config=config, seed=42)

    n_rounds = 1000
    non_skipped_matches = 0
    skipped_count = 0
    decision_times = []

    for _ in range(n_rounds):
        tx = bank.next_transaction()
        res = engine.process_transaction(tx.tx_id, tx.sender, tx.receiver, tx.weight, tx.valid)

        if res.skipped:
            skipped_count += 1
        else:
            expected_outcome = 1 if tx.valid else 0
            if res.outcome == expected_outcome:
                non_skipped_matches += 1
            decision_times.append(res.decision_ms)

    non_skipped_total = n_rounds - skipped_count
    match_rate = non_skipped_matches / non_skipped_total
    skipped_rate = skipped_count / n_rounds

    assert match_rate >= 0.999
    assert skipped_rate <= 0.005

    median_decision = np.median(decision_times)
    assert 80.0 <= median_decision <= 200.0


def test_heavier_means_slower():
    config = Config()
    registry = load_registry(config=config)

    e1 = SimulationEngine(registry=registry, config=config, seed=777, planned_run=100)
    e2 = SimulationEngine(registry=registry, config=config, seed=777, planned_run=100)

    # Simple weight 6 vs heavy weight 18
    r1 = e1.process_transaction(0, 10, 20, 6, True)
    r2 = e2.process_transaction(0, 10, 20, 18, True)

    assert r2.decision_ms > r1.decision_ms


def test_demo_detail():
    config = Config()
    registry = load_registry(config=config)
    engine = SimulationEngine(registry=registry, config=config, seed=123, planned_run=10)

    res = engine.process_transaction(0, 5, 10, 6, True, detail=True)

    assert res.validator_votes is not None
    assert len(res.validator_votes) == 1000
    assert set(np.unique(res.validator_votes)).issubset({-1, 0, 1})
    assert res.latencies is not None
    assert len(res.latencies) == 1000
    assert res.online is not None
    assert res.timeline is not None
    assert "arrival_ms" not in res.timeline or "latency_ms" in res.timeline


def test_all_offline_skipped():
    config = Config()
    registry = load_registry(config=config)
    engine = SimulationEngine(registry=registry, config=config, seed=123, planned_run=10)

    # Force everyone offline
    engine.processes.chain_online.fill(False)

    res = engine.process_transaction(0, 5, 10, 6, True)
    assert res.skipped
    assert res.outcome == -1
    assert np.isnan(res.decision_ms)


def test_pop_window_features():
    config = Config(window_size=50)
    registry = load_registry(config=config)
    engine = SimulationEngine(registry=registry, config=config, seed=123, planned_run=100)

    assert engine.pop_window_features() is None

    # Run 50 rounds to close window 0
    for i in range(50):
        res = engine.process_transaction(i, 5, 10, 6, True)
        if i == 49:
            assert res.window_closed

    df = engine.pop_window_features()
    assert df is not None
    assert len(df) == 1000
    assert df["window"].iloc[0] == 0

    # Calling pop again should return None
    assert engine.pop_window_features() is None
