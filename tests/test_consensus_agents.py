"""Tests for Raw-Stake Consensus Engine (Rule #1), Deadline & Proposer Agents (T-C1..T-C3)."""

from __future__ import annotations

import numpy as np
from types import SimpleNamespace

from trustchain.config import BankConfig, V2Config
from trustchain.consensus import evaluate_block_consensus
from trustchain.bank import ExogenousDemandGenerator, Ledger, Mempool
from trustchain.trust import select_proposer
from trustchain.validators import load_world_registry
from trustchain.validators.agents import build_proposed_block, compute_block_votes


def test_rejection_is_possible_below_acceptance_quorum():
    config = V2Config()
    flags = np.ones(3, dtype=bool)
    registry = SimpleNamespace(config=config, stake_int=np.array([34, 16, 50]), validator_id=np.arange(3))
    result = evaluate_block_consensus(
        registry, np.array([[False, True], [True, True], [True, False]]),
        np.array([125., 200., 850.]), flags, flags, 650.,
    )
    rejection, undecided = result.tx_results
    assert (rejection.outcome, rejection.decision_ms, rejection.deciding_validator_id) == (0, 125., 0)
    assert (undecided.outcome, undecided.decision_ms) == (-1, 650.)


def test_exact_one_third_no_is_not_rejection():
    flags = np.ones(2, dtype=bool)
    registry = SimpleNamespace(config=V2Config(), stake_int=np.array([1, 2]), validator_id=np.arange(2))
    result = evaluate_block_consensus(registry, np.array([[False], [True]]), np.array([100., 900.]), flags, flags, 650.)
    assert result.tx_results[0].outcome == -1
    assert result.tx_results[0].no_stake_int == 1


def test_timeline_selection_preserves_consensus_results():
    flags = np.ones(2, dtype=bool)
    registry = SimpleNamespace(config=V2Config(), stake_int=np.array([1, 2]), validator_id=np.arange(2))
    args = (registry, np.array([[True, False], [True, False]]), np.array([100., 200.]), flags, flags, 650.)
    all_timelines = evaluate_block_consensus(*args, include_timelines=True)
    first_only = evaluate_block_consensus(*args, include_timelines=True, timeline_indices=(0,))
    assert all(tx.timeline is not None for tx in all_timelines.tx_results)
    assert first_only.tx_results[0].timeline == all_timelines.tx_results[0].timeline
    assert first_only.tx_results[1].timeline is None
    assert [tx.outcome for tx in first_only.tx_results] == [tx.outcome for tx in all_timelines.tx_results]


def test_tc1_exact_two_thirds_raw_stake_boundaries():
    cfg = V2Config(voting_deadline_ms=650.0)
    reg = load_world_registry(config=cfg)
    active = np.ones(reg.n_validators, dtype=bool)
    online = np.ones(reg.n_validators, dtype=bool)

    S = reg.total_stake_int
    # Sort validators by stake_int ascending so we can craft exact threshold cuts
    order = np.argsort(reg.validator_id)
    cum = np.cumsum(reg.stake_int[order])
    cutoff_yes = int(np.searchsorted(cum, (2 * S + 2) // 3))  # 3*yes >= 2*S

    # Reply schedule: yes voters arrive at 100ms, no voters arrive at 200ms
    reply_ms = np.full(reg.n_validators, 200.0, dtype=np.float64)
    yes_ids = order[: cutoff_yes + 1]
    reply_ms[yes_ids] = 100.0

    votes = np.zeros((reg.n_validators, 2), dtype=bool)
    votes[yes_ids, 0] = True
    # Below 2/3 yes, NO votes arrive early and reach > 1/3 at tx 1
    votes[order[cutoff_yes + 1 :], 1] = False
    votes[yes_ids[:-1], 1] = True
    reply_ms2 = np.full(reg.n_validators, 100.0, dtype=np.float64)

    res = evaluate_block_consensus(
        registry=reg,
        votes_matrix=votes,
        bundle_reply_ms=reply_ms,
        online=online,
        active=active,
        deadline_ms=650.0,
        config=cfg,
        include_timelines=True,
    )
    assert res.tx_results[0].outcome == 1
    assert 3 * res.tx_results[0].yes_stake_int >= 2 * S

    # Verify early rejection when 3 * no > S even without waiting for late YES votes
    votes_rej = np.zeros((reg.n_validators, 1), dtype=bool)
    no_cut = int(np.searchsorted(cum, (S // 3) + 1))
    early_no = order[: no_cut + 1]
    votes_rej[:, 0] = True
    votes_rej[early_no, 0] = False
    r_rej = np.full(reg.n_validators, 400.0, dtype=np.float64)
    r_rej[early_no] = 120.0
    res_rej = evaluate_block_consensus(
        registry=reg,
        votes_matrix=votes_rej,
        bundle_reply_ms=r_rej,
        online=online,
        active=active,
        deadline_ms=650.0,
        config=cfg,
    )
    assert res_rej.tx_results[0].outcome == 0
    assert 3 * res_rej.tx_results[0].no_stake_int > S


def test_tc2_deadline_timeout_produces_undecided():
    cfg = V2Config(voting_deadline_ms=100.0)
    reg = load_world_registry(config=cfg)
    active = np.ones(reg.n_validators, dtype=bool)
    online = np.ones(reg.n_validators, dtype=bool)

    # All validators arrive after deadline D=100ms -> insufficient on-time stake -> UNDECIDED (-1)
    votes = np.ones((reg.n_validators, 2), dtype=bool)
    reply_ms = np.full(reg.n_validators, 250.0, dtype=np.float64)
    res = evaluate_block_consensus(
        registry=reg,
        votes_matrix=votes,
        bundle_reply_ms=reply_ms,
        online=online,
        active=active,
        deadline_ms=100.0,
        config=cfg,
    )
    assert all(r.outcome == -1 and r.decision_ms == 100.0 for r in res.tx_results)


def test_tc3_rule1_trust_never_weights_consensus_votes():
    """Arbitrary effective_trust values alter proposer lottery ONLY, never vote tallying."""
    cfg = V2Config(voting_deadline_ms=650.0)
    reg = load_world_registry(config=cfg)
    pub = reg.to_public()
    rng = np.random.default_rng(77)

    active = np.ones(reg.n_validators, dtype=bool)
    online = np.ones(reg.n_validators, dtype=bool)
    votes = rng.random((reg.n_validators, 5)) < 0.85
    reply_ms = rng.uniform(50.0, 220.0, size=reg.n_validators)

    snap_raw = reg.stake_int.copy()
    res_before = evaluate_block_consensus(
        reg, votes, reply_ms, online, active, cfg.voting_deadline_ms, cfg, expected_raw_stake_int=snap_raw
    )
    # Skewed trust changes proposer selection weights
    extreme_trust = np.where(reg.is_bad_200, 0.05, 1.0)
    sel_trad = select_proposer(0, pub, np.ones(reg.n_validators), active, "traditional", 0.90, 1)
    sel_tc = select_proposer(0, pub, extreme_trust, active, "trustchain", 0.90, 1)
    assert sel_trad.all_weights[reg.is_bad_200].sum() > sel_tc.all_weights[reg.is_bad_200].sum()

    # Consensus votes remain identical to raw stake
    res_after = evaluate_block_consensus(
        reg, votes, reply_ms, online, active, cfg.voting_deadline_ms, cfg, expected_raw_stake_int=snap_raw
    )
    for r1, r2 in zip(res_before.tx_results, res_after.tx_results):
        assert r1.outcome == r2.outcome
        assert r1.yes_stake_int == r2.yes_stake_int
        assert r1.decision_ms == r2.decision_ms


def test_tc4_proposer_behaviors_and_block_construction():
    cfg = V2Config()
    b_cfg = BankConfig()
    reg = load_world_registry(config=cfg)
    ledger = Ledger(b_cfg)
    mp = Mempool(b_cfg, cfg)
    reqs = ExogenousDemandGenerator(seed=12, bank_config=b_cfg, sim_config=cfg).generate_requests(250)
    for r in reqs:
        mp.admit_request(r, ledger, current_slot=0)

    rng = np.random.default_rng(12)
    no_id = int(np.where(reg.is_always_no)[0][0])
    yes_id = int(np.where(reg.is_always_yes)[0][0])
    slow_id = int(np.where(reg.is_honest_unreliable_slow)[0][0])
    honest_id = int(np.where(reg.is_honest)[0][0])

    # Offline proposer misses slot
    b_off = build_proposed_block(honest_id, False, reg, mp, ledger, rng, 0.1, cfg)
    assert b_off.proposer_status == "missed_offline" and len(b_off.txs) == 0

    # Always-NO proposer produces empty block
    b_no = build_proposed_block(no_id, True, reg, mp, ledger, rng, 0.1, cfg)
    assert b_no.proposer_status == "empty_always_no" and len(b_no.txs) == 0

    # Always-YES builds up to B=100 without filtering invalids; slow builds slower than normal
    b_slow = build_proposed_block(slow_id, True, reg, mp, ledger, rng, 0.1, cfg)
    assert b_slow.proposer_status == "built"
    assert b_slow.broadcast_offset_ms > cfg.normal_proposer_build_ms * 2.0

    # Always-YES votes YES on everything; Always-NO votes NO on everything
    bad_day = np.zeros(reg.n_validators, dtype=bool)
    votes, _, _ = compute_block_votes(reg, b_slow.txs[:5], ledger, bad_day, rng, 0.5, cfg)
    assert np.all(votes[yes_id, :] == True)  # noqa: E712
    assert np.all(votes[no_id, :] == False)  # noqa: E712
