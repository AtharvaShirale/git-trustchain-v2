"""Focused regression for the real paired adaptive payment lifecycle."""
import json
import os
from pathlib import Path
from time import perf_counter

import numpy as np

from backend.session_manager import SimulationSessionManager
from scripts.final_account_ml_check import working_set
from trustchain.trust import compute_proposer_weights


def test_sequential_new_account_payments_apply_adaptive_trust_causally():
    manager = SimulationSessionManager(adaptive_payments=True)
    manager.reset(seed=61031)
    sid = manager.set_lab_mode("individual")["session_id"]
    tc, trad = manager._tc_sim, manager._trad_sim
    assert manager.get_lab_state()["inference_schedule"]["kind"] == "payment_adaptive"

    def advance(target, condition, limit):
        manager._run_target = target
        try:
            for _ in range(limit):
                if condition():
                    break
                manager._execute_one_paired_slot(capture_detail=False)
        finally:
            manager._run_target = None
        assert condition()

    advance(("prepare", 0), lambda: tc.trust_engine.trust_version == 1, 260)
    assert tc._total_attempts >= tc.config.warmup_windows * tc.config.window_size
    initial = tc.live_trust_snapshot()
    with_model = np.flatnonzero(~initial.is_prior)
    assert with_model.size
    start_memory = working_set()
    scheduled = tc._arrived_count
    a, b = [manager.create_manual_account(sid, f"live-adaptive-check-{i}") for i in (1, 2)]
    for sim in (trad, tc):
        assert sim.ledger.accounts[a].balance_minor == sim.ledger.accounts[b].balance_minor == 0

    inference_cost = []
    preparation_cost = []
    raw_score = tc.scorer.score_feature_matrix
    raw_evaluate = tc.payment_adaptive.evaluate
    def score(matrix):
        start = perf_counter()
        result = raw_score(matrix)
        inference_cost.append((perf_counter() - start) * 1000)
        assert matrix.shape == (1000, 27)
        return result
    def measure(*args):
        start = perf_counter()
        result = raw_evaluate(*args)
        preparation_cost.append((perf_counter() - start) * 1000)
        return result
    tc.scorer.score_feature_matrix = score
    tc.payment_adaptive.evaluate = measure

    records = []
    previous_event = None
    for i, (sender, receiver, amount) in enumerate(
        ((0, 1, 10000), (0, a, 80000), (0, b, 40000), (a, b, 10000), (b, 1, 10000))
    ):
        previous = tc.live_trust_snapshot()
        key = f"adaptive-lifecycle-{i}"
        pid = manager.submit_payment(sid, key, sender, receiver, amount)
        advance(("payment", pid), lambda: all(manager._payment_resolved(sim, pid) for sim in (trad, tc)), 62)
        receipt = manager.get_payment(pid, sid)
        event = receipt["payment_inference"]
        assert event["status"] == "model" and event["scored_validators"] > 0
        current = tc.live_trust_snapshot()
        canonical = tc.trust_engine.current_snapshot()
        assert current.trust_version > previous.trust_version
        assert event["trust_version"] == receipt["trust_version_at_resolution"]
        assert event["applied_from_slot"] == tc._slot_idx
        assert tc._arrived_count == scheduled
        assert manager.submit_payment(sid, key, sender, receiver, amount) == pid
        assert manager.get_payment(pid, sid)["payment_inference"] == event
        assert tc.trust_engine.trust_version == current.trust_version
        assert len(tc.payment_adaptive.anchors) <= 2
        assert tc._total_attempts - tc.payment_adaptive.blocks[0].start <= 2 * tc.config.window_size + tc.config.max_block_size

        for side in receipt["sides"].values():
            assert side["status"] == "committed"
            attempt = side["attempts"][-1]
            assert attempt["before"]["sender"]["balance_minor"] - attempt["after"]["sender"]["balance_minor"] == amount + receipt["fee_minor"]
        attempt = receipt["sides"]["trustchain"]["attempts"][0]
        proposer = attempt["proposer_id"]
        if previous_event:
            assert attempt["trust_version"] == previous_event["trust_version"]
            assert attempt["slot"] >= previous_event["applied_from_slot"]
            active = tc.public_table.join_window <= attempt["slot"] * tc.config.txs_per_slot_equiv // tc.config.window_size
            _, probability = compute_proposer_weights(tc.public_table, previous.effective_trust, active, "trustchain")
            assert np.isclose(probability.sum(), 1)
            assert np.isclose(attempt["proposer_probability"], probability[proposer])
        mode, coverage = tc.payment_adaptive.status
        fallback = (mode == "canonical_low_coverage") | (mode == "canonical_prior")
        np.testing.assert_array_equal(current.effective_trust[fallback], canonical.effective_trust[fallback])
        validator = int(np.flatnonzero(mode == "model")[0])
        evidence = manager.get_validator_detail(validator)
        assert evidence["trust_version"] == current.trust_version
        assert evidence["trust_history"][-1]["payment_id"] == pid
        assert evidence["payment_inference"]["on_time_attempts"] == coverage[validator]
        records.append({"payment": pid, "event": event, "next_draw_carries_version": attempt["trust_version"],
                        "proposer": proposer, "validator": validator,
                        "prior_p_bad": float(previous.p_bad[validator]), "p_bad": float(current.p_bad[validator]),
                        "prior_effective_trust": float(previous.effective_trust[validator]),
                        "effective_trust": float(current.effective_trust[validator]), "statuses":
                        {name: side["status"] for name, side in receipt["sides"].items()}})
        previous_event = event

    for sim in (trad, tc):
        assert sim.observer._win_N[:, a].sum() > 0 and sim.observer._win_N[:, b].sum() > 0
        assert sim.ledger.verify_conservation() == (True, 0)
    active = np.ones(1000, dtype=bool)
    before_no_evidence = tc.live_trust_snapshot()
    assert raw_evaluate(tc.trust_engine.current_snapshot(), active, tc.observer.c, False)["status"] == "no_payment_votes"
    assert tc.live_trust_snapshot() is before_no_evidence
    end_memory = working_set()

    def failing_inference(*_args):
        raise TypeError("Injected scorer failure")

    tc.payment_adaptive.evaluate = failing_inference
    failed_id = manager.submit_payment(sid, "adaption-failure-retry", 0, 1, 10000)
    advance(("payment", failed_id), lambda: all(manager._payment_resolved(sim, failed_id) for sim in (trad, tc)), 62)
    failed = manager.get_payment(failed_id, sid)
    assert failed["payment_inference"] == {"status": "unavailable"}
    assert failed["trust_version_at_resolution"] == before_no_evidence.trust_version
    assert tc.live_trust_snapshot() is before_no_evidence
    assert all(side["status"] == "committed" for side in failed["sides"].values())
    assert manager.submit_payment(sid, "adaption-failure-retry", 0, 1, 10000) == failed_id
    assert all(sim.ledger.verify_conservation() == (True, 0) for sim in (trad, tc))
    tc.payment_adaptive.evaluate = measure

    scheduled = tc._arrived_count
    mode = manager.set_lab_mode("continuous")
    assert mode["inference_schedule"]["kind"] == "fixed_non_overlapping"
    np.testing.assert_array_equal(tc.live_trust_snapshot().effective_trust, tc.trust_engine.effective_trust)
    for _ in range(3):
        manager._execute_one_paired_slot(capture_detail=False)
    assert tc._arrived_count > scheduled
    before_return = tc.live_trust_snapshot()
    assert manager.set_lab_mode("individual")["session_id"] == sid
    assert tc.payment_adaptive.snapshot is None
    np.testing.assert_array_equal(tc.live_trust_snapshot().effective_trust, before_return.effective_trust)
    advance(("trust", before_return.trust_version),
            lambda: tc.trust_engine.trust_version > before_return.trust_version, 85)
    assert tc.apply_payment_trust(failed_id) == {"status": "canonical_boundary"}
    manager.end_lab(sid)
    assert manager._tc_sim.payment_adaptive is None
    assert manager.get_lab_state()["inference_schedule"]["kind"] == "fixed_non_overlapping"

    if os.getenv("TRUSTCHAIN_WRITE_ADAPTIVE_EVIDENCE") == "1":
        out = Path(os.getenv("TRUSTCHAIN_ADAPTIVE_EVIDENCE_PATH", "outputs/final-backend/payment-adaptive-live.json"))
        out.write_text(json.dumps({"payments": records, "scorer_ms": inference_cost,
                                   "adaptive_total_ms": preparation_cost,
                                   "memory_prepared": start_memory, "memory_after_payments": end_memory,
                                   "conserved": True, "continuous_and_automatic_canonical": True,
                                   "inference_failure_preserved_settlement": True,
                                   "canonical_boundary_precedence": True}, indent=2),
                       encoding="utf-8")


def test_company_only_prefix_preserves_the_next_rolling_features():
    from trustchain.features import ObservationTrackerV2

    first = ObservationTrackerV2(5)
    second = ObservationTrackerV2(5)
    rng = np.random.default_rng(1216)

    def observations(size):
        return {
            "slot_idx": 31, "votes_matrix": rng.integers(0, 2, (5, size)).astype(bool),
            "bundle_reply_ms": np.arange(5, dtype=float) + 25,
            "on_time_mask": np.array([True, False, True, False, True]),
            "active_mask": np.array([True, True, True, False, True]),
            "outcomes": rng.integers(-1, 2, size),
            "senders": rng.integers(0, 100, size), "receivers": rng.integers(0, 100, size),
            "validator_ids": np.arange(5),
        }

    prefix, rolling = observations(127), observations(1000)
    first.record_block_attempts(**prefix)
    second.record_block_attempts(**prefix, exposure_only=True)
    for observer in (first, second):
        observer.promote_partial_company_exposures()
    previous = first.record_block_attempts(**rolling)[0]
    optimized = second.record_block_attempts(**rolling)[0]
    np.testing.assert_array_equal(optimized.df.to_numpy(), previous.df.to_numpy())
    np.testing.assert_array_equal(optimized.votes_cast, previous.votes_cast)
