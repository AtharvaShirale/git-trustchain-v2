"""Frozen bounded synthetic predictive evaluation, isolated from runtime."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path
from time import perf_counter

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

from scripts.payment_trust_shadow import propose_shadow_update
from scripts.rolling_trust_shadow import RollingShadow
from trustchain.bank import CheckFailureReason, ExogenousDemandGenerator, ExogenousRequest
from trustchain.config import BankConfig, PathConfig, V2Config
from trustchain.ml.scorer import OfflineTrustScorer
from trustchain.simulation import SlotSimulatorV2
from trustchain.validators import load_world_registry

SPECS = ((51031, 61121), (51047, 61141), (51059, 61151))
MARGINS = np.array([.02, .02, .01, .03])
NAMES = ("roc_auc", "average_precision", "brier", "log_loss")
ARMS = ("control", "fixed250", "payment")
LANDMARKS = (12050, 13150, 15450, 16650)
TAPE_LIMIT = 18000
REQUEST_LIMIT = 48000
SLOT_LIMIT = 340


def cohort(template, seed):
    rng = np.random.default_rng(seed)
    types = rng.permutation(template.behavior_type)
    n = len(types)
    arrays = {}
    columns = ("recover_prob", "down_prob", "error_rate", "base_latency_ms", "latency_multiplier", "bias_strength")
    for col in columns:
        value = np.empty(n)
        for kind in np.unique(types):
            members = types == kind
            source = getattr(template, col)[template.behavior_type == kind]
            value[members] = np.quantile(source, rng.uniform(size=int(members.sum())))
        arrays[col] = value
    denom = arrays["recover_prob"] + arrays["down_prob"]
    arrays["base_availability"] = np.divide(arrays["recover_prob"], denom, out=np.ones(n), where=denom > 0)
    honest = types == "honest"
    offline = types == "honest_unreliable_offline"
    slow = types == "honest_unreliable_slow"
    biased = types == "biased"
    yes, no = types == "always_yes", types == "always_no"
    bad_200 = biased | yes | no
    late = rng.choice(np.flatnonzero(biased), 40, replace=False)
    stable_biased = np.setdiff1d(np.flatnonzero(biased), late)
    newcomer = np.r_[rng.choice(np.flatnonzero(honest), 30, replace=False),
                     rng.choice(stable_biased, 12, replace=False),
                     rng.choice(np.flatnonzero(offline | slow | yes | no), 8, replace=False)]
    rng.shuffle(newcomer)
    join = np.zeros(n, dtype=np.int64)
    join[newcomer[:25]], join[newcomer[25:]] = 11, 13
    stake = np.maximum(.01, np.quantile(template.stake, rng.uniform(size=n)))
    stake *= template.total_stake / stake.sum()
    integer = np.round(stake * template.config.stake_scale).astype(np.int64)
    turn = np.zeros(n)
    turn[late] = template.config.late_turn_fraction
    return replace(template, scenario_name="isolated_synthetic", behavior_type=types,
                   availability_class=np.where(offline, "unstable", "stable"),
                   stake=stake, stake_int=integer, total_stake=float(stake.sum()), total_stake_int=int(integer.sum()),
                   join_window=join, region=rng.integers(0, template.config.n_regions, size=n),
                   bias_enabled=biased.copy(), bias_target=np.full(n, 7), bias_direction=biased.astype(np.int64),
                   turn_tx=np.where(turn > 0, int(REQUEST_LIMIT * template.config.late_turn_fraction), 0),
                   turn_fraction=turn, is_honest=honest, is_honest_unreliable_offline=offline,
                   is_honest_unreliable_slow=slow, is_biased=biased, is_always_yes=yes, is_always_no=no,
                   is_bad_200=bad_200, is_bad_240=bad_200 | offline | slow, **arrays)


def finished(sim, txid):
    tx = sim.all_txs.get(txid)
    return tx is not None and tx.status.value in {"committed", "accepted", "rejected", "expired"}


def capture_trace(reg, scorer, seed):
    cfg, bank = reg.config, BankConfig()
    public = reg.to_public()
    demands = ExogenousDemandGenerator(seed, bank, cfg).generate_requests(REQUEST_LIMIT)
    sims = [SlotSimulatorV2(reg, public, demands, policy=policy, scorer=scorer if policy == "trustchain" else None,
                            scorer_mode="offline_ml" if policy == "trustchain" else "stake_only", seed=seed,
                            interactive=True, retain_research_history=False)
            for policy in ("traditional", "trustchain")]
    tc = sims[1]
    tape = RollingShadow(cfg, public.n_validators, limit=TAPE_LIMIT)
    progress = []
    states = []
    live_predictions = []
    raw_score = scorer.score_feature_matrix
    original = tc.observer.record_block_attempts

    def record(**kwargs):
        completed = original(**kwargs)
        tape.record(kwargs, completed, lambda _: None)
        progress.extend([tc._arrived_count] * len(kwargs["outcomes"]))
        return completed

    def score(x):
        value = raw_score(x)
        live_predictions.append(value.copy())
        return value

    tc.observer.record_block_attempts = record
    scorer.score_feature_matrix = score
    def step(automatic):
        if tc._slot_idx >= SLOT_LIMIT or tape.count >= TAPE_LIMIT:
            raise RuntimeError("Frozen cohort slot/attempt budget exhausted")
        for sim in sims:
            _, count = sim._slot_idx, sim._total_attempts
            sim.step_slot(capture_detail=False, automatic=automatic)
            assert sim._total_attempts >= count
            sim.observer.completed_windows.clear()
        states.append(tc.trust_engine.current_snapshot())

    try:
        decisions = []
        for index, gate in enumerate(LANDMARKS):
            while tape.count < gate:
                step(True)
            txid = REQUEST_LIMIT + index
            req = ExogenousRequest(req_id=txid, arrival_ms=tc._slot_idx * cfg.slot_duration_ms,
                                   request_day=0, sender=17+index, receiver=21+index, intended_amount_minor=10000,
                                   fee_minor=bank.transfer_fee_minor, weight=bank.base_weight, fault_kind=CheckFailureReason.NONE)
            for sim in sims:
                sim.queue_payment(req)
            while not all(finished(sim, txid) for sim in sims):
                step(False)
            attempts = len(tc.payment_attempts[txid])
            decisions.append((tape.count, tc._slot_idx, attempts, tc._arrived_count))
        for sim in sims:
            assert sim.ledger.verify_conservation() == (True, 0)
    finally:
        scorer.score_feature_matrix = raw_score
    for offset, pred in enumerate(live_predictions, cfg.warmup_windows-1):
        tape.control[offset] = (tape.control[offset][0], pred)
    return tape, np.asarray(progress), states, decisions


def coverage_for(tape, end):
    count = np.zeros(tape.n, dtype=int)
    start, cursor = end-1000, 0
    for block in tape.blocks:
        next_cursor = cursor + len(block.outcomes)
        covered = max(0, min(end, next_cursor) - max(start, cursor))
        count += covered * (block.context["active_mask"] & block.context["on_time_mask"])
        cursor = next_cursor
        if cursor >= end:
            break
    return count


def aligned(reg, scorer, tape, progress, states, decisions):
    fixed_offsets = {0, 250, 500, 750}
    requested = {end: slot for end, slot, voted, _ in decisions if voted and end > 12000}
    phases = {}
    costs = []
    for offset in sorted(fixed_offsets | {end % 1000 for end in requested}):
        ends = [end for end in requested if end % 1000 == offset]
        phases[offset], timings = tape.replay(offset, scorer, through=None if offset in fixed_offsets else max(ends))
        costs.append(timings)
    control = phases[0]
    fixed = sorted((entry for offset in fixed_offsets for entry in phases[offset]), key=lambda x: x[0])
    all_predictions = {end:(slot,prob) for series in phases.values() for end,slot,prob in series}
    payment = [control[0]]
    for end, slot in sorted(requested.items()):
        available, prediction = all_predictions[end]
        assert available <= slot
        payment.append((end, slot, prediction))

    series = (control, fixed, payment)
    late = reg.turn_fraction > 0
    turn = reg.turn_fraction * REQUEST_LIMIT
    output = []
    for end, slot, votes, demand in decisions:
        active = reg.join_window <= slot * tape.config.txs_per_slot_equiv // 1000
        canonical = states[slot - 1]
        common = active & ~canonical.is_prior
        targets = np.where(late, demand >= turn, reg.is_bad_240).astype(int)
        chosen = [next((candidate for candidate in reversed(items) if candidate[1] <= slot), None)
                  for items in series]
        if any(x is None for x in chosen):
            continue
        for cutoff, _, _ in chosen:
            low, high = progress[cutoff - 1000], progress[cutoff - 1]
            common &= ~(late & (low < turn) & (high >= turn))
        # All arms exclude precisely the same target and eligibility rows.
        masks = {"low_coverage": coverage_for(tape,end) < 20, "newcomer": reg.join_window > 0,
                 "bias": reg.is_biased, "late_pre": late & (demand < turn), "late_post": late & (demand >= turn),
                 "reliable": targets == 0, "unreliable": targets == 1,
                 "offline_or_slow": reg.is_honest_unreliable_offline | reg.is_honest_unreliable_slow}
        output.append((common, targets, np.array([x[2] for x in chosen]), masks))
    summary = []
    for candidates in (fixed,payment):
        previous = candidates[0][0]
        smooth = states[candidates[0][1]-1].smoothed_trust.copy()
        effective = states[candidates[0][1]-1].effective_trust.copy()
        max_movement = []
        concentration = []
        for end,slot,pred in candidates[1:]:
            canonical = states[slot-1]
            active = reg.join_window <= slot * tape.config.txs_per_slot_equiv // 1000
            pinned = canonical.is_prior & active & (reg.join_window > 0)
            base = np.where(pinned | ~active, canonical.smoothed_trust, smooth)
            smooth, new_effective, probs, _ = propose_shadow_update(base, pred, end-previous, tape.config, active, pinned,
                                                                    canonical.effective_trust, reg.stake)
            max_movement.append(float(np.max(np.abs(new_effective-effective))))
            concentration.append(float(np.sort(probs)[-10:].sum()))
            previous,effective=end,new_effective
        summary.append({"max_effective_step": max(max_movement,default=0),
                        "top10_proposer_probability_range": [min(concentration),max(concentration)] if concentration else []})
    return output, {"phase_seconds": sum(x["seconds"] for x in costs),
                    "max_observer_array_bytes": max(x["raw_array_bytes"] for x in costs),
                    "packed_array_bytes": sum(block.votes.nbytes + block.outcomes.nbytes + block.senders.nbytes +
                                              block.receivers.nbytes + sum(v.nbytes for v in block.context.values()
                                                                          if isinstance(v,np.ndarray)) for block in tape.blocks),
                    "decisions": decisions, "availability_update_counts": [len(x) for x in series],
                    "fixed250_and_payment_trust": summary}


def stats(y, p, weight):
    eps = 1e-12
    p_safe = np.clip(p, eps, 1-eps)
    binary = np.unique(y[weight > 0]).size == 2
    return np.array([roc_auc_score(y,p,sample_weight=weight) if binary else np.nan,
                     average_precision_score(y,p,sample_weight=weight) if binary else np.nan,
                     np.average((p-y)**2,weights=weight),
                     np.average(-y*np.log(p_safe)-(1-y)*np.log1p(-p_safe),weights=weight)])


def aggregate(partitions):
    ids, targets, predictions, groups = [], [], [], {}
    for i, partition in enumerate(partitions):
        for keep, y, p, masks in partition:
            ids.extend(np.flatnonzero(keep)+i*1000)
            targets.extend(y[keep])
            predictions.extend(p[:,keep].T)
            for key, mask in masks.items():
                groups.setdefault(key,[]).extend(mask[keep])
    ids, y, p = np.asarray(ids), np.asarray(targets), np.asarray(predictions)
    n = len(partitions)*1000
    seen = np.bincount(ids,minlength=n)
    weight = 1/seen[ids]
    point = np.stack([stats(y,p[:,ix],weight) for ix in range(3)])
    bootstrap = []
    rng = np.random.default_rng(76193)
    for _ in range(240):
        selected = (rng.integers(0,1000,(len(partitions),1000)) + (np.arange(len(partitions))*1000)[:,None]).ravel()
        multiplicity = np.bincount(selected,minlength=n)
        metric = np.stack([stats(y,p[:,i],weight*multiplicity[ids]) for i in range(3)])
        bootstrap.append((metric[1:] - metric[0])*np.array([-1,-1,1,1]))
    bounds = np.quantile(bootstrap,[.05/8,1-.05/8],axis=0)
    group_result = {}
    for label, membership in groups.items():
        keep = np.asarray(membership)
        if not keep.any():
            group_result[label] = {"eligible_rows": 0}
            continue
        subset_coverage = np.bincount(ids[keep],minlength=n)
        subset_weight = 1/subset_coverage[ids[keep]]
        group_result[label] = {"eligible_rows": int(keep.sum()),
                               "negative_id_count": len(np.unique(ids[keep & (y == 0)])),
                               "positive_id_count": len(np.unique(ids[keep & (y == 1)])),
                               "metrics": np.stack([stats(y[keep],p[keep,i],subset_weight) for i in range(3)]).tolist()}
    calibrated = {}
    for i,key in enumerate(ARMS):
        prob = p[:,i]
        bins = []
        for j in range(10):
            mask = (prob >= j/10) & ((prob < (j+1)/10) if j < 9 else (prob <= 1))
            bins.append({"count": int(mask.sum()), "mean_prediction": float(np.average(prob[mask],weights=weight[mask])) if mask.any() else None,
                         "observed_rate": float(np.average(y[mask],weights=weight[mask])) if mask.any() else None})
        calibrated[key] = {"calibration_in_large_mean_error": float(np.average(prob-y,weights=weight)), "bins": bins}
    necessary = (group_result["low_coverage"],group_result["newcomer"])
    subgroup_sufficient = all(min(x.get("negative_id_count",0),x.get("positive_id_count",0)) >= 20 for x in necessary)
    decision = ["FAIL" if np.any(low > MARGINS) else "PASS" if subgroup_sufficient and np.all(high <= MARGINS)
                else "INCONCLUSIVE" for low,high in zip(*bounds)]
    per_cohort = []
    for k in range(len(partitions)):
        filt = ids//1000 == k
        per_cohort.append(np.stack([stats(y[filt],p[filt,i],weight[filt]) for i in range(3)]).tolist())
    return {"arms":ARMS,"metric_order":NAMES,"margin":MARGINS.tolist(),"eligible_rows":len(y),
            "eligible_identities":int(np.count_nonzero(seen)), "metric_points":point.tolist(),
            "one_sided_simultaneous_harm_bounds":bounds.tolist(),"subgroups":group_result,
            "decisions":dict(zip(ARMS[1:],decision)),"calibration":calibrated,"cohort_metric_points":per_cohort}


def json_safe(obj):
    if isinstance(obj,dict): return {k:json_safe(v) for k,v in obj.items()}
    if isinstance(obj,(list,tuple)): return [json_safe(v) for v in obj]
    if isinstance(obj,float) and not np.isfinite(obj): return None
    return obj


def main():
    start = perf_counter()
    cfg = V2Config()
    scorer = OfflineTrustScorer.load()
    template = load_world_registry(config=cfg)
    partitions, diagnostics = [], []
    for generation, engine in SPECS:
        reg = cohort(template, generation)
        tape, progress, states, decisions = capture_trace(reg, scorer, engine)
        partition, diagnostic = aligned(reg, scorer, tape, progress, states, decisions)
        assert len(partition) == len(LANDMARKS)
        partitions.append(partition)
        diagnostics.append(diagnostic)
        print(f"Recorded and reconstructed cohort {len(partitions)}/{len(SPECS)}",flush=True)
    result = aggregate(partitions)
    result.update({"cohort_seeds":SPECS, "diagnostics":diagnostics, "runtime_seconds":perf_counter()-start,
                   "model_sha256":hashlib.sha256(PathConfig().default_model_path.read_bytes()).hexdigest()})
    out = Path("outputs/final-backend/predictive-evaluation.json")
    out.write_text(json.dumps(json_safe(result),indent=2,allow_nan=False),encoding="utf-8")
    print(json.dumps({"metric_points": result["metric_points"], "decisions": result["decisions"]}),flush=True)


if __name__ == "__main__":
    main()
