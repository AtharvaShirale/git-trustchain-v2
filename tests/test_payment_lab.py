from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from backend.session_manager import SimulationSessionManager


def execute_pair():
    mgr = SimulationSessionManager(n_requests=400)
    session = mgr.set_lab_mode("individual")["session_id"]
    payment_ids = []
    for index in range(2):
        key = f"payment-key-{index:016d}"
        payment = mgr.submit_payment(session, key, 1, 2, 10_000)
        assert mgr.submit_payment(session, key, 1, 2, 10_000) == payment
        with pytest.raises(ValueError, match="different payment"):
            mgr.submit_payment(session, key, 1, 3, 10_000)
        payment_ids.append(payment)
        for _ in range(61):
            mgr.step_forward()
            receipt = mgr.get_payment(payment)
            if all(side["resolved"] for side in receipt["sides"].values()):
                break
        for side, record in receipt["sides"].items():
            assert record["status"] == "committed"
            attempt = record["attempts"][-1]
            assert attempt["before"]["sender"]["nonce"] == index
            assert attempt["after"]["sender"]["nonce"] == index + 1
            assert attempt["before"]["sender"]["balance_minor"] - attempt["after"]["sender"]["balance_minor"] == 11_000
            assert attempt["after"]["receiver"]["balance_minor"] - attempt["before"]["receiver"]["balance_minor"] == 10_000
            assert record["finality_ms"] >= record["inclusion_delay_ms"]
            votes = mgr.get_payment_votes(payment, side, 0, 950)
            assert len(votes["items"]) == 50 and votes["total"] == 1000
    assert mgr._trad_sim.ledger is not mgr._tc_sim.ledger
    assert mgr._trad_sim.ledger.verify_conservation() == mgr._tc_sim.ledger.verify_conservation() == (True, 0)
    return mgr, payment_ids


def test_sequential_receipts_and_deterministic_replay():
    mgr, ids = execute_pair()
    again, again_ids = execute_pair()
    assert [mgr.get_payment(i) for i in ids] == [again.get_payment(i) for i in again_ids]
    assert mgr.get_validator_detail(7, "traditional")["trust_history"] == []


def test_mixed_admission_preserves_older_auto_arrivals_and_ledger_state():
    mgr, payment_ids = execute_pair()
    state = mgr.set_lab_mode("continuous")
    assert state["payment_ids"] == payment_ids
    payment = mgr.submit_payment(state["session_id"], "another-payment-key", 1, 3, 10_000)
    assert mgr._trad_sim._manual_queue[0] is mgr._tc_sim._manual_queue[0]
    for sim in (mgr._trad_sim, mgr._tc_sim):
        sim._admit_lab_requests(sim._slot_idx * sim.config.slot_duration_ms, automatic=True)
        queued = sim.mempool.waiting_requests()
        assert len(queued) > 1
        assert queued[-1].req_id == payment and queued[0].arrival_ms < queued[-1].arrival_ms
        assert sim.ledger.accounts[1].nonce == 2


def test_generation_serializes_steps_and_rejects_stale_submissions():
    mgr = SimulationSessionManager(n_requests=200)
    state = mgr.set_lab_mode("individual")
    with ThreadPoolExecutor(max_workers=2) as workers:
        slots = list(workers.map(lambda _: mgr.step_forward()["current_slot"], range(2)))
    assert sorted(slots) == [1, 2]
    mgr.reset()
    with pytest.raises(ValueError, match="different session"):
        mgr.submit_payment(state["session_id"], "stale-payment-key", 1, 2, 10_000)


def test_reset_waits_for_inflight_slot(monkeypatch):
    mgr = SimulationSessionManager(n_requests=200)
    old_session = mgr.set_lab_mode("individual")["session_id"]
    entered = Event()
    finish = Event()
    sim = mgr._trad_sim
    step = sim.step_slot

    def delayed_step(*args, **kwargs):
        entered.set()
        assert finish.wait(10)
        return step(*args, **kwargs)

    monkeypatch.setattr(sim, "step_slot", delayed_step)
    with ThreadPoolExecutor(max_workers=2) as workers:
        advancing = workers.submit(mgr.step_forward)
        assert entered.wait(10)
        resetting = workers.submit(mgr.reset)
        finish.set()
        assert advancing.result(10)["session_id"] == old_session
        assert resetting.result(10)["session_id"] != old_session
    assert mgr.get_lab_state()["slot"] == 0
    assert mgr._trad_sim is not sim

def test_account_history_and_insufficient_funds_preserve_both_ledgers():
    mgr = SimulationSessionManager(n_requests=200)
    session = mgr.set_lab_mode("individual")["session_id"]
    before_empty_slot = mgr.get_lab_state()
    mgr.step_forward()
    after_empty_slot = mgr.get_lab_state()
    assert (before_empty_slot["attempts"], before_empty_slot["trust_version"]) == (
        after_empty_slot["attempts"], after_empty_slot["trust_version"]
    )
    sims = (mgr._trad_sim, mgr._tc_sim)
    # Move funds within each fixture ledger so the supply stays conserved.
    for sim in sims:
        accounts = sim.ledger.accounts
        accounts[2].balance_minor += accounts[0].balance_minor
        accounts[0].balance_minor = 0
    before = mgr.get_lab_account(session, 0)
    payment = mgr.submit_payment(session, "insufficient-fixture-key", 0, 1, 10_000)
    assert mgr.get_lab_state()["pending_individual_payment"]
    assert mgr.get_lab_account(session, 0)["payments"][0]["statuses"] == {
        "traditional": "waiting", "trustchain": "waiting",
    }
    for _ in range(mgr.config.max_tx_age_slots + 1):
        mgr.step_forward()
        if not mgr.get_lab_state()["pending_individual_payment"]:
            break
    receipt = mgr.get_payment(payment, session)
    for side in receipt["sides"].values():
        assert side["resolved"] and side["status"] in {"expired", "rejected"}
        assert side["finality_ms"] is None
        assert all(attempt["block_validation"] == "insufficient_balance" for attempt in side["attempts"])
    assert receipt["trust_version_at_resolution"] == 0
    after = mgr.get_lab_account(session, 0)
    assert before["balances"] == after["balances"]
    assert after["payments"][0]["id"] == payment
    assert mgr.get_lab_account(session, 1)["payments"] == after["payments"]
    assert mgr.get_lab_account(session, 2)["payments"] == []
    assert all(sim.ledger.verify_conservation() == (True, 0) for sim in sims)
    mgr.reset()
    with pytest.raises(KeyError):
        mgr.get_lab_account(session, 0)

def test_continuous_runner_resolves_payment_with_scheduled_traffic():
    from time import monotonic, sleep

    mgr = SimulationSessionManager(n_requests=200)
    state = mgr.set_lab_mode("continuous")
    mgr.step_forward()  # At slot zero the first scheduled arrival has not happened.
    payment = mgr.submit_payment(state["session_id"], "continuous-payment-key", 1, 2, 10_000)
    try:
        mgr.run_lab(state["session_id"], "payment", payment)
        deadline = monotonic() + 15
        while monotonic() < deadline:
            receipt = mgr.get_payment(payment)
            if all(side["resolved"] for side in receipt["sides"].values()):
                break
            sleep(0.02)
        assert all(side["status"] == "committed" for side in receipt["sides"].values())
        state = mgr.get_lab_state()
        assert state["automatic_admitted"] > 0 and state["status"] == "paused"
        assert mgr.get_lab_account(state["session_id"], 1)["payments"][0]["id"] == payment
    finally:
        mgr._stop_worker()
