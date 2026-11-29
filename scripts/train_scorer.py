"""Offline Training & Grouped Out-of-Fold Calibration for TrustChain V2.

Generates fresh V2 stake-only training data across independent training seeds
(default 10 seeds x 200,000 requests), trains HistGradientBoostingClassifier ONLY
on the 700 permitted training validator IDs using dynamic Bad-240 reliability
labels (late turners: 0 pre-turn, 1 post-turn, excluding transition window),
evaluates Platt vs Isotonic calibration using validator-grouped OOF folds, and
saves the production model bundle + matched no-bias ablation bundle via Joblib.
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
from typing import Any, Dict, List, Tuple
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trustchain.config import BankConfig, PathConfig, V2Config
from trustchain.bank import ExogenousDemandGenerator
from trustchain.experiments import compute_run_metrics
from trustchain.features import add_causal_history_features
from trustchain.ml import (
    OfflineTrustScorer,
    fit_and_calibrate_offline_model,
    save_model_bundle,
)
from trustchain.simulation import SlotSimulatorV2
from trustchain.validators import load_train_labels_only, load_world_registry


def build_dynamic_training_rows(
    windows: List[pd.DataFrame],
    slot_records: list,
    registry,
    permitted_train_ids: set[int],
    n_requests: int,
    config: V2Config,
) -> pd.DataFrame:
    """Attach 27 causal history features and dynamic Bad-240 training labels.

    Late-turner transition rule:
      - Track exogenous request progress at the start and end of each window.
      - Before turn (< 0.30): late turner labeled 0 (reliable).
      - After turn (> 0.30): late turner labeled 1 (unreliable).
      - Window spanning 0.30 (mixed pre/post): excluded from training for late turners.
    """
    if not windows:
        return pd.DataFrame()

    raw_df = pd.concat(windows, ignore_index=True)
    hist_df = add_causal_history_features(raw_df, config=config)

    # Restrict strictly to the 700 permitted training validator IDs
    hist_df = hist_df[hist_df["validator_id"].isin(permitted_train_ids)].copy()

    # Map each window index to the slot range where it was collected
    window_end_slot: Dict[int, int] = {}
    for s in slot_records:
        for w_id in s.closed_windows_in_slot:
            window_end_slot[w_id] = s.slot_idx

    # Compute exogenous arrival progress per slot (independent of chain policy)
    total_arrival_slots = max(1.0, (n_requests / config.arrival_rate_per_sec) / (config.slot_duration_ms / 1000.0))

    late_mask = registry.is_biased & (registry.turn_fraction > 0.0)
    late_ids = set(registry.validator_id[late_mask].tolist())
    static_bad240_map = dict(zip(registry.validator_id.tolist(), registry.is_bad_240.astype(int).tolist()))

    keep_masks = np.ones(len(hist_df), dtype=bool)
    targets = np.zeros(len(hist_df), dtype=np.int64)

    win_col = hist_df["window"].to_numpy(dtype=np.int64)
    vid_col = hist_df["validator_id"].to_numpy(dtype=np.int64)

    # Precompute window start/end progress using closed slots
    sorted_w = sorted(window_end_slot.keys())
    w_bounds: Dict[int, Tuple[float, float]] = {}
    prev_slot = 0
    for w_id in sorted_w:
        end_slot = window_end_slot[w_id]
        p_start = min(1.0, prev_slot / total_arrival_slots)
        p_end = min(1.0, (end_slot + 1) / total_arrival_slots)
        w_bounds[w_id] = (p_start, p_end)
        prev_slot = end_slot + 1

    turn_frac = config.late_turn_fraction
    for idx in range(len(hist_df)):
        vid = int(vid_col[idx])
        w_id = int(win_col[idx])
        if vid in late_ids:
            p_start, p_end = w_bounds.get(w_id, (0.0, 0.0))
            if p_end < turn_frac:
                targets[idx] = 0
            elif p_start >= turn_frac:
                targets[idx] = 1
            else:
                # Transition window spans 0.30 boundary -> exclude mixed row
                keep_masks[idx] = False
        else:
            targets[idx] = static_bad240_map[vid]

    hist_df["target_bad_240"] = targets
    return hist_df[keep_masks].reset_index(drop=True)


def _generate_training_seed_worker(args_tuple: Tuple[int, int]) -> Tuple[int, int, pd.DataFrame, float]:
    seed, n_requests = args_tuple
    t_s = time.perf_counter()
    cfg = V2Config()
    b_cfg = BankConfig()
    registry = load_world_registry(config=cfg)
    public = registry.to_public()
    permitted_ids = set(load_train_labels_only(PathConfig().train_labels)["validator_id"].astype(int).tolist())

    reqs = ExogenousDemandGenerator(seed=seed, bank_config=b_cfg, sim_config=cfg).generate_requests(n_requests)
    sim = SlotSimulatorV2(
        registry=registry,
        public_table=public,
        requests=reqs,
        policy="traditional",
        seed=seed,
        scorer_mode="stake_only",
        config=cfg,
        bank_config=b_cfg,
    )
    res = sim.run_all()
    part = build_dynamic_training_rows(
        windows=res.windows,
        slot_records=res.slot_records,
        registry=registry,
        permitted_train_ids=permitted_ids,
        n_requests=n_requests,
        config=cfg,
    )
    part["train_seed"] = seed
    return seed, len(res.windows), part, time.perf_counter() - t_s


def _evaluate_alpha_on_dev_seed(
    bundle_27,
    dev_seed: int,
    n_requests: int,
    cfg: V2Config,
    b_cfg: BankConfig,
) -> List[Dict[str, Any]]:
    """Verify EWMA alpha sensitivity (0.20, 0.30, 0.40) strictly on a dev/train seed."""
    registry = load_world_registry(config=cfg)
    public = registry.to_public()
    reqs = ExogenousDemandGenerator(seed=dev_seed, bank_config=b_cfg, sim_config=cfg).generate_requests(n_requests)
    scorer = OfflineTrustScorer(bundle=bundle_27, config=cfg)

    out = []
    for alpha in (0.20, 0.30, 0.40):
        run = SlotSimulatorV2(
            registry=registry,
            public_table=public,
            requests=reqs,
            policy="trustchain",
            seed=dev_seed,
            scorer=scorer,
            scorer_mode="offline_ml",
            config=cfg,
            bank_config=b_cfg,
            alpha=alpha,
        ).run_all()
        m = compute_run_metrics(run, registry, config=cfg, include_hidden_eval=True)
        out.append(
            {
                "alpha": alpha,
                "dev_seed": dev_seed,
                "n_requests": n_requests,
                "m1_bad200_proposed_post_rate": round(float(m.get("m1_bad200_proposed_post_rate", 0.0)), 6),
                "m3_missed_or_empty_post_rate": round(float(m.get("m3_missed_or_empty_post_rate", 0.0)), 6),
                "m4_mean_inclusion_delay_ms": round(float(m.get("m4_mean_inclusion_delay_ms", 0.0)), 2),
                "m5_invalid_txs_post_rate": round(float(m.get("m5_invalid_txs_post_rate", 0.0)), 6),
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Train offline calibrated TrustChain V2 model.")
    parser.add_argument("--seeds", type=int, nargs="+", default=list(range(1001, 1011)), help="Training seeds (disjoint from test seeds)")
    parser.add_argument("--n-requests", type=int, default=200_000, help="External requests per training seed")
    parser.add_argument("--workers", type=int, default=min(6, max(2, (os.cpu_count() or 4) // 2)), help="Parallel worker processes")
    args = parser.parse_args()

    t0 = time.perf_counter()
    cfg = V2Config()
    b_cfg = BankConfig()
    paths = PathConfig()

    train_labels_df = load_train_labels_only(paths.train_labels)
    permitted_ids = set(train_labels_df["validator_id"].astype(int).tolist())
    assert len(permitted_ids) == 700, f"Expected 700 permitted train IDs, got {len(permitted_ids)}"

    all_train_parts: List[pd.DataFrame] = []
    print(f"Generating V2 stake-only training data across {len(args.seeds)} seeds x {args.n_requests:,} reqs (workers={args.workers})...")
    jobs = [(s, args.n_requests) for s in args.seeds]
    if args.workers <= 1 or len(jobs) == 1:
        for j in jobs:
            s, n_win, part, dt_s = _generate_training_seed_worker(j)
            all_train_parts.append(part)
            print(f"  Seed {s}: {n_win} windows, {len(part):,} training rows ({dt_s:.1f}s)", flush=True)
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=args.workers) as pool:
            for s, n_win, part, dt_s in pool.map(_generate_training_seed_worker, jobs):
                all_train_parts.append(part)
                print(f"  Seed {s}: {n_win} windows, {len(part):,} training rows ({dt_s:.1f}s)", flush=True)

    train_df = pd.concat(all_train_parts, ignore_index=True)
    print(f"\nTotal training dataset: {len(train_df):,} rows across {train_df['validator_id'].nunique()} permitted validators.")

    provenance = {
        "training_seeds": list(args.seeds),
        "n_requests_per_seed": args.n_requests,
        "selection_policy": "traditional_stake_only",
        "late_turner_dynamic_labeling": True,
        "transition_windows_excluded": True,
    }

    # 1. Primary 27-feature model
    feat_27 = list(cfg.history_features)
    bundle_27, metrics_27 = fit_and_calibrate_offline_model(
        train_df=train_df,
        feature_names=feat_27,
        target_col="target_bad_240",
        seed=42,
        n_splits=5,
        training_provenance=provenance,
        model_version="histgb_bad240_27f_v2.0",
    )
    sha_27 = save_model_bundle(bundle_27, paths.default_model_path)
    print("\n=== Primary 27-Feature Model (Bad-240, Grouped OOF Calibrated) ===")
    print(json.dumps(metrics_27, indent=2))
    print(f"Saved: {paths.default_model_path} (sha256={sha_27[:16]}...)")

    # 2. Matched 21-feature bias-free model for no_bias_features ablation
    feat_21 = [f for f in feat_27 if "bias_" not in f]
    bundle_21, metrics_21 = fit_and_calibrate_offline_model(
        train_df=train_df,
        feature_names=feat_21,
        target_col="target_bad_240",
        seed=42,
        n_splits=5,
        training_provenance=provenance,
        model_version="histgb_bad240_21f_nobias_v2.0",
    )
    nobias_path = paths.models_dir / "trustchain_histgb_nobias_v2.joblib"
    sha_21 = save_model_bundle(bundle_21, nobias_path)
    print("\n=== Matched 21-Feature No-Bias Ablation Model ===")
    print(json.dumps(metrics_21, indent=2))
    print(f"Saved: {nobias_path} (sha256={sha_21[:16]}...)")

    # 3. Verify EWMA alpha sensitivity strictly on a training/dev seed (never unseen eval seeds)
    alpha_req = min(args.n_requests, 60_000)
    alpha_sens = _evaluate_alpha_on_dev_seed(bundle_27, dev_seed=args.seeds[0], n_requests=alpha_req, cfg=cfg, b_cfg=b_cfg)
    print("\n=== Training-Seed EWMA Alpha Sensitivity (dev seed only) ===")
    print(json.dumps(alpha_sens, indent=2))

    # Save training diagnostics JSON (safe aggregate stats only, no held-out IDs/labels)
    diag_out = {
        "schema_version": cfg.schema_version,
        "elapsed_seconds": round(time.perf_counter() - t0, 2),
        "primary_model": {
            "path": str(paths.default_model_path.relative_to(paths.root)),
            "sha256": sha_27,
            "calibration_method": bundle_27.calibration_method,
            "feature_count": len(feat_27),
            "metrics": metrics_27,
        },
        "no_bias_ablation_model": {
            "path": str(nobias_path.relative_to(paths.root)),
            "sha256": sha_21,
            "calibration_method": bundle_21.calibration_method,
            "feature_count": len(feat_21),
            "metrics": metrics_21,
        },
        "alpha_sensitivity_dev_seed": alpha_sens,
        "provenance": provenance,
    }
    paths.diagnostics_dir.mkdir(parents=True, exist_ok=True)
    diag_path = paths.diagnostics_dir / "training_calibration_summary.json"
    diag_path.write_text(json.dumps(diag_out, indent=2), encoding="utf-8")
    print(f"\nSaved training diagnostics: {diag_path}")


if __name__ == "__main__":
    main()
