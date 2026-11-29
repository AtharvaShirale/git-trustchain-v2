"""Fair Paired Comparison Experiment Runner for TrustChain V2.

Executes Traditional PoS and TrustChain on the exact same V2 engine, external
request demand stream, environmental conditions, and per-slot proposer random
draws u[t]. Computes paired differences across seeds with 95% CIs.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np
import pandas as pd

from trustchain.config import BankConfig, PathConfig, V2Config
from trustchain.bank import ExogenousDemandGenerator
from trustchain.ml import OfflineTrustScorer
from trustchain.simulation import SimulationRunResult, SlotSimulatorV2
from trustchain.trust import SelectionMode
from trustchain.validators import (
    ValidatorWorldRegistry,
    apply_scenario_overrides,
    load_world_registry,
)
from trustchain.experiments.metrics import compute_run_metrics, paired_confidence_interval


@dataclass
class PairedSeedResult:
    seed: int
    scenario: str
    variant: str
    traditional_run: SimulationRunResult
    trustchain_run: SimulationRunResult
    traditional_metrics: Dict[str, Any]
    trustchain_metrics: Dict[str, Any]


def run_paired_seed(
    seed: int,
    scenario: str = "baseline",
    n_requests: int = 200_000,
    scorer: Optional[OfflineTrustScorer] = None,
    no_bias_scorer: Optional[OfflineTrustScorer] = None,
    variant: str = "standard",
    config: Optional[V2Config] = None,
    bank_config: Optional[BankConfig] = None,
    include_hidden_eval: bool = True,
) -> PairedSeedResult:
    """Run Traditional PoS and TrustChain paired on one seed and scenario."""
    cfg = config or V2Config()
    if scenario == "overload_8rps":
        cfg = replace(cfg, arrival_rate_per_sec=8.0)
    b_cfg = bank_config or BankConfig()

    base_reg = load_world_registry(config=cfg, scenario="baseline")
    reg = apply_scenario_overrides(base_reg, scenario=scenario)
    pub = reg.to_public()

    reqs = ExogenousDemandGenerator(seed=seed, bank_config=b_cfg, sim_config=cfg).generate_requests(n_requests)

    # Configure TrustChain variant / ablation cleanly
    sel_mode: SelectionMode = "argmax" if scenario == "argmax_vs_draw" or variant == "argmax" else "weighted_draw"
    trad_mode: SelectionMode = "argmax" if variant == "argmax_both" else "weighted_draw"

    use_recency = variant != "no_recency"
    floor = 0.0 if variant == "no_floor" else cfg.trust_floor
    if variant == "no_ml":
        scorer_mode = "no_ml"
        active_scorer = None
    elif variant == "no_bias_features":
        scorer_mode = "offline_ml"
        active_scorer = no_bias_scorer
    else:
        scorer_mode = "offline_ml"
        active_scorer = scorer

    trad_run = SlotSimulatorV2(
        registry=reg,
        public_table=pub,
        requests=reqs,
        policy="traditional",
        selection_mode=trad_mode,
        seed=seed,
        scorer=None,
        scorer_mode="stake_only",
        config=cfg,
        bank_config=b_cfg,
    ).run_all()

    tc_run = SlotSimulatorV2(
        registry=reg,
        public_table=pub,
        requests=reqs,
        policy="trustchain",
        selection_mode=sel_mode,
        seed=seed,
        scorer=active_scorer,
        scorer_mode=scorer_mode,
        config=cfg,
        bank_config=b_cfg,
        floor=floor,
        use_recency=use_recency,
    ).run_all()

    trad_m = compute_run_metrics(trad_run, reg, config=cfg, include_hidden_eval=include_hidden_eval)
    tc_m = compute_run_metrics(tc_run, reg, config=cfg, include_hidden_eval=include_hidden_eval)
    trad_m["variant"] = variant
    tc_m["variant"] = variant

    return PairedSeedResult(
        seed=seed,
        scenario=scenario,
        variant=variant,
        traditional_run=trad_run,
        trustchain_run=tc_run,
        traditional_metrics=trad_m,
        trustchain_metrics=tc_m,
    )


COMPARISON_METRIC_KEYS = (
    "m1_bad200_proposed_rate",
    "m1_bad200_proposed_post_rate",
    "m2_bad200_selection_prob_final",
    "supp_bad240_proposed_rate",
    "supp_bad240_proposed_post_rate",
    "m3_missed_slots_rate",
    "m3_empty_bad_slots_rate",
    "m3_missed_or_empty_rate",
    "m3_missed_or_empty_post_rate",
    "m4_inclusion_rate",
    "m4_completion_rate",
    "m4_expired_rate",
    "m4_mean_inclusion_delay_ms",
    "m4_p95_inclusion_delay_ms",
    "m4_censored_inclusion_delay_ms",
    "m4_rival_inclusion_delay_ms",
    "m4_target_inclusion_delay_ms",
    "m5_invalid_txs_in_blocks_rate",
    "m5_invalid_txs_post_rate",
    "m6_mean_decision_ms",
    "m6_mean_finality_ms",
    "m7_wrongly_accepted_invalid",
    "m7_wrongly_rejected_valid",
    "m7_safety_error_rate",
    "supp_block_utilization",
    "supp_throughput_tps",
    "supp_retry_rate",
)


def summarize_paired_results(results: Sequence[PairedSeedResult]) -> pd.DataFrame:
    """Aggregate paired seed-level differences with 95% t-confidence intervals."""
    rows: List[Dict[str, Any]] = []
    grouped: Dict[Tuple[str, str], List[PairedSeedResult]] = {}
    for r in results:
        grouped.setdefault((r.scenario, r.variant), []).append(r)

    for (scenario, variant), items in grouped.items():
        n_seeds = len(items)
        for key in COMPARISON_METRIC_KEYS:
            trad_vals = np.array([float(it.traditional_metrics.get(key, np.nan)) for it in items], dtype=np.float64)
            tc_vals = np.array([float(it.trustchain_metrics.get(key, np.nan)) for it in items], dtype=np.float64)
            diffs = [float(tc - tr) for tc, tr in zip(tc_vals, trad_vals)]
            mean_d, ci_half, ci_lo, ci_hi = paired_confidence_interval(diffs)
            trad_valid = trad_vals[~np.isnan(trad_vals)]
            tc_valid = tc_vals[~np.isnan(tc_vals)]
            rows.append(
                {
                    "scenario": scenario,
                    "variant": variant,
                    "metric": key,
                    "n_seeds": n_seeds,
                    "traditional_mean": float(np.mean(trad_valid)) if len(trad_valid) else float("nan"),
                    "traditional_std": float(np.std(trad_valid, ddof=1)) if len(trad_valid) > 1 else 0.0,
                    "trustchain_mean": float(np.mean(tc_valid)) if len(tc_valid) else float("nan"),
                    "trustchain_std": float(np.std(tc_valid, ddof=1)) if len(tc_valid) > 1 else 0.0,
                    "paired_diff_mean": mean_d,
                    "ci95_half_width": ci_half,
                    "ci95_low": ci_lo,
                    "ci95_high": ci_hi,
                }
            )
    return pd.DataFrame(rows)
