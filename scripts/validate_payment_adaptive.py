"""Independent low-coverage validation of the bounded live scoring mechanism."""
from dataclasses import replace
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from scripts.final_predictive_evaluation import (
    LANDMARKS, MARGINS, REQUEST_LIMIT, SLOT_LIMIT, TAPE_LIMIT, cohort, finished, json_safe, stats,
)
from trustchain.bank import CheckFailureReason, ExogenousDemandGenerator, ExogenousRequest
from trustchain.config import BankConfig, V2Config
from trustchain.ml.scorer import OfflineTrustScorer
from trustchain.simulation import SlotSimulatorV2
from trustchain.validators import load_world_registry

SEEDS = ((58121, 62417), (58139, 62429), (58153, 62447))


def independent_links(reg, seed):
    rng = np.random.default_rng(seed + 17459)
    eligible = (reg.join_window == 0) & (reg.turn_fraction == 0)
    reliable = np.flatnonzero(eligible & ~reg.is_bad_240)
    unreliable = np.flatnonzero(eligible & reg.is_bad_240)
    impaired = np.r_[rng.choice(reliable, 70, replace=False), rng.choice(unreliable, 45, replace=False)]
    disconnected = np.zeros((SLOT_LIMIT, len(reg.stake)), dtype=bool)
    disconnected[130:, impaired] = rng.random((SLOT_LIMIT - 130, len(impaired))) < .99
    return disconnected


def run_cohort(reg, scorer, seed):
    cfg, bank = reg.config, BankConfig()
    public = reg.to_public()
    demand = ExogenousDemandGenerator(seed, bank, cfg).generate_requests(REQUEST_LIMIT)
    sims = [SlotSimulatorV2(reg, public, demand, policy=policy, scorer=scorer if policy == "trustchain" else None,
                            scorer_mode="offline_ml" if policy == "trustchain" else "stake_only", seed=seed,
                            interactive=True, retain_research_history=False)
            for policy in ("traditional", "trustchain")]
    tc = sims[1]
    tc.enable_payment_adaptive()
    disconnect = independent_links(reg, seed)
    for sim in sims:
        step_world = sim.world.step_slot
        def environment(completed_observation_window, engine=sim, step=step_world):
            state = step(completed_observation_window=completed_observation_window)
            return replace(state, online=state.online & ~disconnect[engine._slot_idx])
        sim.world.step_slot = environment

    arrival_progress = []
    prior_overlay = None
    prior_canonical_version = 0

    def step(automatic):
        nonlocal prior_overlay, prior_canonical_version
        if tc._slot_idx >= SLOT_LIMIT or tc._total_attempts >= TAPE_LIMIT:
            raise RuntimeError("Frozen cohort budget exhausted")
        count = tc._total_attempts
        for sim in sims:
            sim.step_slot(capture_detail=False, automatic=automatic)
            sim.observer.completed_windows.clear()
        arrival_progress.extend([tc._arrived_count] * (tc._total_attempts - count))
        assert len(arrival_progress) <= TAPE_LIMIT
        if tc.trust_engine.trust_version != prior_canonical_version:
            prior_canonical_version = tc.trust_engine.trust_version
            prior_overlay = None

    rows, decisions = [], []
    for index, gate in enumerate(LANDMARKS):
        while tc._total_attempts < gate:
            step(True)
        txid = REQUEST_LIMIT + index
        req = ExogenousRequest(req_id=txid, arrival_ms=tc._slot_idx * cfg.slot_duration_ms,
                               request_day=0, sender=17 + index, receiver=21 + index,
                               intended_amount_minor=10000, fee_minor=bank.transfer_fee_minor,
                               weight=bank.base_weight, fault_kind=CheckFailureReason.NONE)
        for sim in sims:
            sim.queue_payment(req)
        while not all(finished(sim, txid) for sim in sims):
            step(False)

        canonical = tc.trust_engine.current_snapshot()
        adaptive = tc.payment_adaptive
        # Carry the candidate smoothing and evidence clock between settlements.
        # Clear only the proposer overlay during the tape's canonical draws.
        adaptive.snapshot = prior_overlay
        started = perf_counter()
        event = adaptive.evaluate(
            canonical, reg.join_window <= tc._slot_idx * cfg.txs_per_slot_equiv // cfg.window_size,
            tc.observer.c, tc.payment_had_on_time_votes(txid),
        )
        event["compute_ms"] = (perf_counter() - started) * 1000
        candidate = adaptive.snapshot or canonical
        prior_overlay, adaptive.snapshot = adaptive.snapshot, None
        if event["status"] == "model":
            mode, coverage = adaptive.status
            low = coverage < cfg.min_votes_window
        else:
            end = tc._total_attempts
            coverage = np.zeros(len(reg.stake), dtype=int)
            for block in adaptive.blocks:
                overlap = max(0, min(end, block.end) - max(end - cfg.window_size, block.start))
                coverage += overlap * (block.args["active_mask"] & block.args["on_time_mask"])
            low = coverage < cfg.min_votes_window
            mode = np.full(len(reg.stake), "canonical")
        if np.any(low):
            np.testing.assert_array_equal(candidate.p_bad[low], canonical.p_bad[low])
            np.testing.assert_array_equal(candidate.effective_trust[low], canonical.effective_trust[low])

        cutoff = (canonical.completed_obs_window + 1) * cfg.window_size
        end = tc._total_attempts
        active = reg.join_window <= tc._slot_idx * cfg.txs_per_slot_equiv // cfg.window_size
        eligible = active & ~canonical.is_prior
        late = reg.turn_fraction > 0
        turn = reg.turn_fraction * REQUEST_LIMIT
        truth = np.where(late, tc._arrived_count >= turn, reg.is_bad_240)
        for boundary in (cutoff, end):
            eligible &= ~(late & (arrival_progress[boundary - cfg.window_size] < turn) &
                          (arrival_progress[boundary - 1] >= turn))
        rows.append((eligible, truth, np.column_stack((canonical.p_bad, candidate.p_bad)), {
            "low_coverage": low, "adequate": ~low, "newcomer": reg.join_window > 0,
            "company_bias": reg.is_biased, "late_pre": late & ~truth, "late_post": late & truth,
        }))
        decisions.append({**event, "slot": tc._slot_idx, "end": end,
                          "adaptive_rows": int(np.count_nonzero(mode == "model"))})
    for sim in sims:
        assert sim.ledger.verify_conservation() == (True, 0)
    return rows, decisions


def summarize(partitions):
    identities, labels, predictions, strata = [], [], [], {}
    for idx, partition in enumerate(partitions):
        for keep, y, pred, groups in partition:
            identities.extend(np.flatnonzero(keep) + idx * 1000)
            labels.extend(y[keep])
            predictions.extend(pred[keep])
            for key, membership in groups.items():
                strata.setdefault(key, []).extend(membership[keep])
    ids, y, prob = np.asarray(identities), np.asarray(labels), np.asarray(predictions)
    size = len(partitions) * 1000
    rng = np.random.default_rng(13961)
    draws = []
    for _ in range(240):
        selected = (rng.integers(0, 1000, (len(partitions), 1000)) +
                    (np.arange(len(partitions)) * 1000)[:, None]).ravel()
        draws.append(np.bincount(selected, minlength=size))
    results = {}
    for key, subset in {"pooled": np.ones(len(y), dtype=bool), **strata}.items():
        mask = np.asarray(subset)
        subset_ids, target, scores = ids[mask], y[mask], prob[mask]
        weights = 1 / np.bincount(subset_ids, minlength=size)[subset_ids]
        result = {
            "rows": int(mask.sum()),
            "negative": int(np.unique(subset_ids[~target]).size),
            "positive": int(np.unique(subset_ids[target]).size),
        }
        if result["rows"]:
            result["metrics"] = [stats(target.astype(int), scores[:, arm], weights).tolist() for arm in (0, 1)]
            result["mean_error"] = np.average(scores - target[:, None], axis=0, weights=weights).tolist()
        if key in {"pooled", "adequate"}:
            harm = []
            for multiplicity in draws:
                wr = weights * multiplicity[subset_ids]
                delta = stats(target.astype(int), scores[:, 1], wr) - stats(target.astype(int), scores[:, 0], wr)
                harm.append(delta * np.array([-1, -1, 1, 1]))
            result["upper_harm"] = np.quantile(harm, 1 - .05 / 8, axis=0).tolist()
        results[key] = result
    criteria_met = all(min(results[g]["negative"], results[g]["positive"]) >= 20
                       for g in ("low_coverage", "adequate", "newcomer"))
    margins_met = all(np.all(np.asarray(results[g]["upper_harm"]) <= MARGINS) for g in ("pooled", "adequate"))
    return {"pass": bool(criteria_met and margins_met), "subgroups": results}


def main():
    started = perf_counter()
    cfg = V2Config()
    template = load_world_registry(config=cfg)
    scorer = OfflineTrustScorer.load()
    cohorts, timing = [], []
    for generation, engine in SEEDS:
        records, evidence = run_cohort(cohort(template, generation), scorer, engine)
        cohorts.append(records)
        timing.append(evidence)
        print(f"Completed independent cohort {len(cohorts)}", flush=True)
    result = {**summarize(cohorts), "decisions": timing, "seconds": perf_counter() - started}
    out = Path("outputs/final-backend/payment-adaptive-validation.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(json_safe(result), indent=2, allow_nan=False), encoding="utf-8")
    print(json.dumps({g: result["subgroups"][g] for g in ("pooled", "adequate", "low_coverage", "newcomer")}), flush=True)
    print(f"Predictive acceptance: {result['pass']}", flush=True)


if __name__ == "__main__":
    main()
