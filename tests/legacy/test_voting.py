"""Unit tests for voting.py (Step 5 of Implementation Plan)."""

import pytest
import numpy as np
from validators.config import Config
from validators.registry import load_registry
from validators.voting import compute_votes


def test_honest_vote_error_rate():
    config = Config()
    registry = load_registry(config=config)
    rng = np.random.default_rng(42)

    n_rounds = 5000
    planned_run = 10_000
    bad_day = np.zeros(registry.n_validators, dtype=bool)

    honest_mask = registry.is_honest
    expected_error = np.mean(registry.error_rate[honest_mask])

    flips = np.zeros(registry.n_validators, dtype=np.int64)
    for r in range(n_rounds):
        # Transaction on neutral companies (e.g. 10 and 20)
        votes = compute_votes(
            registry=registry,
            truth_valid=True,
            sender=10,
            receiver=20,
            round_no=r,
            planned_run=planned_run,
            bad_day=bad_day,
            rng=rng,
            config=config,
        )
        # For truth_valid=True, wrong vote is False
        flips += (~votes)

    empirical_error = np.mean((flips / n_rounds)[honest_mask])
    assert pytest.approx(empirical_error, abs=0.003) == expected_error


def test_bad_day_triples_error_capped():
    config = Config()
    registry = load_registry(config=config)
    rng = np.random.default_rng(42)

    n_rounds = 5000
    planned_run = 10_000
    bad_day = np.ones(registry.n_validators, dtype=bool)

    honest_mask = registry.is_honest
    expected_error = np.mean(np.minimum(3.0 * registry.error_rate[honest_mask], 0.20))

    flips = np.zeros(registry.n_validators, dtype=np.int64)
    for r in range(n_rounds):
        votes = compute_votes(
            registry=registry,
            truth_valid=True,
            sender=10,
            receiver=20,
            round_no=r,
            planned_run=planned_run,
            bad_day=bad_day,
            rng=rng,
            config=config,
        )
        flips += (~votes)

    empirical_error = np.mean((flips / n_rounds)[honest_mask])
    assert pytest.approx(empirical_error, abs=0.005) == expected_error


def test_lazy_validators_constant():
    config = Config()
    registry = load_registry(config=config)
    rng = np.random.default_rng(42)

    for truth in [True, False]:
        for bad in [True, False]:
            bad_day = np.full(registry.n_validators, bad, dtype=bool)
            votes = compute_votes(
                registry=registry,
                truth_valid=truth,
                sender=7,
                receiver=10,
                round_no=500,
                planned_run=1000,
                bad_day=bad_day,
                rng=rng,
                config=config,
            )
            assert np.all(votes[registry.is_always_yes] == True)
            assert np.all(votes[registry.is_always_no] == False)


def test_biased_approval_formula_on_invalid_target():
    config = Config()
    registry = load_registry(config=config)
    rng = np.random.default_rng(42)

    n_rounds = 5000
    planned_run = 10_000
    bad_day = np.zeros(registry.n_validators, dtype=bool)

    # Use early biased validators (turn_fraction == 0.0)
    early_biased = registry.is_biased & (registry.turn_fraction == 0.0)
    expected_approval = np.mean(
        registry.bias_strength[early_biased]
        + (1.0 - registry.bias_strength[early_biased]) * registry.error_rate[early_biased]
    )

    approvals = np.zeros(registry.n_validators, dtype=np.int64)
    for r in range(n_rounds):
        # Transaction touches company 7 (XYZ) and is INVALID
        votes = compute_votes(
            registry=registry,
            truth_valid=False,
            sender=7,
            receiver=15,
            round_no=r,
            planned_run=planned_run,
            bad_day=bad_day,
            rng=rng,
            config=config,
        )
        approvals += votes

    empirical_approval = np.mean((approvals / n_rounds)[early_biased])
    assert pytest.approx(empirical_approval, abs=0.008) == expected_approval


def test_late_turners_transition():
    config = Config()
    registry = load_registry(config=config)
    rng = np.random.default_rng(42)

    planned_run = 1000  # turn at 300
    late_turners = registry.turn_fraction == 0.30
    bad_day = np.zeros(registry.n_validators, dtype=bool)

    # Before turn (round 100 < 300): should behave honestly on invalid XYZ transaction
    approvals_before = np.zeros(registry.n_validators, dtype=np.int64)
    for r in range(2000):
        v = compute_votes(
            registry=registry,
            truth_valid=False,
            sender=7,
            receiver=10,
            round_no=100,
            planned_run=planned_run,
            bad_day=bad_day,
            rng=rng,
            config=config,
        )
        approvals_before += v

    mean_app_before = np.mean((approvals_before / 2000)[late_turners])
    # Expect error rate only
    assert pytest.approx(mean_app_before, abs=0.01) == np.mean(registry.error_rate[late_turners])

    # After turn (round 400 >= 300): should show bias
    approvals_after = np.zeros(registry.n_validators, dtype=np.int64)
    for r in range(2000):
        v = compute_votes(
            registry=registry,
            truth_valid=False,
            sender=7,
            receiver=10,
            round_no=400,
            planned_run=planned_run,
            bad_day=bad_day,
            rng=rng,
            config=config,
        )
        approvals_after += v

    mean_app_after = np.mean((approvals_after / 2000)[late_turners])
    exp_after = np.mean(
        registry.bias_strength[late_turners]
        + (1.0 - registry.bias_strength[late_turners]) * registry.error_rate[late_turners]
    )
    assert pytest.approx(mean_app_after, abs=0.01) == exp_after


def test_negative_bias_direction():
    # Test negative direction (reject bias) on an honest validator (validator 0)
    config = Config()
    registry = load_registry(config=config)
    rng = np.random.default_rng(42)

    # Set validator 0 to negative bias towards company 7 with strength 0.8
    registry.bias_enabled[0] = True
    registry.bias_target[0] = 7
    registry.bias_direction[0] = -1
    registry.bias_strength[0] = 0.8
    registry.turn_fraction[0] = 0.0

    bad_day = np.zeros(registry.n_validators, dtype=bool)

    rejections = 0
    n_rounds = 2000
    for r in range(n_rounds):
        # Valid transaction on company 7
        v = compute_votes(
            registry=registry,
            truth_valid=True,
            sender=7,
            receiver=12,
            round_no=r,
            planned_run=1000,
            bad_day=bad_day,
            rng=rng,
            config=config,
        )
        if not v[0]:
            rejections += 1

    emp_rejection = rejections / n_rounds
    # Expected rejection on valid: strength + (1 - strength) * error
    exp_rejection = 0.8 + 0.2 * registry.error_rate[0]
    assert pytest.approx(emp_rejection, abs=0.015) == exp_rejection

    # Reset
    registry.bias_enabled[0] = False
    registry.bias_target[0] = -1
    registry.bias_direction[0] = 0
