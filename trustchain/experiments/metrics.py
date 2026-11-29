"""Scientific metrics computation (M1-M8 + supplementary) and paired CIs."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np
import pandas as pd
from scipy import stats
from sklearn.metrics import roc_auc_score

from trustchain.config import V2Config
from trustchain.simulation import SimulationRunResult
from trustchain.validators import ValidatorWorldRegistry


def compute_run_metrics(
    run: SimulationRunResult,
    registry: ValidatorWorldRegistry,
    config: Optional[V2Config] = None,
    include_hidden_eval: bool = False,
) -> Dict[str, Any]:
    """Compute M1-M8 and supplementary metrics for one simulation run.

    Note: M1, M2, and M8 that rely on private validator labels (is_bad_200,
    is_bad_240) are only computed when include_hidden_eval=True inside
    trusted offline evaluation, never in public/live inference paths.
    """
    cfg = config or registry.config
    slots = run.slot_records
    n_slots = len(slots)
    post_slots = [s for s in slots if not s.is_warmup]
    n_post = len(post_slots)

    # M3: Missed and empty slots (excluding legitimate empty_mempool)
    missed_cnt = sum(1 for s in slots if s.proposer_status == "missed_offline")
    empty_bad_cnt = sum(1 for s in slots if s.proposer_status == "empty_always_no")
    missed_post = sum(1 for s in post_slots if s.proposer_status == "missed_offline")
    empty_post = sum(1 for s in post_slots if s.proposer_status == "empty_always_no")

    # M5: Invalid transactions occupying block capacity
    total_block_txs = sum(s.block_tx_count for s in slots)
    total_block_invalid = sum(s.block_invalid_count for s in slots)
    post_block_txs = sum(s.block_tx_count for s in post_slots)
    post_block_invalid = sum(s.block_invalid_count for s in post_slots)

    # M6: Consensus decision time (per slot mean weighted by decided txs) & finality
    dec_vals = [s.mean_decision_ms for s in slots if not np.isnan(s.mean_decision_ms)]
    mean_decision_ms = float(np.mean(dec_vals)) if dec_vals else float("nan")

    # Transaction lifecycle metrics (M4 inclusion delay & fairness, completion rates)
    txs = run.transactions
    horizon_ms = float(n_slots * cfg.slot_duration_ms)
    target_id = cfg.target_company_id

    inc_delays_all: List[float] = []
    inc_delays_rival: List[float] = []
    inc_delays_target: List[float] = []
    censored_delays_all: List[float] = []
    finality_delays: List[float] = []
    retries_total = 0

    for tx in txs:
        retries_total += max(0, tx.attempt_count - 1)
        touches_target = (tx.sender == target_id) or (tx.receiver == target_id)
        if tx.first_included_slot is not None:
            inc_ms = max(0.0, float(tx.first_included_slot * cfg.slot_duration_ms) - tx.arrival_ms)
            inc_delays_all.append(inc_ms)
            censored_delays_all.append(inc_ms)
            if touches_target:
                inc_delays_target.append(inc_ms)
            else:
                inc_delays_rival.append(inc_ms)
        else:
            censored_delays_all.append(max(0.0, horizon_ms - tx.arrival_ms))

        if tx.committed and tx.commit_ms is not None:
            finality_delays.append(max(0.0, tx.commit_ms - tx.arrival_ms))

    total_req = max(1, run.total_requests)
    n_included = len(inc_delays_all)
    completion_rate = run.total_committed / total_req
    inclusion_rate = n_included / total_req
    expired_rate = run.total_expired / total_req
    pending_rate = run.total_pending_end / total_req
    retry_rate = retries_total / max(1, run.total_attempts)
    block_utilization = total_block_txs / max(1, n_slots * cfg.max_block_size)
    sim_duration_s = max(1e-6, (n_slots * cfg.slot_duration_ms) / 1000.0)
    throughput_tps = run.total_committed / sim_duration_s

    online_counts = [s.online_active_count for s in slots]
    online_shares = [s.online_stake_share for s in slots]

    metrics: Dict[str, Any] = {
        "policy": run.policy,
        "selection_mode": run.selection_mode,
        "seed": run.seed,
        "scenario": run.scenario,
        "n_slots": n_slots,
        "n_post_warmup_slots": n_post,
        "total_requests": run.total_requests,
        "total_attempts": run.total_attempts,
        "total_committed": run.total_committed,
        "total_rejected": run.total_rejected,
        "total_expired": run.total_expired,
        "total_pending_end": run.total_pending_end,
        # M3
        "m3_missed_slots_rate": missed_cnt / max(1, n_slots),
        "m3_empty_bad_slots_rate": empty_bad_cnt / max(1, n_slots),
        "m3_missed_or_empty_rate": (missed_cnt + empty_bad_cnt) / max(1, n_slots),
        "m3_missed_or_empty_post_rate": (missed_post + empty_post) / max(1, n_post),
        # M4 (strictly paired with inclusion/completion rates so censored obs are never hidden)
        "m4_inclusion_rate": inclusion_rate,
        "m4_completion_rate": completion_rate,
        "m4_expired_rate": expired_rate,
        "m4_pending_rate": pending_rate,
        "m4_mean_inclusion_delay_ms": float(np.mean(inc_delays_all)) if inc_delays_all else float("nan"),
        "m4_p95_inclusion_delay_ms": float(np.percentile(inc_delays_all, 95)) if inc_delays_all else float("nan"),
        "m4_censored_inclusion_delay_ms": float(np.mean(censored_delays_all)) if censored_delays_all else float("nan"),
        "m4_rival_inclusion_delay_ms": float(np.mean(inc_delays_rival)) if inc_delays_rival else float("nan"),
        "m4_target_inclusion_delay_ms": float(np.mean(inc_delays_target)) if inc_delays_target else float("nan"),
        # M5
        "m5_invalid_txs_in_blocks_rate": total_block_invalid / max(1, total_block_txs),
        "m5_invalid_txs_post_rate": post_block_invalid / max(1, post_block_txs),
        "m5_wasted_block_txs": int(total_block_invalid),
        # M6
        "m6_mean_decision_ms": mean_decision_ms,
        "m6_mean_finality_ms": float(np.mean(finality_delays)) if finality_delays else float("nan"),
        # M7
        "m7_wrongly_accepted_invalid": int(run.wrongly_accepted_invalid),
        "m7_wrongly_rejected_valid": int(run.wrongly_rejected_valid),
        "m7_safety_error_rate": (run.wrongly_accepted_invalid + run.wrongly_rejected_valid) / max(1, run.total_attempts),
        # Supplementary
        "supp_block_utilization": block_utilization,
        "supp_throughput_tps": throughput_tps,
        "supp_retry_rate": retry_rate,
        "supp_mean_online_validators": float(np.mean(online_counts)) if online_counts else 0.0,
        "supp_mean_online_stake_share": float(np.mean(online_shares)) if online_shares else 0.0,
        "conservation_ok": bool(run.conservation_ok),
    }

    if include_hidden_eval:
        # M1 & M2 evaluated ONLY inside trusted evaluation code
        bad200_mask = registry.is_bad_200
        bad240_mask = registry.is_bad_240
        prop_ids = np.array([s.proposer_id for s in slots], dtype=np.int64)
        post_prop_ids = np.array([s.proposer_id for s in post_slots], dtype=np.int64)

        metrics["m1_bad200_proposed_rate"] = float(np.mean(bad200_mask[prop_ids])) if n_slots else 0.0
        metrics["m1_bad200_proposed_post_rate"] = float(np.mean(bad200_mask[post_prop_ids])) if n_post else 0.0
        metrics["supp_bad240_proposed_rate"] = float(np.mean(bad240_mask[prop_ids])) if n_slots else 0.0
        metrics["supp_bad240_proposed_post_rate"] = float(np.mean(bad240_mask[post_prop_ids])) if n_post else 0.0

        # M2: Selection probability share (derived from trust_rows per window)
        trust_df = pd.DataFrame(run.trust_rows)
        if not trust_df.empty:
            post_t = trust_df[~trust_df["is_prior"]]
            if post_t.empty:
                post_t = trust_df
            latest_w = int(trust_df["window"].max())
            last_rows = trust_df[trust_df["window"] == latest_w].sort_values("validator_id")
            eff = np.ones(registry.n_validators, dtype=np.float64) if run.policy == "traditional" else last_rows["effective_trust"].to_numpy(dtype=np.float64)
            w_arr = registry.stake * eff
            w_sum = float(np.sum(w_arr))
            metrics["m2_bad200_selection_prob_final"] = float(np.sum(w_arr[bad200_mask]) / w_sum)
            metrics["supp_bad240_selection_prob_final"] = float(np.sum(w_arr[bad240_mask]) / w_sum)

            # M8: Classification AUC on post-warmup predictions
            post_nonprior = trust_df[~trust_df["is_prior"]]
            if not post_nonprior.empty:
                mean_p = post_nonprior.groupby("validator_id")["p_bad"].mean().reindex(registry.validator_id).to_numpy()
                metrics["m8_trust_auc_bad240"] = float(roc_auc_score(bad240_mask.astype(int), mean_p))
                metrics["m8_trust_auc_bad200"] = float(roc_auc_score(bad200_mask.astype(int), mean_p))
            else:
                metrics["m8_trust_auc_bad240"] = float("nan")
                metrics["m8_trust_auc_bad200"] = float("nan")
        else:
            metrics["m2_bad200_selection_prob_final"] = float("nan")
            metrics["supp_bad240_selection_prob_final"] = float("nan")
            metrics["m8_trust_auc_bad240"] = float("nan")
            metrics["m8_trust_auc_bad200"] = float("nan")

    return metrics


def paired_confidence_interval(
    diffs: Sequence[float],
    confidence: float = 0.95,
) -> Tuple[float, float, float, float]:
    """Return (mean_diff, ci_half_width, ci_low, ci_high) across independent seeds."""
    arr = np.asarray([d for d in diffs if not np.isnan(d)], dtype=np.float64)
    n = len(arr)
    if n == 0:
        return float("nan"), float("nan"), float("nan"), float("nan")
    mean_d = float(np.mean(arr))
    if n == 1:
        return mean_d, 0.0, mean_d, mean_d
    std_d = float(np.std(arr, ddof=1))
    sem = std_d / np.sqrt(n)
    if sem == 0.0:
        return mean_d, 0.0, mean_d, mean_d
    t_crit = float(stats.t.ppf(0.5 + confidence / 2.0, df=n - 1))
    half = t_crit * sem
    return mean_d, half, mean_d - half, mean_d + half
