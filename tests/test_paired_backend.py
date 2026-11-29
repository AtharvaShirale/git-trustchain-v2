"""Tests for Paired Comparison Symmetry, Exports, and Backend Routes/Privacy (T-P, T-E)."""

from __future__ import annotations

import time
import pytest

from trustchain.config import BankConfig, V2Config
from trustchain.experiments import PairedSeedResult, run_paired_seed, summarize_paired_results
from trustchain.exports import export_trust_scores_csv
from trustchain.legacy.check_scores_v1 import validate_scores_file
from trustchain.bank import ExogenousDemandGenerator
from trustchain.simulation import SlotSimulatorV2
from trustchain.validators import load_world_registry
from backend.main import (
    ScenarioUpdateRequest,
    SpeedUpdateRequest,
    StartSessionRequest,
    get_analytics,
    get_manager,
    get_session_snapshot,
    health,
    list_transactions,
    list_validators,
    pause_session,
    public_config,
    reset_session,
    step_session,
    transaction_detail,
    update_scenario,
    update_speed,
    validator_detail,
)


def test_tp1_paired_warmup_identity_and_shared_streams():
    """During warmup windows (0..11), Traditional PoS and TrustChain execute identically."""
    cfg = V2Config(arrival_rate_per_sec=7.5, max_tx_age_slots=60)
    b_cfg = BankConfig()
    reg = load_world_registry(config=cfg)
    pub = reg.to_public()
    reqs = ExogenousDemandGenerator(seed=909, bank_config=b_cfg, sim_config=cfg).generate_requests(15_000)

    trad = SlotSimulatorV2(reg, pub, reqs, policy="traditional", seed=909, scorer_mode="stake_only", config=cfg, bank_config=b_cfg).run_all()
    tc = SlotSimulatorV2(reg, pub, reqs, policy="trustchain", seed=909, scorer_mode="no_ml", config=cfg, bank_config=b_cfg).run_all()

    warmup_slots = [i for i, s in enumerate(tc.slot_records) if s.is_warmup]
    assert len(warmup_slots) >= 100
    for idx in warmup_slots:
        st = trad.slot_records[idx]
        sc = tc.slot_records[idx]
        assert st.proposer_id == sc.proposer_id
        assert st.block_tx_count == sc.block_tx_count
        assert st.committed_count == sc.committed_count
        assert sc.trust_version == 0


def test_tp2_paired_runner_metrics_and_exports(tmp_path):
    res: PairedSeedResult = run_paired_seed(
        seed=912,
        scenario="baseline",
        n_requests=14_000,
        variant="no_ml",
        include_hidden_eval=False,
    )
    assert isinstance(res, PairedSeedResult)
    # Public mode with include_hidden_eval=False must NOT emit hidden Bad-200 / Bad-240 metrics
    assert "m1_bad200_proposed_rate" not in res.trustchain_metrics
    assert "m2_bad200_selection_prob_final" not in res.trustchain_metrics

    summary = summarize_paired_results([res])
    assert not summary.empty and "paired_diff_mean" in summary.columns

    # Compatibility contract check on trust_scores.csv
    scores_csv = tmp_path / "trust_scores.csv"
    export_trust_scores_csv(res.trustchain_run, scores_csv)
    assert validate_scores_file(scores_csv, expected_rows_per_window=1000)


def test_te1_backend_routes_state_machine_and_public_privacy():
    """Verify FastAPI route handlers, mempool/validator APIs, and strict ground-truth isolation."""
    mgr = get_manager()
    try:
        h = health()
        assert h.status == "ok"

        c = public_config()
        assert c.warmup_windows == 12
        assert abs(c.trust_floor - 0.05) < 1e-9

        r_reset = reset_session(StartSessionRequest(scenario="baseline", seed=2026))
        assert r_reset.status == "ready"
        assert r_reset.current_slot == 0
        sess_id = r_reset.session_id

        r_step = step_session()
        assert r_step.session_id == sess_id
        assert r_step.current_slot == 1
        assert r_step.status == "paused"

        # Slot 1 executes at t = 12,000ms after first Poisson arrivals enter mempool
        r_step2 = step_session()
        assert r_step2.current_slot == 2

        snap = get_session_snapshot()
        assert snap["current_slot"] == 2
        assert snap["latest_slot"] is not None

        # Validators endpoint exposes public columns ONLY (zero sealed/Excel truth)
        v_json = list_validators(system="trustchain", search="", region=None, sort_by="proposer_weight", descending=True, page=1, page_size=25)
        assert v_json["total"] == 1000
        forbidden_fields = {
            "behavior_type",
            "is_bad_200",
            "is_bad_240",
            "bias_enabled",
            "bias_target",
            "bias_strength",
            "turn_fraction",
            "error_rate",
        }
        for item in v_json["items"]:
            assert not (forbidden_fields & set(item.keys()))

        v_det = validator_detail(validator_id=7, system="trustchain")
        assert not (forbidden_fields & set(v_det.keys()))

        # Transactions endpoint surfaces included AND waiting queue requests
        txs_all = list_transactions(system="trustchain", status="all", search="", page=1, page_size=20)
        assert txs_all["total"] > 0
        if txs_all["items"]:
            first_id = txs_all["items"][0]["tx_id"]
            tx_det = transaction_detail(tx_id=first_id, system="trustchain")
            assert tx_det["tx_id"] == first_id

        r_speed = update_speed(SpeedUpdateRequest(speed=5.0))
        assert r_speed.speed == 5.0

        r_scen = update_scenario(ScenarioUpdateRequest(scenario="bad_rich", seed=2027))
        assert r_scen.scenario == "bad_rich"
        assert r_scen.session_id != sess_id

        # Non-blocking background worker advances simulation without stalling caller
        mgr.start(scenario="baseline", seed=2028)
        deadline = time.time() + 12.0
        while time.time() < deadline and mgr._current_slot() < 3:
            time.sleep(0.2)
        assert mgr._current_slot() >= 1
        pause_session()

        _ = get_analytics()
    finally:
        mgr.pause()
        mgr._stop_worker()
