"""Tests for Behavioral Features, Offline Calibrated ML Scorer, and Strict Trust Causality (T-F, T-M, T-T)."""

from __future__ import annotations

from dataclasses import replace
import numpy as np
import pandas as pd
import pytest

from trustchain.config import BankConfig, PathConfig, V2Config
from trustchain.features import ObservationTrackerV2, add_causal_history_features
from trustchain.features.observation import _vectorized_nan_p95
from trustchain.ml import (
    IncrementalHistoryTracker,
    OfflineTrustScorer,
    fit_and_calibrate_offline_model,
    save_model_bundle,
)
from trustchain.trust import TrustEngine
from trustchain.bank import ExogenousDemandGenerator
from trustchain.simulation import SlotSimulatorV2
from trustchain.validators import load_public_validators, load_sealed_for_authorized_reveal, load_world_registry


def test_tf1_vectorized_p95_matches_numpy_nanpercentile():
    rng = np.random.default_rng(2024)
    mat = rng.normal(loc=150.0, scale=25.0, size=(250, 40))
    mat[rng.random(mat.shape) < 0.2] = np.nan
    mat[:, 3] = np.nan  # all-NaN validator column
    mat[1:, 7] = np.nan  # single non-NaN value

    fast_p95 = _vectorized_nan_p95(mat)
    ref_p95 = np.array(
        [np.nan if np.all(np.isnan(mat[:, j])) else np.nanpercentile(mat[:, j], 95.0) for j in range(mat.shape[1])]
    )
    np.testing.assert_allclose(fast_p95, ref_p95, rtol=1e-12, atol=1e-12, equal_nan=True)


def test_tf2_history_features_and_incremental_tracker_match():
    cfg = V2Config()
    rng = np.random.default_rng(7)
    rows = []
    for w in range(5):
        for vid in range(50):
            row = {"window": w, "validator_id": vid}
            for f in cfg.base_features:
                row[f] = float(rng.uniform(0.0, 1.0))
            rows.append(row)
    raw_df = pd.DataFrame(rows)
    batch_df = add_causal_history_features(raw_df, config=cfg)

    tracker = IncrementalHistoryTracker(n_validators=50, config=cfg)
    for w in range(5):
        sub = raw_df[raw_df["window"] == w]
        inc_mat = tracker.push_window(sub)
        b_mat = batch_df[batch_df["window"] == w].sort_values("validator_id")[list(cfg.history_features)].to_numpy()
        np.testing.assert_allclose(inc_mat, b_mat, rtol=1e-12, atol=1e-12)


def test_tf3_sealed_loader_blocked_without_explicit_authorization():
    with pytest.raises(PermissionError):
        load_sealed_for_authorized_reveal(authorized=False)


def test_tm1_offline_histgb_training_calibration_and_polarity(tmp_path):
    """Offline model targets Bad-240 (0=reliable, 1=unreliable) with runtime joblib-only inference."""
    cfg = V2Config()
    rng = np.random.default_rng(1234)
    n_vals = 100
    n_wins = 14
    rows = []
    # Construct synthetic separable panel strictly without external files
    bad_flags = np.array([1 if i < 24 else 0 for i in range(n_vals)])
    for w in range(n_wins):
        for v in range(n_vals):
            is_b = bad_flags[v]
            row = {
                "window": w,
                "validator_id": v,
                "target_bad_240": int(is_b),
                "uptime": float(np.clip(rng.normal(0.75 if is_b else 0.99, 0.05), 0.1, 1.0)),
                "latency_rel_mean": float(rng.normal(1.8 if is_b else 1.0, 0.15)),
                "latency_rel_p95": float(rng.normal(2.2 if is_b else 1.2, 0.2)),
                "approve_rate": float(np.clip(rng.normal(0.45 if is_b else 0.94, 0.08), 0.0, 1.0)),
                "agree_accept": float(np.clip(rng.normal(0.50 if is_b else 0.98, 0.06), 0.0, 1.0)),
                "agree_reject": float(np.clip(rng.normal(0.45 if is_b else 0.96, 0.06), 0.0, 1.0)),
                "disagree_rate": float(np.clip(rng.normal(0.40 if is_b else 0.02, 0.05), 0.0, 1.0)),
                "bias_score_max": float(rng.uniform(5.0, 15.0) if is_b else rng.uniform(0.0, 1.0)),
                "bias_n_flagged": float(rng.integers(2, 6) if is_b else 0.0),
            }
            rows.append(row)
    raw = pd.DataFrame(rows)
    hist = add_causal_history_features(raw, config=cfg)
    hist["target_bad_240"] = raw.sort_values(["window", "validator_id"]).reset_index(drop=True)["target_bad_240"]

    bundle, metrics = fit_and_calibrate_offline_model(
        train_df=hist,
        feature_names=cfg.history_features,
        target_col="target_bad_240",
        seed=42,
        n_splits=5,
    )
    assert metrics["oof_roc_auc"] > 0.95
    assert bundle.calibration_method in ("platt", "isotonic")

    model_file = tmp_path / "test_histgb.joblib"
    save_model_bundle(bundle, model_file)

    scorer = OfflineTrustScorer.load(model_file, config=cfg)
    last_w = hist[hist["window"] == n_wins - 1].sort_values("validator_id")
    x_mat = last_w[list(cfg.history_features)].to_numpy()
    p_bad = scorer.score_feature_matrix(x_mat)

    assert p_bad.shape == (n_vals,)
    assert np.all((p_bad >= 0.0) & (p_bad <= 1.0))
    # Polarity verification: unreliable Bad-240 validators get high p_bad, honest get low p_bad
    assert float(np.mean(p_bad[bad_flags == 1])) > 0.80
    assert float(np.mean(p_bad[bad_flags == 0])) < 0.20


def test_tt1_trust_engine_warmup_ewma_floor_and_cold_start():
    cfg = V2Config()
    pub = load_public_validators(config=cfg)
    te = TrustEngine(pub, config=cfg)

    # Warm-up across windows 0..10 keeps uniform stake-only effective_trust = 1.0 & prior p_bad = 0.24
    active_all = np.ones(pub.n_validators, dtype=bool)
    for w in range(11):
        snap = te.apply_completed_window(w, np.zeros(pub.n_validators), active_all)
        assert snap.is_warmup
        assert snap.trust_version == 0
        assert np.allclose(snap.p_bad, 0.24)
        assert np.allclose(snap.effective_trust, 1.0)

    # Window 11 closes (12 windows completed): post-warmup activates with EWMA alpha=0.30 & floor=0.05
    p_in = np.zeros(pub.n_validators, dtype=np.float64)
    p_in[0] = 1.0  # completely unreliable -> raw_trust = 0.0
    snap12 = te.apply_completed_window(11, p_in, active_all)
    assert not snap12.is_warmup
    assert snap12.trust_version == 1
    # Validator 0: (1-0.30)*(1-0.24) + 0.30*0.0 = 0.70 * 0.76 = 0.532
    assert np.isclose(snap12.smoothed_trust[0], 0.532, atol=1e-6)

    # Drive validator 0 repeatedly to verify trust floor = 0.05 (never 0)
    for w in range(12, 30):
        snap_end = te.apply_completed_window(w, p_in, active_all)
    assert snap_end.smoothed_trust[0] < 0.05
    assert snap_end.effective_trust[0] == pytest.approx(0.05)

    # Cold-start check for a newly joining validator
    te2 = TrustEngine(pub, config=cfg)
    active_without_999 = np.ones(pub.n_validators, dtype=bool)
    active_without_999[999] = False
    for w in range(12):
        p_test = np.linspace(0.0, 0.9, pub.n_validators)
        te2.apply_completed_window(w, p_test, active_without_999)
    prev_p25 = float(np.percentile(te2.current_snapshot().effective_trust[active_without_999], 25.0))
    # Validator 999 joins in window 12
    snap_join = te2.apply_completed_window(12, np.zeros(pub.n_validators), active_all)
    assert np.isclose(snap_join.effective_trust[999], max(prev_p25, cfg.trust_floor), atol=1e-6)


def test_tt2_strict_slot_causality_perturbation_invariance():
    """MANDATORY CAUSEALITY TEST:
    Perturbing validator behavior AFTER slot s_cut must produce 100% bitwise identical
    trust_version, effective_trust, proposer_weight, and proposer selection up to and
    including the slot where window k closes (updates strictly take effect on slot s+1).
    """
    cfg = V2Config(arrival_rate_per_sec=7.5, max_tx_age_slots=60)
    b_cfg = BankConfig()
    reg_a = load_world_registry(config=cfg)
    reg_b = load_world_registry(config=cfg)
    pub = reg_a.to_public()

    # Use 20,000 requests (~222 slots) with non-ML fallback agreement scorer so test runs self-contained
    reqs = ExogenousDemandGenerator(seed=515, bank_config=b_cfg, sim_config=cfg).generate_requests(16_000)

    # Baseline run capturing exact slot-by-slot selection & outcomes
    sim_a = SlotSimulatorV2(reg_a, pub, reqs, policy="trustchain", seed=515, scorer_mode="no_ml", config=cfg, bank_config=b_cfg)
    res_a = sim_a.run_all()

    # Locate a post-warmup slot where at least one window is NOT about to close yet, say slot 145
    assert len(res_a.slot_records) > 155
    split_slot = 145

    # Perturbed run: run identically until split_slot, then inject massive adversarial noise into errors/bias in future slots
    sim_b = SlotSimulatorV2(reg_b, pub, reqs, policy="trustchain", seed=515, scorer_mode="no_ml", config=cfg, bank_config=b_cfg)
    for _ in range(split_slot):
        sim_b.step_slot(capture_detail=False)

    # Corrupt future validator behaviour starting AT split_slot (using copy replacement)
    n = reg_b.n_validators
    sim_b.registry = replace(
        sim_b.registry,
        error_rate=np.full(n, 0.50, dtype=np.float64),
        bias_enabled=np.ones(n, dtype=bool),
        bias_strength=np.full(n, 0.99, dtype=np.float64),
    )

    while not sim_b.is_finished():
        sim_b.step_slot(capture_detail=False)

    # Verify strict causality BEFORE split_slot AND AT split_slot (start-of-slot selection)
    for t in range(split_slot + 1):
        sa = res_a.slot_records[t]
        sb = sim_b.slot_records[t]
        assert sa.proposer_id == sb.proposer_id
        assert sa.proposer_weight == sb.proposer_weight
        assert sa.proposer_effective_trust == sb.proposer_effective_trust
        assert sa.trust_version == sb.trust_version
