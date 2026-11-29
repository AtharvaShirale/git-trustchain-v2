"""Unit tests for recorder.py (Step 8 of Implementation Plan)."""

import pytest
import numpy as np
import pandas as pd
from validators.config import Config
from validators.registry import load_registry
from validators.recorder import MetricsRecorder


def test_plain_recount_match():
    # Verify exact match between MetricsRecorder and slow manual recount on a small run
    config = Config()
    registry = load_registry(config=config)
    recorder = MetricsRecorder(registry, config)

    n_rounds = 50
    v0_votes = []
    v0_lats = []
    v0_outcomes = []
    round_medians = []

    rng = np.random.default_rng(123)

    for r in range(n_rounds):
        online = np.ones(registry.n_validators, dtype=bool)
        active = np.ones(registry.n_validators, dtype=bool)
        votes = rng.random(registry.n_validators) > 0.3
        latencies = rng.uniform(80.0, 150.0, size=registry.n_validators)
        outcome = 1 if (r % 4 != 0) else 0
        sender = (r * 3) % config.n_companies
        receiver = (sender + 7) % config.n_companies

        recorder.record_round(votes, latencies, online, active, outcome, sender, receiver)

        v0_votes.append(votes[0])
        v0_lats.append(latencies[0])
        v0_outcomes.append(outcome)
        round_medians.append(np.median(latencies))

    df = recorder.close_window(0)

    # Slow recount for validator 0
    exp_uptime = 1.0  # voted in all 50 rounds
    exp_rel_lats = [l / m for l, m in zip(v0_lats, round_medians)]
    exp_lat_mean = np.mean(exp_rel_lats)
    exp_lat_p95 = np.percentile(exp_rel_lats, 95)
    exp_approve_rate = np.mean(v0_votes)

    acc_indices = [i for i, out in enumerate(v0_outcomes) if out == 1]
    rej_indices = [i for i, out in enumerate(v0_outcomes) if out == 0]

    exp_agree_acc = np.mean([v0_votes[i] for i in acc_indices])
    exp_agree_rej = np.mean([not v0_votes[i] for i in rej_indices])
    exp_disagree_rate = np.mean([v0_votes[i] != v0_outcomes[i] for i in range(n_rounds)])

    row0 = df[df["validator_id"] == 0].iloc[0]

    assert pytest.approx(row0["uptime"]) == exp_uptime
    assert pytest.approx(row0["latency_rel_mean"]) == exp_lat_mean
    assert pytest.approx(row0["latency_rel_p95"]) == exp_lat_p95
    assert pytest.approx(row0["approve_rate"]) == exp_approve_rate
    assert pytest.approx(row0["agree_accept"]) == exp_agree_acc
    assert pytest.approx(row0["agree_reject"]) == exp_agree_rej
    assert pytest.approx(row0["disagree_rate"]) == exp_disagree_rate


def test_window_schema_and_column_order():
    config = Config()
    registry = load_registry(config=config)
    recorder = MetricsRecorder(registry, config)

    # 100 rounds
    for r in range(100):
        online = np.ones(registry.n_validators, dtype=bool)
        active = np.ones(registry.n_validators, dtype=bool)
        votes = np.ones(registry.n_validators, dtype=bool)
        latencies = np.full(registry.n_validators, 100.0)
        recorder.record_round(votes, latencies, online, active, 1, 0, 1)

    df = recorder.close_window(0)

    expected_cols = [
        "window",
        "validator_id",
        "uptime",
        "latency_rel_mean",
        "latency_rel_p95",
        "approve_rate",
        "agree_accept",
        "agree_reject",
        "disagree_rate",
        "bias_score_max",
        "bias_n_flagged",
    ]

    assert list(df.columns) == expected_cols
    assert len(df) == 1000
    assert not df.isnull().any().any()


def test_company_decay_rate_point_nine():
    config = Config()
    registry = load_registry(config=config)
    recorder = MetricsRecorder(registry, config)

    recorder.N[0, 5] = 100.0
    recorder.D[0, 5] = 40.0

    _ = recorder.close_window(0)

    # Decay must be exactly 0.9
    assert pytest.approx(recorder.N[0, 5]) == 90.0
    assert pytest.approx(recorder.D[0, 5]) == 36.0


def test_synthetic_bias_score_detection():
    # A synthetic validator that always disagrees on one company gets high score
    config = Config()
    registry = load_registry(config=config)
    recorder = MetricsRecorder(registry, config)

    # Give all validators baseline normal traffic on company 7:
    # Say N = 30, D = 1 (error rate ~3%)
    recorder.N[:, 7] = 30.0
    recorder.D[:, 7] = 1.0

    # Validator 50 disagrees on 28 out of 30 transactions for company 7
    recorder.D[50, 7] = 28.0

    df = recorder.close_window(0)
    v50_score = df.loc[df["validator_id"] == 50, "bias_score_max"].iloc[0]
    v0_score = df.loc[df["validator_id"] == 0, "bias_score_max"].iloc[0]

    # Validator 50 score should be extremely high (> 10.0, up to 50)
    assert v50_score > 10.0
    # Normal validator should have score 0
    assert v0_score == 0.0


def test_carry_forward_for_low_vote_validators():
    config = Config()
    registry = load_registry(config=config)
    recorder = MetricsRecorder(registry, config)

    # Window 0: validator 0 casts 100 votes with approve_rate = 0.8
    online = np.zeros(registry.n_validators, dtype=bool)
    online[0] = True
    active = np.ones(registry.n_validators, dtype=bool)

    for r in range(100):
        vote = np.zeros(registry.n_validators, dtype=bool)
        vote[0] = (r < 80)
        lats = np.full(registry.n_validators, 120.0)
        recorder.record_round(vote, lats, online, active, 1, 0, 1)

    df0 = recorder.close_window(0)
    v0_app0 = df0.loc[df0["validator_id"] == 0, "approve_rate"].iloc[0]
    assert pytest.approx(v0_app0) == 0.80

    # Window 1: validator 0 is online for only 5 rounds (< min_votes_window 20)
    for r in range(5):
        vote = np.zeros(registry.n_validators, dtype=bool)
        vote[0] = False
        lats = np.full(registry.n_validators, 120.0)
        recorder.record_round(vote, lats, online, active, 1, 0, 1)

    df1 = recorder.close_window(1)
    v0_app1 = df1.loc[df1["validator_id"] == 0, "approve_rate"].iloc[0]
    # Carried forward from window 0
    assert pytest.approx(v0_app1) == 0.80
    # But uptime is NOT carried forward: 5 / 5 = 1.0 (or 5/K)
    assert df1.loc[df1["validator_id"] == 0, "uptime"].iloc[0] == 1.0


def test_all_skipped_window_clean_output():
    # A window where every round is skipped must still produce clean output with 1000 rows
    config = Config()
    registry = load_registry(config=config)
    recorder = MetricsRecorder(registry, config)

    # Record 100 skipped rounds (outcome = -1)
    for _ in range(100):
        online = np.zeros(registry.n_validators, dtype=bool)
        active = np.ones(registry.n_validators, dtype=bool)
        votes = np.zeros(registry.n_validators, dtype=bool)
        lats = np.zeros(registry.n_validators, dtype=float)
        recorder.record_round(votes, lats, online, active, -1, 0, 1)

    df = recorder.close_window(0)
    assert len(df) == 1000
    assert not df.isnull().any().any()
    assert (df["uptime"] == 0.0).all()
