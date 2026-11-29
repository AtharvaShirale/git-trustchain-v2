"""Unit tests for consensus.py (Step 7 of Implementation Plan)."""

import pytest
import numpy as np
from validators.config import Config
from validators.registry import load_registry
from validators.consensus import evaluate_consensus, ConsensusResult


def test_hand_made_accepted_at_180ms():
    # Example from Project Details Section 8:
    # Total stake 100: A30 YES at 120 ms, B25 YES at 140 ms, C20 NO at 150 ms, D15 YES at 180 ms, E10 offline.
    # Running YES stake: 30, 55, 55, 70. Passes 66.7 at 180 ms.
    config = Config()
    registry = load_registry(config=config)

    # Use first 5 validators, customize their stakes to 30, 25, 20, 15, 10
    registry.stake_int[:5] = np.array([30_000, 25_000, 20_000, 15_000, 10_000])
    # Total active stake will be 100_000 if only first 5 active
    active = np.zeros(registry.n_validators, dtype=bool)
    active[:5] = True

    online = np.zeros(registry.n_validators, dtype=bool)
    online[:4] = True  # E is offline

    latencies = np.zeros(registry.n_validators, dtype=float)
    latencies[0] = 120.0
    latencies[1] = 140.0
    latencies[2] = 150.0
    latencies[3] = 180.0
    latencies[4] = 999.0

    votes = np.zeros(registry.n_validators, dtype=bool)
    votes[0] = True   # A YES
    votes[1] = True   # B YES
    votes[2] = False  # C NO
    votes[3] = True   # D YES

    res = evaluate_consensus(registry, votes, latencies, online, active, config, include_timeline=True)

    assert not res.skipped
    assert res.outcome == 1
    assert res.decision_ms == 180.0
    assert pytest.approx(res.yes_stake_share) == 0.70
    assert pytest.approx(res.online_stake_share) == 0.90
    assert res.timeline is not None


def test_hand_made_rejected_at_130ms():
    # Total stake 100: A20 NO at 100 ms, B15 NO at 130 ms. At 130 ms, NO stake = 35 > 33.3 (1/3 of 100).
    # YES can no longer reach 2/3. Outcome rejected at 130 ms.
    config = Config()
    registry = load_registry(config=config)

    registry.stake_int[:5] = np.array([20_000, 15_000, 25_000, 25_000, 15_000])
    active = np.zeros(registry.n_validators, dtype=bool)
    active[:5] = True
    online = np.zeros(registry.n_validators, dtype=bool)
    online[:5] = True

    latencies = np.zeros(registry.n_validators, dtype=float)
    latencies[0] = 100.0
    latencies[1] = 130.0
    latencies[2] = 140.0
    latencies[3] = 160.0
    latencies[4] = 170.0

    votes = np.zeros(registry.n_validators, dtype=bool)
    votes[0] = False  # NO
    votes[1] = False  # NO
    votes[2] = True   # YES
    votes[3] = True   # YES
    votes[4] = False  # NO

    res = evaluate_consensus(registry, votes, latencies, online, active, config)

    assert not res.skipped
    assert res.outcome == 0
    assert res.decision_ms == 130.0


def test_rejection_at_last_online_vote():
    # Case where NO never exceeds 1/3, but total YES is < 2/3 because some validators are offline.
    # Total stake 100. Online stake 75. YES has 55 (55 < 66.7). NO has 20 (20 <= 33.3).
    # Rejection certainty is reached only when the last online vote arrives.
    config = Config()
    registry = load_registry(config=config)

    registry.stake_int[:3] = np.array([55_000, 20_000, 25_000])
    active = np.zeros(registry.n_validators, dtype=bool)
    active[:3] = True

    online = np.zeros(registry.n_validators, dtype=bool)
    online[0] = True  # YES 55 at 100ms
    online[1] = True  # NO 20 at 150ms
    online[2] = False # offline 25

    latencies = np.zeros(registry.n_validators, dtype=float)
    latencies[0] = 100.0
    latencies[1] = 150.0

    votes = np.zeros(registry.n_validators, dtype=bool)
    votes[0] = True
    votes[1] = False

    res = evaluate_consensus(registry, votes, latencies, online, active, config)

    assert not res.skipped
    assert res.outcome == 0
    # Ended at last online vote (150 ms)
    assert res.decision_ms == 150.0


def test_exact_2_over_3_boundary():
    config = Config()
    registry = load_registry(config=config)

    # Total stake 300
    registry.stake_int[:3] = np.array([100_000, 100_000, 100_000])
    active = np.zeros(registry.n_validators, dtype=bool)
    active[:3] = True
    online = np.zeros(registry.n_validators, dtype=bool)
    online[:3] = True

    latencies = np.array([100.0, 120.0, 140.0] + [0.0]*(registry.n_validators-3))

    # Exactly 2/3 (200 out of 300): should accept
    votes = np.zeros(registry.n_validators, dtype=bool)
    votes[0] = True
    votes[1] = True
    votes[2] = False

    res = evaluate_consensus(registry, votes, latencies, online, active, config)
    assert res.outcome == 1

    # One unit less (199_999 out of 300_000): should reject
    registry.stake_int[0] = 99_999
    res2 = evaluate_consensus(registry, votes, latencies, online, active, config)
    assert res2.outcome == 0


def test_skipped_round_boundary():
    config = Config()
    registry = load_registry(config=config)

    # Total stake 100
    registry.stake_int[:2] = np.array([66_000, 34_000])
    active = np.zeros(registry.n_validators, dtype=bool)
    active[:2] = True

    # 66% online (< 2/3): skipped
    online = np.zeros(registry.n_validators, dtype=bool)
    online[0] = True  # 66_000 out of 100_000 (3 * 66_000 = 198_000 < 200_000)

    latencies = np.zeros(registry.n_validators, dtype=float)
    votes = np.ones(registry.n_validators, dtype=bool)

    res = evaluate_consensus(registry, votes, latencies, online, active, config)
    assert res.skipped
    assert res.outcome == -1
    assert np.isnan(res.decision_ms)

    # 67% online (> 2/3): not skipped
    registry.stake_int[0] = 67_000
    registry.stake_int[1] = 33_000
    res2 = evaluate_consensus(registry, votes, latencies, online, active, config)
    assert not res2.skipped
    assert res2.outcome == 1


def test_300_random_consistent_cases():
    config = Config()
    registry = load_registry(config=config)
    rng = np.random.default_rng(777)

    active = np.ones(registry.n_validators, dtype=bool)

    for _ in range(300):
        online = rng.random(registry.n_validators) > 0.10
        votes = rng.random(registry.n_validators) > 0.40
        latencies = rng.uniform(50.0, 500.0, size=registry.n_validators)

        res = evaluate_consensus(registry, votes, latencies, online, active, config)

        if res.skipped:
            assert res.outcome == -1
            assert np.isnan(res.decision_ms)
            assert 3 * res.online_stake_int < 2 * res.total_stake_int
        else:
            assert res.outcome in [0, 1]
            assert not np.isnan(res.decision_ms)
            assert res.decision_ms >= 50.0
            if res.outcome == 1:
                assert 3 * res.yes_stake_int >= 2 * res.total_stake_int
            else:
                assert 3 * res.yes_stake_int < 2 * res.total_stake_int
