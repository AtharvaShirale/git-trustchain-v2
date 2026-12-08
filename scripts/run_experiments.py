"""Paired V2 Experiment Runner for TrustChain vs Traditional PoS.

Runs fair paired comparisons on unseen seeds (strictly disjoint from training seeds
1001..1010) across scenarios and ablations, computing M1-M8 metrics with paired
95% t-confidence intervals and writing versioned CSV/Parquet/JSON exports.
"""

from __future__ import annotations

import os
os.environ.setdefault("OMP_NUM_THREADS", "1")

import argparse
import concurrent.futures
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import pandas as pd
from sklearn.metrics import (
    average_precision_score,
    brier_score_loss,
    confusion_matrix,
    precision_recall_fscore_support,
    roc_auc_score,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trustchain.config import BankConfig, PathConfig, V2Config
from trustchain.experiments import PairedSeedResult, run_paired_seed, summarize_paired_results
from trustchain.exports import export_trust_schedule_metadata, export_trust_scores_csv, export_versioned_json
from trustchain.ml import OfflineTrustScorer
from trustchain.validators import load_held_out_ids, load_world_registry

SCENARIOS = (
    "baseline",
    "bad_rich",
    "bad_poor",
    "multi_company_bias",
    "late_turners",
    "mid_run_joiners",
    "alternative_bias",
    "argmax_vs_draw",
    "overload_8rps",
)

ABLATIONS = (
    ("baseline", "no_recency"),
    ("baseline", "no_bias_features"),
    ("baseline", "no_ml"),
    ("baseline", "no_floor"),
)


def _worker_run_job(job: Tuple[int, str, str, int]) -> Dict[str, Any]:
    seed, scenario, variant, n_requests = job
    paths = PathConfig()
    cfg = V2Config()
    b_cfg = BankConfig()

    scorer = OfflineTrustScorer.load(paths.default_model_path, config=cfg) if variant not in ("no_ml", "no_bias_features") else None
    no_bias_path = paths.models_dir / "trustchain_histgb_nobias_v2.joblib"
    no_bias_scorer = OfflineTrustScorer.load(no_bias_path, config=cfg) if variant == "no_bias_features" else None

    res = run_paired_seed(
        seed=seed,
        scenario=scenario,
        n_requests=n_requests,
        scorer=scorer,
        no_bias_scorer=no_bias_scorer,
        variant=variant,
        config=cfg,
        bank_config=b_cfg,
        include_hidden_eval=True,
    )
    out: Dict[str, Any] = {
        "seed": seed,
        "scenario": scenario,
        "variant": variant,
        "trad_metrics": res.traditional_metrics,
        "tc_metrics": res.trustchain_metrics,
    }
    # Keep trajectory + trust_scores for the primary baseline representative seed
    if scenario == "baseline" and variant == "standard" and seed == 2001:
        out["sample_trust_rows"] = res.trustchain_run.trust_rows
        out["sample_tc_run"] = res.trustchain_run
    return out


def compute_heldout_model_diagnostics(
    sample_tc_run,
    registry,
    config: V2Config,
) -> Dict[str, Any]:
    """Compute held-out unseen-seed diagnostics using ONLY the 300 held-out IDs (post-warmup)."""
    held_ids = load_held_out_ids()
    trust_df = pd.DataFrame(sample_tc_run.trust_rows)
    post = trust_df[(~trust_df["is_prior"]) & (trust_df["validator_id"].isin(held_ids))].copy()
    if post.empty:
        return {"available": False}

    bad240_map = dict(zip(registry.validator_id.tolist(), registry.is_bad_240.astype(int).tolist()))
    bad200_map = dict(zip(registry.validator_id.tolist(), registry.is_bad_200.astype(int).tolist()))
    beh_map = dict(zip(registry.validator_id.tolist(), registry.behavior_type.astype(str).tolist()))

    post["y_bad240"] = post["validator_id"].map(bad240_map)
    post["y_bad200"] = post["validator_id"].map(bad200_map)
    post["behavior_type"] = post["validator_id"].map(beh_map)

    y240 = post["y_bad240"].to_numpy(dtype=int)
    p = post["p_bad"].to_numpy(dtype=float)
    pred = (p >= 0.5).astype(int)
    prec, rec, f1, _ = precision_recall_fscore_support(y240, pred, average="binary", zero_division=0)
    cm = confusion_matrix(y240, pred).tolist()

    # Calibration curve (10 quantile/uniform bins)
    bins = np.linspace(0.0, 1.0, 11)
    cal_bins = []
    for b_idx in range(10):
        lo, hi = float(bins[b_idx]), float(bins[b_idx + 1])
        mask = (p >= lo) & (p <= hi if b_idx == 9 else p < hi)
        if np.any(mask):
            cal_bins.append(
                {
                    "bin_label": f"{lo:.1f}-{hi:.1f}",
                    "mean_pred": round(float(np.mean(p[mask])), 4),
                    "frac_positive": round(float(np.mean(y240[mask])), 4),
                    "count": int(np.sum(mask)),
                }
            )

    honest_sub = post[post["behavior_type"] == "honest"]
    honest_fp = float(np.mean(honest_sub["p_bad"] >= 0.5)) if not honest_sub.empty else 0.0

    # Aggregate trust trajectories over windows by cohort (safe aggregate only for Analytics)
    all_post = trust_df.copy()
    all_post["behavior_type"] = all_post["validator_id"].map(beh_map)
    late_ids = set(registry.validator_id[registry.is_biased & (registry.turn_fraction > 0)].tolist())
    all_post["cohort"] = np.where(
        all_post["validator_id"].isin(late_ids),
        "late_turner",
        all_post["behavior_type"],
    )
    traj = (
        all_post.groupby(["window", "cohort"], as_index=False)
        .agg(mean_effective_trust=("effective_trust", "mean"), mean_p_bad=("p_bad", "mean"))
    )
    traj_pivot = traj.pivot(index="window", columns="cohort", values="mean_effective_trust").reset_index()
    trajectories = traj_pivot.round(4).to_dict(orient="records")

    # Late-turner lag calculation
    late_traj = traj[traj["cohort"] == "late_turner"].sort_values("window")
    total_w = int(trust_df["window"].max()) + 1
    approx_turn_w = int(round(config.late_turn_fraction * total_w))
    flagged_after = late_traj[(late_traj["window"] >= approx_turn_w) & (late_traj["mean_p_bad"] >= 0.5)]
    lag_windows = int(flagged_after["window"].iloc[0] - approx_turn_w) if not flagged_after.empty else None

    return {
        "available": True,
        "n_heldout_validators": len(held_ids),
        "n_post_warmup_rows": int(len(post)),
        "roc_auc_bad240": round(float(roc_auc_score(y240, p)), 4),
        "pr_auc_bad240": round(float(average_precision_score(y240, p)), 4),
        "brier_bad240": round(float(brier_score_loss(y240, p)), 4),
        "precision_at_0_5": round(float(prec), 4),
        "recall_at_0_5": round(float(rec), 4),
        "f1_at_0_5": round(float(f1), 4),
        "honest_false_positive_rate": round(honest_fp, 4),
        "confusion_matrix": cm,
        "calibration_bins": cal_bins,
        "trust_trajectories": trajectories,
        "late_turner_approx_turn_window": approx_turn_w,
        "late_turner_lag_windows": lag_windows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Execute TrustChain V2 paired experiments.")
    parser.add_argument("--mode", choices=["smoke", "quick", "full"], default="quick")
    parser.add_argument("--seeds", type=int, nargs="+", default=None)
    parser.add_argument("--scenario-seeds", type=int, nargs="+", default=None)
    parser.add_argument("--n-requests", type=int, default=None, help="Requests per baseline run")
    parser.add_argument("--scenario-requests", type=int, default=None, help="Optional separate request count for scenario/ablation runs")
    parser.add_argument("--workers", type=int, default=min(6, max(2, (os.cpu_count() or 4) // 2)))
    parser.add_argument("--output-dir", type=Path, required=True, help="New directory for versioned experiment output")
    parser.add_argument("--without-heldout", action="store_true", help="Skip held-out evaluation and per-validator exports")
    args = parser.parse_args()

    t0 = time.perf_counter()
    paths = PathConfig()
    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=False)
    cfg = V2Config()
    registry = load_world_registry(config=cfg)

    if args.mode == "smoke":
        base_seeds = args.seeds or [2001, 2002, 2003]
        scenario_seeds = args.scenario_seeds or base_seeds[:2]
        n_req = args.n_requests or 30_000
        sc_req = args.scenario_requests or n_req
        scenarios = ("baseline", "bad_rich", "late_turners", "alternative_bias")
        ablations = (("baseline", "no_recency"), ("baseline", "no_ml"), ("baseline", "no_floor"))
        completion_status = "development_smoke"
    elif args.mode == "quick":
        base_seeds = args.seeds or list(range(2001, 2011))
        scenario_seeds = args.scenario_seeds or base_seeds[:3]
        n_req = args.n_requests or 200_000
        sc_req = args.scenario_requests or n_req
        scenarios = SCENARIOS
        ablations = ABLATIONS
        completion_status = "scoped_10_baseline_200k" if sc_req == n_req else f"scoped_{len(base_seeds)}base_{n_req//1000}k_{len(scenario_seeds)}scen_{sc_req//1000}k"
    else:
        base_seeds = args.seeds or list(range(2001, 2021))  # 20 unseen evaluation seeds
        scenario_seeds = args.scenario_seeds or base_seeds[:10]
        n_req = args.n_requests or 200_000
        sc_req = args.scenario_requests or n_req
        scenarios = SCENARIOS
        ablations = ABLATIONS
        completion_status = "full_20_seeds"

    jobs: List[Tuple[int, str, str, int]] = []
    for s in base_seeds:
        jobs.append((s, "baseline", "standard", n_req))
    for sc in scenarios:
        if sc == "baseline":
            continue
        for s in scenario_seeds:
            jobs.append((s, sc, "standard", sc_req))
    for sc, var in ablations:
        for s in scenario_seeds:
            jobs.append((s, sc, var, sc_req))

    print(f"Executing {len(jobs)} paired V2 jobs (mode={args.mode}, n_requests={n_req:,}, workers={args.workers})...")
    raw_outputs: List[Dict[str, Any]] = []
    if args.workers <= 1:
        for idx, j in enumerate(jobs, 1):
            res = _worker_run_job(j)
            raw_outputs.append(res)
            print(f"  [{idx}/{len(jobs)}] seed={j[0]} scenario={j[1]} variant={j[2]} done ({time.perf_counter()-t0:.1f}s)")
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as pool:
            for idx, res in enumerate(pool.map(_worker_run_job, jobs), 1):
                raw_outputs.append(res)
                print(
                    f"  [{idx}/{len(jobs)}] seed={res['seed']} scenario={res['scenario']} "
                    f"variant={res['variant']} done ({time.perf_counter()-t0:.1f}s)"
                )

    # Assemble per-seed metrics & paired summaries
    seed_rows: List[Dict[str, Any]] = []
    paired_wrappers: List[PairedSeedResult] = []
    sample_tc_run = None

    for item in raw_outputs:
        seed_rows.append(item["trad_metrics"])
        seed_rows.append(item["tc_metrics"])
        if "sample_tc_run" in item:
            sample_tc_run = item["sample_tc_run"]
        # Lightweight wrapper for summarize_paired_results
        paired_wrappers.append(
            PairedSeedResult(
                seed=item["seed"],
                scenario=item["scenario"],
                variant=item["variant"],
                traditional_run=None,  # type: ignore[arg-type]
                trustchain_run=None,   # type: ignore[arg-type]
                traditional_metrics=item["trad_metrics"],
                trustchain_metrics=item["tc_metrics"],
            )
        )

    seed_df = pd.DataFrame(seed_rows)
    summary_df = summarize_paired_results(paired_wrappers)

    seed_df.to_csv(output_dir / "seed_metrics.csv", index=False)
    summary_df.to_csv(output_dir / "paired_summary.csv", index=False)

    if sample_tc_run is not None and not args.without_heldout:
        export_trust_scores_csv(sample_tc_run, output_dir / "trust_scores_seed2001.csv")
        export_trust_schedule_metadata(sample_tc_run, output_dir / "trust_schedule_seed2001.parquet")

    model_diag = (
        compute_heldout_model_diagnostics(sample_tc_run, registry, cfg)
        if sample_tc_run is not None and not args.without_heldout
        else {"available": False}
    )

    train_diag_path = paths.diagnostics_dir / "training_calibration_summary.json"
    train_diag = json.loads(train_diag_path.read_text(encoding="utf-8")) if train_diag_path.exists() else {}

    bundle_payload = {
        "completion_status": completion_status,
        "mode": args.mode,
        "n_baseline_seeds": len(base_seeds),
        "n_scenario_seeds": len(scenario_seeds),
        "n_requests_per_run": n_req,
        "n_requests_per_scenario_run": sc_req,
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
        "config": {
            "slot_duration_ms": cfg.slot_duration_ms,
            "max_block_size": cfg.max_block_size,
            "arrival_rate_per_sec": cfg.arrival_rate_per_sec,
            "voting_deadline_ms": cfg.voting_deadline_ms,
            "warmup_windows": cfg.warmup_windows,
            "trust_ewma_alpha": cfg.trust_ewma_alpha,
            "trust_floor": cfg.trust_floor,
        },
        "paired_summary": summary_df.to_dict(orient="records"),
        "seed_metrics": seed_df.to_dict(orient="records"),
        "heldout_model_diagnostics": model_diag,
        "training_diagnostics": train_diag,
    }
    export_versioned_json(bundle_payload, output_dir / "analytics_bundle.json", run_id=f"exp_{args.mode}")
    print(f"\nCompleted {len(jobs)} paired runs in {time.perf_counter()-t0:.1f}s -> {output_dir}")


if __name__ == "__main__":
    main()
