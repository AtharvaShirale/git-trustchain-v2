"""High-speed, resumable 1,000,000-round (10 lakh) TrustChain vs PoS experiment & CSV exporter.

Designed to run standalone (e.g., from VS Code terminal) outside OneDrive sync overhead:
- Clones the retained round-10,000 warm-up database (`data/experiment.sqlite3`) into a local
  output directory (default: `C:\\TrustChain_Runs\\v4_1m`) without modifying the original DB.
- Covers 100% of all 300 x 299 = 89,700 ordered account pairs (both A->B and B->A) with BOTH
  valid and invalid proposals, preserving 5.0% account-7 traffic (15% invalid) and 10.0% overall
  invalidity (90.0% valid) deterministically.
- Votes once per round using the 1,000 sealed validators; selects PoS proposer (stake-weighted)
  and TrustChain proposer (stake * prior_trust weighted) for side-by-side comparison; settles
  funds via TrustChain only.
- Scores all 1,000 validators with the active ML model after EVERY transaction and upgrades the
  model periodically (`--retrain-every 10000`, sliding window `--max-live-snapshots 2000`) using
  all CPU cores.
- Exports full CSV reports cleanly in 1,000-round atomic batches so Ctrl+C + re-run resumes
  cleanly without duplicating rows.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import shutil
import time
import warnings
from pathlib import Path
from typing import Dict, List, Optional, Tuple

os.environ.setdefault("OMP_NUM_THREADS", str(os.cpu_count() or 8))

import joblib
import numpy as np
import sklearn
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import brier_score_loss, roc_auc_score
from threadpoolctl import threadpool_limits

from core.fast_obs import FastObservationRunner
from core.experiment import BankState, pack_arrays, tally, unpack_arrays
from core.ml_bundle import OfflineTrustModelBundle, PlattCalibrator, install_offline_module_aliases
from core.retraining import FEATURES, MANIFEST, SNAPSHOT_INTERVAL, archive, archived_features


ROOT = Path(__file__).resolve().parent
DEFAULT_OUT_DIR = Path(r"C:\TrustChain_Runs\v4_1m")
DEFAULT_SOURCE_DB = ROOT / "data" / "experiment.sqlite3"
V2_MODEL_PATH = ROOT / "models" / "trustchain_histgb_v2.joblib"
V4_STARTER_PATH = ROOT / "models" / "trustchain_v4.joblib"


def build_all_pairs_schedule(
    total_rounds: int,
    n_companies: int,
    target_account: int,
    target_percent: float,
    min_amount: float,
    max_amount: float,
    seed: int,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Build deterministic schedule covering ALL n_companies*(n_companies-1) directed pairs.

    Every directed pair (sender, receiver) with sender != receiver receives both valid
    and invalid proposals when total_rounds >= 2 * n_companies * (n_companies - 1).
    """
    rng = np.random.default_rng(seed)

    # Enumerate all ordered pairs (sender != receiver)
    all_pairs: List[Tuple[int, int]] = [
        (s, r) for s in range(n_companies) for r in range(n_companies) if s != r
    ]
    target_pairs = [(s, r) for (s, r) in all_pairs if s == target_account or r == target_account]
    ordinary_pairs = [(s, r) for (s, r) in all_pairs if s != target_account and r != target_account]

    n_target_tx = round(total_rounds * target_percent / 100.0)
    n_ord_tx = total_rounds - n_target_tx

    # Allocate target_pairs (each gets ~n_target_tx / len(target_pairs) txs, 15% invalid overall)
    t_base = n_target_tx // len(target_pairs)
    t_rem = n_target_tx % len(target_pairs)
    t_perm = rng.permutation(len(target_pairs))
    t_counts = np.full(len(target_pairs), t_base, dtype=np.int32)
    t_counts[t_perm[:t_rem]] += 1

    # Allocate ordinary_pairs evenly across all 89,102 pairs
    o_base = n_ord_tx // len(ordinary_pairs)
    o_rem = n_ord_tx % len(ordinary_pairs)
    o_perm = rng.permutation(len(ordinary_pairs))
    o_counts = np.full(len(ordinary_pairs), o_base, dtype=np.int32)
    o_counts[o_perm[:o_rem]] += 1

    senders = np.empty(total_rounds, dtype=np.int16)
    receivers = np.empty(total_rounds, dtype=np.int16)
    valids = np.ones(total_rounds, dtype=bool)

    pos = 0
    # 1) Account-7 pairs: 15% invalid overall
    n_target_invalid = round(n_target_tx * 0.15)
    target_inv_alloc = np.zeros(len(target_pairs), dtype=np.int32)
    if n_target_tx >= 2 * len(target_pairs) and n_target_invalid >= len(target_pairs):
        base_inv = n_target_invalid // len(target_pairs)
        rem_inv = n_target_invalid % len(target_pairs)
        target_inv_alloc[:] = base_inv
        target_inv_alloc[rng.permutation(len(target_pairs))[:rem_inv]] += 1
    elif n_target_invalid > 0:
        active_t = np.flatnonzero(t_counts > 0)
        chosen_t = rng.choice(active_t, size=min(n_target_invalid, len(active_t)), replace=False)
        target_inv_alloc[chosen_t] = 1

    for idx, (s, r) in enumerate(target_pairs):
        c = int(t_counts[idx])
        inv = min(c - 1 if c >= 2 else c, int(target_inv_alloc[idx]))
        senders[pos : pos + c] = s
        receivers[pos : pos + c] = r
        valids[pos : pos + inv] = False
        pos += c

    # 2) Ordinary pairs: when total_rounds covers all pairs >=2x, guarantee >=1 invalid + >=1 valid
    # per pair while hitting 10.0% total invalid across total_rounds; otherwise allocate ~10% invalid.
    total_invalid_target = round(total_rounds * 0.10)
    n_ord_invalid = max(0, total_invalid_target - int(target_inv_alloc.sum()))
    ord_inv_alloc = np.zeros(len(ordinary_pairs), dtype=np.int32)
    if n_ord_tx >= 2 * len(ordinary_pairs):
        n_ord_invalid = max(len(ordinary_pairs), n_ord_invalid)
        ord_inv_alloc[:] = 1
        extra_inv = n_ord_invalid - len(ordinary_pairs)
        if extra_inv > 0:
            eligible = np.flatnonzero(o_counts >= 3)
            chosen = rng.choice(eligible, size=min(extra_inv, len(eligible)), replace=False)
            ord_inv_alloc[chosen] += 1
    elif n_ord_invalid > 0:
        active_o = np.flatnonzero(o_counts > 0)
        chosen = rng.choice(active_o, size=min(n_ord_invalid, len(active_o)), replace=False)
        ord_inv_alloc[chosen] = 1

    for idx, (s, r) in enumerate(ordinary_pairs):
        c = int(o_counts[idx])
        inv = min(c - 1 if c >= 2 else c, int(ord_inv_alloc[idx]))
        senders[pos : pos + c] = s
        receivers[pos : pos + c] = r
        valids[pos : pos + inv] = False
        pos += c

    assert pos == total_rounds

    # Deterministic global permutation so rounds mix all 300 accounts & valid/invalid evenly
    order = rng.permutation(total_rounds)
    senders = senders[order]
    receivers = receivers[order]
    valids = valids[order]
    amounts = rng.integers(int(min_amount), int(max_amount) + 1, size=total_rounds, dtype=np.int32)
    tx_seeds = rng.integers(1, 2**31 - 1, size=total_rounds, dtype=np.int64)
    u_pos = rng.random(total_rounds)
    u_tc = rng.random(total_rounds)
    return senders, receivers, valids, amounts, tx_seeds, u_pos, u_tc


def fast_retrain(
    state: BankState,
    round_number: int,
    max_live_snapshots: int,
) -> Tuple[OfflineTrustModelBundle, dict]:
    """Fit & calibrate an upgraded V4 bundle using all CPU cores + sliding live snapshot cap."""
    t0 = time.perf_counter()
    tm = state.trust_model
    names = tm._ml_bundle.feature_names
    fold = max(0, round_number // 1000 - 1) % 10

    fit_x, fit_y, cal_x, cal_y = [], [], [], []
    for number, (features, labels, folds) in enumerate(archive(MANIFEST), start=1):
        selected = folds == fold
        xs, ys = (cal_x, cal_y) if number == 5 else (fit_x, fit_y)
        xs.append(features[selected])
        ys.append(labels[selected])

    archive_fit_rows = len(np.concatenate(fit_y))
    archive_cal_rows = len(cal_y[0])

    labels = (state.roles != "honest").astype(np.uint8)
    calibration = np.zeros(len(labels), dtype=bool)
    rng = np.random.default_rng(42)
    for role in np.unique(state.roles):
        ids = rng.permutation(np.flatnonzero(state.roles == role))
        calibration[ids[::5]] = True

    if max_live_snapshots > 0:
        rows = state.db.execute(
            "SELECT features FROM (SELECT id, features FROM training_windows ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
            (max_live_snapshots,),
        ).fetchall()
    else:
        rows = state.db.execute("SELECT features FROM training_windows ORDER BY id ASC").fetchall()

    for (blob,) in rows:
        x_snap = unpack_arrays(blob)["x"]
        fit_x.append(x_snap[~calibration])
        fit_y.append(labels[~calibration])
        cal_x.append(x_snap[calibration])
        cal_y.append(labels[calibration])

    x = np.concatenate(fit_x)
    y = np.concatenate(fit_y)
    cx = np.concatenate(cal_x)
    cy = np.concatenate(cal_y)

    weights = np.ones(len(y))
    if len(y) > archive_fit_rows:
        weights[archive_fit_rows:] = archive_fit_rows / (len(y) - archive_fit_rows)
    cw = np.ones(len(cy))
    if len(cy) > archive_cal_rows:
        cw[archive_cal_rows:] = archive_cal_rows / (len(cy) - archive_cal_rows)

    estimator = HistGradientBoostingClassifier(
        max_iter=120,
        learning_rate=0.06,
        max_leaf_nodes=31,
        min_samples_leaf=30,
        l2_regularization=1.0,
        class_weight="balanced",
        early_stopping=False,
        random_state=42,
    )
    with threadpool_limits(limits=None), sklearn.config_context(assume_finite=True):
        estimator.fit(x, y, sample_weight=weights)
        calibrator = PlattCalibrator()
        calibrator.fit(estimator.predict_proba(cx)[:, 1], cy, sample_weight=cw)

    bundle = OfflineTrustModelBundle(
        model_version=f"edi-v4-r{round_number:07d}",
        schema_version="2.0",
        target_name="unreliable_validator",
        feature_names=names,
        calibration_method="platt_sigmoid",
        estimator=estimator,
        calibrator=calibrator,
        metadata={
            "sklearn_version": sklearn.__version__,
            "round": round_number,
            "archive_fold": fold,
            "archive_fit_rows": archive_fit_rows,
            "archive_calibration_rows": archive_cal_rows,
            "live_snapshots_used": len(rows),
            "live_fit_rows": len(y) - archive_fit_rows,
            "live_calibration_rows": len(cy) - archive_cal_rows,
            "live_labels": "offline simulator role; honest=0, simulated unreliable roles=1",
        },
    )

    probe = np.asarray(bundle.predict_p_bad(state.obs.matrix(names, state.cfg.base_features)))
    if probe.shape != state.trust.shape or not np.all(np.isfinite(probe) & (probe >= 0) & (probe <= 1)):
        raise ValueError("Retrained model failed its prediction check.")

    buf = io.BytesIO()
    joblib.dump(bundle, buf)
    state.db.execute("INSERT OR REPLACE INTO models VALUES(?, ?)", (round_number, buf.getvalue()))
    tm._ml_bundle = bundle
    tm._ml_version = bundle.model_version
    state.active_model_round = round_number

    elapsed = time.perf_counter() - t0
    return bundle, {"retrain_sec": round(elapsed, 3), **bundle.metadata}


def evaluate_bundle(bundle: OfflineTrustModelBundle, dev_x: np.ndarray, dev_y: np.ndarray) -> dict:
    with threadpool_limits(limits=None), sklearn.config_context(assume_finite=True):
        probs = bundle.predict_p_bad(dev_x)
    return {
        "dev_acc": round(float(((probs >= 0.5) == dev_y).mean()), 6),
        "dev_auc": round(float(roc_auc_score(dev_y, probs)), 6),
        "dev_brier": round(float(brier_score_loss(dev_y, probs)), 6),
    }


def draw_proposer_idx(cdf: np.ndarray, u: float) -> int:
    idx = int(np.searchsorted(cdf, u, side="right"))
    return min(idx, len(cdf) - 1)


def vote_str(code: int) -> str:
    return "yes" if code == 1 else ("no" if code == -1 else "Null")


def prepare_workspace_db(source_db: Path, target_db: Path) -> None:
    if target_db.exists():
        return
    if not source_db.exists():
        raise FileNotFoundError(f"Source warm-up database not found: {source_db}")
    target_db.parent.mkdir(parents=True, exist_ok=True)
    for ext in ("", "-wal", "-shm"):
        src = Path(str(source_db) + ext)
        if src.exists():
            shutil.copy2(src, Path(str(target_db) + ext))


def _trim_csv_to_round(csv_path: Path, max_global_round: int, round_col_idx: int) -> None:
    """Ensure idempotent CSV resume if an earlier run crashed mid-batch."""
    if not csv_path.exists():
        return
    tmp = csv_path.with_suffix(".trim.tmp")
    with open(csv_path, "r", newline="", encoding="utf-8") as fin, open(
        tmp, "w", newline="", encoding="utf-8"
    ) as fout:
        reader = csv.reader(fin)
        writer = csv.writer(fout)
        header = next(reader, None)
        if header is not None:
            writer.writerow(header)
            for row in reader:
                if row and int(row[round_col_idx]) <= max_global_round:
                    writer.writerow(row)
    tmp.replace(csv_path)


def run_experiment(
    *,
    rounds: int,
    out_dir: Path,
    source_db: Path,
    seed: int,
    target_percent: float,
    retrain_every: int,
    max_live_snapshots: int,
    commit_every: int,
    votes_chunk_size: int,
    store_sqlite_rounds: bool,
    progress_every: int,
    stop_after: Optional[int] = None,
) -> dict:
    install_offline_module_aliases()
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "research_1m.sqlite3"
    prepare_workspace_db(source_db, db_path)

    state = BankState(database=db_path)
    state.initialize()

    try:
        state.db.execute("BEGIN IMMEDIATE")
        try:
            state._sync()
            if state.at < 10_000:
                raise ValueError(
                    f"Database is at round {state.at}; run the 10,000-round warm-up first."
                )
            prior = state.db.execute("SELECT value FROM settings WHERE key='research_1m'").fetchone()
            cfg_meta = {
                "rounds": rounds,
                "seed": seed,
                "target_percent": target_percent,
                "retrain_every": retrain_every,
                "max_live_snapshots": max_live_snapshots,
                "all_pairs": True,
            }
            if prior:
                saved = json.loads(prior[0])
                for k, v in cfg_meta.items():
                    if saved.get(k) != v:
                        raise ValueError(
                            f"Saved run uses different setting {k}={saved.get(k)} (requested {v}). "
                            "Use a new --output-dir for different settings."
                        )
                start_round = int(saved["start_round"])
            else:
                start_round = int(state.at)
                saved = {**cfg_meta, "start_round": start_round}
                state.db.execute(
                    "INSERT INTO settings VALUES('research_1m', ?)",
                    (json.dumps(saved, sort_keys=True),),
                )
            state.db.commit()
        except BaseException:
            state.db.rollback()
            raise

        target_end = start_round + rounds
        if state.at >= target_end:
            print(f"Run already completed at round {state.at} (target {target_end}).")
            return {"status": "already_completed", "at": state.at}
        loop_end = target_end if stop_after is None else min(target_end, state.at + stop_after)

        print(f"Building deterministic 100%-pair schedule ({rounds:,} rounds, seed={seed})...")
        senders, receivers, valids, amounts, tx_seeds, u_pos_arr, u_tc_arr = build_all_pairs_schedule(
            rounds,
            state.bank_cfg.n_companies,
            state.bank_cfg.target_company_id,
            target_percent,
            state.bank_cfg.min_amount,
            state.bank_cfg.max_amount,
            seed,
        )

        # Load dev_01 once for evaluating every model artifact cleanly
        dev_x, dev_y = archived_features(ROOT / "data" / "training" / "dev_01.parquet")

        summary_csv = out_dir / "transactions_summary.csv"
        disagree_csv = out_dir / "disagreements_and_account7.csv"
        models_csv = out_dir / "models_retraining.csv"
        trust_snap_csv = out_dir / "validator_trust_snapshots.csv"
        votes_dir = out_dir / "votes_matrix_parts"
        votes_dir.mkdir(parents=True, exist_ok=True)

        # Trim any partial uncommitted CSV rows beyond the durable SQLite state
        resumed = state.at > start_round
        if resumed:
            print(f"Resuming from checkpoint round {state.at} (completed {state.at - start_round:,}/{rounds:,})...")
            _trim_csv_to_round(summary_csv, state.at, 1)
            _trim_csv_to_round(disagree_csv, state.at, 1)
            _trim_csv_to_round(trust_snap_csv, state.at, 0)
            _trim_csv_to_round(models_csv, state.at, 0)
            # Trim only the active votes chunk covering state.at
            chunk_idx = (state.at - start_round - 1) // votes_chunk_size + 1
            for p in sorted(votes_dir.glob("votes_matrix_part_*.csv")):
                part_num = int(p.stem.split("_")[-1])
                if part_num > chunk_idx:
                    p.unlink()
                elif part_num == chunk_idx:
                    _trim_csv_to_round(p, state.at, 0)

        summary_headers = [
            "tx_id", "global_round", "phase", "seed", "sender", "receiver", "amount",
            "proposal_valid_input", "validity", "settled", "overdraft",
            "sender_balance", "receiver_balance",
            "pos_proposer_id", "pos_proposer_role", "pos_proposer_stake", "pos_proposer_vote",
            "pos_outcome", "pos_yes_share", "pos_no_share", "pos_yes_weight", "pos_no_weight",
            "pos_yes_votes", "pos_no_votes", "pos_null_votes",
            "tc_proposer_id", "tc_proposer_role", "tc_proposer_stake", "tc_proposer_trust",
            "tc_proposer_weight", "tc_proposer_vote",
            "tc_outcome", "tc_yes_share", "tc_no_share", "tc_yes_weight", "tc_no_weight",
            "tc_yes_votes", "tc_no_votes", "tc_null_votes",
            "model_version", "ml_scored_voters",
            "mean_honest_trust", "mean_biased_trust", "mean_always_yes_trust",
            "mean_always_no_trust", "mean_slow_trust", "mean_offline_trust",
        ]
        votes_headers = ["global_round"] + [f"v{i}" for i in range(state.cfg.n_validators)]
        trust_snap_headers = [
            "global_round", "v_id", "role", "raw_stake", "prior_trust", "weighted_stake", "model_version"
        ]
        models_headers = [
            "global_round", "model_version", "source", "archive_fold",
            "live_snapshots_used", "live_fit_rows", "live_calibration_rows",
            "dev_acc", "dev_auc", "dev_brier", "retrain_sec",
        ]

        # Record baseline models once at fresh start
        if not models_csv.exists():
            with open(models_csv, "w", newline="", encoding="utf-8") as mf:
                mw = csv.writer(mf)
                mw.writerow(models_headers)
                for label, path in [("legacy_v2", V2_MODEL_PATH), ("starter_v4", V4_STARTER_PATH)]:
                    if path.is_file():
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore")
                            b = joblib.load(path)
                        ev = evaluate_bundle(b, dev_x, dev_y)
                        mw.writerow([0, b.model_version, label, "", 0, 0, 0, ev["dev_acc"], ev["dev_auc"], ev["dev_brier"], 0.0])
                ev_cur = evaluate_bundle(state.trust_model._ml_bundle, dev_x, dev_y)
                meta_cur = state.trust_model._ml_bundle.metadata or {}
                mw.writerow([
                    start_round,
                    state.trust_model._ml_version,
                    "warmup_final",
                    meta_cur.get("archive_fold", ""),
                    100,
                    meta_cur.get("live_fit_rows", ""),
                    meta_cur.get("live_calibration_rows", ""),
                    ev_cur["dev_acc"],
                    ev_cur["dev_auc"],
                    ev_cur["dev_brier"],
                    0.0,
                ])

        # Open summary / disagree / trust_snap files
        s_mode = "a" if summary_csv.exists() else "w"
        d_mode = "a" if disagree_csv.exists() else "w"
        t_mode = "a" if trust_snap_csv.exists() else "w"

        fast_obs = FastObservationRunner(state.obs)
        role_masks = {
            r: (state.roles == r)
            for r in (
                "honest",
                "biased",
                "always_yes",
                "always_no",
                "honest_unreliable_slow",
                "honest_unreliable_offline",
            )
        }
        stake_cdf = np.cumsum(state.stake) / float(state.stake.sum())

        # Warm up Numba JIT + sklearn prediction path once before timing
        feature_names = state.trust_model._ml_bundle.feature_names
        base_features = state.cfg.base_features
        fee = float(state.bank_cfg.transfer_fee)
        bias_thresh = float(state.cfg.bias_flag_threshold)
        trust_floor = float(state.cfg.trust_floor)
        cold_pct = float(state.cfg.cold_start_percentile)
        target_acct = int(state.bank_cfg.target_company_id)

        print(f"Starting run from round {state.at + 1:,} to {target_end:,} (output: {out_dir})...")
        t_run_start = time.perf_counter()
        t_last_log = t_run_start
        rounds_at_start = state.at

        sum_buf: List[list] = []
        dis_buf: List[list] = []
        vote_buf: List[list] = []
        snap_buf: List[list] = []
        models_buf: List[list] = []

        current_chunk_idx = -1
        vf = None
        vw = None

        def open_vote_chunk(local_idx: int):
            nonlocal current_chunk_idx, vf, vw
            c_idx = local_idx // votes_chunk_size + 1
            if c_idx != current_chunk_idx:
                if vf is not None:
                    vf.close()
                c_path = votes_dir / f"votes_matrix_part_{c_idx:02d}.csv"
                exists = c_path.exists()
                vf = open(c_path, "a" if exists else "w", newline="", encoding="utf-8", buffering=1024 * 1024)
                vw = csv.writer(vf)
                if not exists:
                    vw.writerow(votes_headers)
                current_chunk_idx = c_idx

        with (
            open(summary_csv, s_mode, newline="", encoding="utf-8", buffering=1024 * 1024) as sf,
            open(disagree_csv, d_mode, newline="", encoding="utf-8", buffering=1024 * 1024) as df,
            open(trust_snap_csv, t_mode, newline="", encoding="utf-8", buffering=1024 * 1024) as tf,
            threadpool_limits(limits=None),
            sklearn.config_context(assume_finite=True),
        ):
            sw = csv.writer(sf)
            dw = csv.writer(df)
            tw = csv.writer(tf)
            if s_mode == "w":
                sw.writerow(summary_headers)
            if d_mode == "w":
                dw.writerow(summary_headers)
            if t_mode == "w":
                tw.writerow(trust_snap_headers)

            def flush_buffers() -> None:
                if sum_buf:
                    sw.writerows(sum_buf)
                    sum_buf.clear()
                if dis_buf:
                    dw.writerows(dis_buf)
                    dis_buf.clear()
                if vote_buf and vw is not None:
                    vw.writerows(vote_buf)
                    vote_buf.clear()
                if snap_buf:
                    tw.writerows(snap_buf)
                    snap_buf.clear()
                if models_buf:
                    with open(models_csv, "a", newline="", encoding="utf-8") as mf:
                        csv.writer(mf).writerows(models_buf)
                    models_buf.clear()
                sf.flush()
                df.flush()
                tf.flush()
                if vf is not None:
                    vf.flush()

            try:
                state.db.execute("BEGIN IMMEDIATE")
                for global_idx in range(state.at, loop_end):
                    local_idx = global_idx - start_round
                    open_vote_chunk(local_idx)

                    s_id = int(senders[local_idx])
                    r_id = int(receivers[local_idx])
                    amt = float(amounts[local_idx])
                    tx_seed = int(tx_seeds[local_idx])
                    prop_valid = bool(valids[local_idx])

                    cost = amt + fee
                    valid = bool(prop_valid and state.balances[s_id] >= cost)
                    votes, latency = state._votes(s_id, r_id, valid, tx_seed)

                    prior = state.trust.copy()
                    missing = state.scored == 0
                    if missing.any() and not missing.all():
                        saved_p = np.sort(prior[~missing])[::-1]
                        prior[missing] = max(0.7, saved_p[int(cold_pct / 100.0 * (len(saved_p) - 1))])

                    eff_weights = state.stake * prior
                    trad = tally(votes, state.stake)
                    tc = tally(votes, eff_weights)
                    settled = tc["outcome_label"] == "accepted"
                    global_round = global_idx + 1

                    # Seeded proposer selection for Old PoS (raw stake) vs TrustChain (stake * trust)
                    pos_prop = draw_proposer_idx(stake_cdf, float(u_pos_arr[local_idx]))
                    tc_cdf = np.cumsum(eff_weights) / float(eff_weights.sum())
                    tc_prop = draw_proposer_idx(tc_cdf, float(u_tc_arr[local_idx]))

                    after_sender = float(state.balances[s_id] - (cost if settled else 0.0))
                    after_recv = float(state.balances[r_id] + (amt if settled else 0.0))
                    overdraft = bool(settled and after_sender < 0.0)

                    # 1) Observe ballots & round outcome
                    fast_obs.observe(s_id, r_id, votes, latency, settled, overdraft, bias_thresh)

                    # 2) Call ML model after transaction
                    mat = state.obs.matrix(feature_names, base_features)
                    p_bad = np.asarray(state.trust_model._ml_bundle.predict_p_bad(mat), dtype=np.float64)
                    good = np.isfinite(p_bad) & (p_bad >= 0.0) & (p_bad <= 1.0)
                    pred = np.full(len(state.ids), np.nan, dtype=np.float64)
                    pred[good] = 1.0 - p_bad[good]
                    scored_voters = int(good.sum())

                    # 3) Upgrade trust scores for NEXT transaction
                    if good.all():
                        n_prev = state.scored
                        state.trust = np.maximum(trust_floor, (state.trust * n_prev + pred) / (n_prev + 1))
                        state.scored += 1
                    else:
                        n_prev = state.scored[good]
                        state.trust[good] = np.maximum(trust_floor, (state.trust[good] * n_prev + pred[good]) / (n_prev + 1))
                        state.scored[good] += 1

                    state.balances[s_id] = after_sender
                    state.balances[r_id] = after_recv
                    state.bank_counts[s_id] += 1
                    state.bank_counts[r_id] += 1
                    state.at = global_round

                    model_ver = state.trust_model._ml_version

                    if store_sqlite_rounds:
                        entry = {
                            "tx_id": global_round,
                            "seed": tx_seed,
                            "sender": s_id,
                            "receiver": r_id,
                            "amount": amt,
                            "timestamp": time.time(),
                            "sender_name": f"Company_{s_id}",
                            "receiver_name": f"Company_{r_id}",
                            "validity": valid,
                            "settled": settled,
                            "settlement_system": "trustchain",
                            "overdraft": overdraft,
                            "sender_balance": after_sender,
                            "receiver_balance": after_recv,
                            "sender_tx_count": int(state.bank_counts[s_id]),
                            "receiver_tx_count": int(state.bank_counts[r_id]),
                            "sender_trust": None,
                            "receiver_trust": None,
                            "participants_count": len(votes),
                            "traditional": {**trad, "proposer_id": pos_prop, "role": "comparison", "committed": False, "gating": False},
                            "trustchain": {**tc, "proposer_id": tc_prop, "role": "settlement", "committed": settled, "gating": True, "ml_scored_voters": scored_voters},
                            "ml_scored_voters": scored_voters,
                            "ml_error": None,
                            "model_version": model_ver,
                        }
                        arrays_blob = pack_arrays(vote=votes, latency=latency, prior=prior, prediction=pred)
                        state.db.execute(
                            "INSERT INTO rounds VALUES(?,?,?,?,?,?)",
                            (global_round, s_id, r_id, json.dumps(entry, allow_nan=False), arrays_blob, "research"),
                        )

                    # Record CSV rows
                    row_summary = [
                        local_idx + 1,
                        global_round,
                        "research",
                        tx_seed,
                        s_id,
                        r_id,
                        int(amt),
                        int(prop_valid),
                        int(valid),
                        int(settled),
                        int(overdraft),
                        round(after_sender, 2),
                        round(after_recv, 2),
                        pos_prop,
                        state.roles[pos_prop],
                        round(float(state.stake[pos_prop]), 4),
                        vote_str(int(votes[pos_prop])),
                        trad["outcome_label"],
                        round(trad["yes_share"], 6),
                        round(trad["no_share"], 6),
                        round(trad["yes_weight"], 4),
                        round(trad["no_weight"], 4),
                        trad["yes_votes"],
                        trad["no_votes"],
                        trad["null_votes"],
                        tc_prop,
                        state.roles[tc_prop],
                        round(float(state.stake[tc_prop]), 4),
                        round(float(prior[tc_prop]), 6),
                        round(float(eff_weights[tc_prop]), 4),
                        vote_str(int(votes[tc_prop])),
                        tc["outcome_label"],
                        round(tc["yes_share"], 6),
                        round(tc["no_share"], 6),
                        round(tc["yes_weight"], 4),
                        round(tc["no_weight"], 4),
                        tc["yes_votes"],
                        tc["no_votes"],
                        tc["null_votes"],
                        model_ver,
                        scored_voters,
                        round(float(state.trust[role_masks["honest"]].mean()), 6),
                        round(float(state.trust[role_masks["biased"]].mean()), 6),
                        round(float(state.trust[role_masks["always_yes"]].mean()), 6),
                        round(float(state.trust[role_masks["always_no"]].mean()), 6),
                        round(float(state.trust[role_masks["honest_unreliable_slow"]].mean()), 6),
                        round(float(state.trust[role_masks["honest_unreliable_offline"]].mean()), 6),
                    ]
                    sum_buf.append(row_summary)
                    if trad["outcome_label"] != tc["outcome_label"] or s_id == target_acct or r_id == target_acct:
                        dis_buf.append(row_summary)

                    vote_buf.append([global_round] + votes.tolist())

                    # Snapshot matrix every 100 rounds for retraining
                    if global_round % SNAPSHOT_INTERVAL == 0:
                        mat_f32 = state.obs.matrix(FEATURES, base_features).astype(np.float32)
                        state.db.execute(
                            "INSERT OR REPLACE INTO training_windows VALUES(?,?)",
                            (global_round, pack_arrays(x=mat_f32)),
                        )

                    # Snapshot per-validator trust every 1,000 rounds
                    if global_round % 1000 == 0:
                        for vid in range(state.cfg.n_validators):
                            snap_buf.append([
                                global_round,
                                vid,
                                state.roles[vid],
                                round(float(state.stake[vid]), 4),
                                round(float(prior[vid]), 6),
                                round(float(eff_weights[vid]), 4),
                                model_ver,
                            ])

                    # Periodic ML upgrade (retrain)
                    if retrain_every > 0 and global_round % retrain_every == 0:
                        new_bundle, rmeta = fast_retrain(state, global_round, max_live_snapshots)
                        ev = evaluate_bundle(new_bundle, dev_x, dev_y)
                        models_buf.append([
                            global_round,
                            new_bundle.model_version,
                            "retrained",
                            rmeta["archive_fold"],
                            rmeta["live_snapshots_used"],
                            rmeta["live_fit_rows"],
                            rmeta["live_calibration_rows"],
                            ev["dev_acc"],
                            ev["dev_auc"],
                            ev["dev_brier"],
                            rmeta["retrain_sec"],
                        ])

                    # Durable checkpoint + CSV flush
                    is_commit_point = (global_round % commit_every == 0) or (global_round == loop_end) or (
                        (local_idx + 1) % votes_chunk_size == 0
                    )
                    if is_commit_point:
                        flush_buffers()
                        snap = pack_arrays(
                            position=state.at,
                            balances=state.balances,
                            bank_counts=state.bank_counts,
                            trust=state.trust,
                            scored=state.scored,
                            **vars(state.obs),
                        )
                        state.db.execute("INSERT OR REPLACE INTO checkpoint VALUES(1,?,?)", (state.at, snap))
                        state.db.commit()
                        state.db.execute("BEGIN IMMEDIATE")

                    done = global_round - start_round
                    if done % progress_every == 0 or global_round == loop_end:
                        now = time.perf_counter()
                        elapsed = now - t_run_start
                        ran_now = global_round - rounds_at_start
                        rate = ran_now / elapsed if elapsed > 0 else 0.0
                        eta_min = (target_end - global_round) / rate / 60.0 if rate > 0 else 0.0
                        print(
                            f"[{done:,}/{rounds:,}] round={global_round:,} | {rate:.1f} tx/s | "
                            f"elapsed={elapsed/60:.1f}m | ETA={eta_min:.1f}m | model={state.trust_model._ml_version}",
                            flush=True,
                        )
                        t_last_log = now

                state.db.commit()
            except BaseException:
                state.db.rollback()
                raise
            finally:
                if vf is not None:
                    vf.close()

        if state.at < target_end:
            print(f"\nPaused at round {state.at:,} ({state.at - start_round:,}/{rounds:,} done). Re-run to resume.")
            return {"status": "paused", "at": state.at}

        # Write final validator summary, doubt list, and experiment report summary
        final_val_csv = out_dir / "validator_final_summary.csv"
        with open(final_val_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([
                "v_id", "role", "raw_stake", "final_trust", "final_weighted_stake",
                "total_yes", "total_no", "total_null", "agree_accept", "agree_reject",
                "disagree", "uptime", "bias_score_max", "bias_n_flagged",
            ])
            final_mat = state.obs.matrix(FEATURES, base_features)
            for vid in range(state.cfg.n_validators):
                c = state.obs.counts[:, vid]
                w.writerow([
                    vid,
                    state.roles[vid],
                    round(float(state.stake[vid]), 4),
                    round(float(state.trust[vid]), 6),
                    round(float(state.stake[vid] * state.trust[vid]), 4),
                    int(c[0]),
                    int(c[1]),
                    int(c[7]),
                    int(c[3]),
                    int(c[4]),
                    int(c[5]),
                    round(float(final_mat[vid, 0]), 6),
                    round(float(final_mat[vid, 7]), 4),
                    int(round(float(final_mat[vid, 8]))),
                ])

        doubt_pairs = state.obs.evidence(state.cfg.bias_flag_threshold)
        doubt_pairs.sort(key=lambda p: (-p["overdraft_approvals"], -p["excess_approval_score"], p["account"], p["validator"]))
        doubt_csv = out_dir / "doubt_list_final.csv"
        with open(doubt_csv, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([
                "account", "validator", "yes", "decided", "excess_approval_score",
                "disputed_yes", "disputed_decided", "overdraft_approvals",
            ])
            for p in doubt_pairs:
                w.writerow([
                    p["account"], p["validator"], p["yes"], p["decided"],
                    round(p["excess_approval_score"], 4),
                    p["disputed_yes"], p["disputed_decided"], p["overdraft_approvals"],
                ])

        # Compute aggregate report from transactions_summary.csv
        report = summarize_csv_report(summary_csv, doubt_pairs, state, start_round, rounds, seed, time.perf_counter() - t_run_start)
        report_path = out_dir / "experiment_report_summary.json"
        report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nCompleted! Reports written to: {out_dir}")
        print(json.dumps(report, indent=2))
        return report
    finally:
        state.close()


def summarize_csv_report(
    summary_csv: Path,
    doubt_pairs: List[dict],
    state: BankState,
    start_round: int,
    rounds: int,
    seed: int,
    elapsed_sec: float,
) -> dict:
    pairs_seen = set()
    valid_pairs = set()
    invalid_pairs = set()
    counts = {
        "total": 0,
        "valid": 0,
        "invalid_total": 0,
        "invalid_acct7": 0,
        "invalid_ordinary": 0,
        "pos_acc_tc_acc": 0,
        "pos_acc_tc_rej": 0,
        "pos_rej_tc_acc": 0,
        "pos_rej_tc_rej": 0,
        "invalid_acct7_pos_accepted": 0,
        "invalid_acct7_tc_rejected": 0,
        "pos_proposer_biased": 0,
        "tc_proposer_biased": 0,
    }
    with open(summary_csv, "r", newline="", encoding="utf-8") as f:
        r = csv.DictReader(f)
        for row in r:
            counts["total"] += 1
            s = int(row["sender"])
            rec = int(row["receiver"])
            val = row["validity"] == "1"
            pairs_seen.add((s, rec))
            if val:
                valid_pairs.add((s, rec))
                counts["valid"] += 1
            else:
                invalid_pairs.add((s, rec))
                counts["invalid_total"] += 1
                if s == 7 or rec == 7:
                    counts["invalid_acct7"] += 1
                else:
                    counts["invalid_ordinary"] += 1

            po = row["pos_outcome"]
            to = row["tc_outcome"]
            if po == "accepted" and to == "accepted":
                counts["pos_acc_tc_acc"] += 1
            elif po == "accepted" and to == "rejected":
                counts["pos_acc_tc_rej"] += 1
            elif po == "rejected" and to == "accepted":
                counts["pos_rej_tc_acc"] += 1
            else:
                counts["pos_rej_tc_rej"] += 1

            if (not val) and (s == 7 or rec == 7):
                if po == "accepted":
                    counts["invalid_acct7_pos_accepted"] += 1
                if to == "rejected":
                    counts["invalid_acct7_tc_rejected"] += 1

            if row["pos_proposer_role"] == "biased":
                counts["pos_proposer_biased"] += 1
            if row["tc_proposer_role"] == "biased":
                counts["tc_proposer_biased"] += 1

    return {
        "start_round": start_round,
        "end_round": state.at,
        "rounds_requested": rounds,
        "seed": seed,
        "elapsed_seconds": round(elapsed_sec, 2),
        "unique_directed_pairs_covered": len(pairs_seen),
        "pairs_with_valid": len(valid_pairs),
        "pairs_with_invalid": len(invalid_pairs),
        "pairs_with_both_valid_and_invalid": len(valid_pairs & invalid_pairs),
        "outcomes": counts,
        "doubt_pairs_count": len(doubt_pairs),
        "final_model_version": state.trust_model._ml_version,
        "final_mean_trust_by_role": {
            role: round(float(state.trust[state.roles == role].mean()), 6)
            for role in ("honest", "biased", "always_yes", "always_no", "honest_unreliable_slow", "honest_unreliable_offline")
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1_000_000, help="Total research transactions (default: 1,000,000)")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output folder for DB & CSVs")
    parser.add_argument("--source-db", type=Path, default=DEFAULT_SOURCE_DB, help="Seed warmed-up SQLite DB")
    parser.add_argument("--seed", type=int, default=20260206)
    parser.add_argument("--account-seven-percent", type=float, default=5.0)
    parser.add_argument("--retrain-every", type=int, default=10_000, help="Upgrade ML model every N rounds (default: 10,000)")
    parser.add_argument("--max-live-snapshots", type=int, default=2_000, help="Max recent 100-round snapshots used per retrain")
    parser.add_argument("--commit-every", type=int, default=1_000, help="SQLite checkpoint & CSV flush interval")
    parser.add_argument("--votes-chunk-size", type=int, default=100_000, help="Rows per chunked votes_matrix CSV")
    parser.add_argument("--store-sqlite-rounds", action="store_true", help="Also write all round blobs into SQLite (~12 GB extra)")
    parser.add_argument("--progress-every", type=int, default=10_000, help="Print progress every N rounds")
    parser.add_argument("--stop-after", type=int, default=None, help="Optional chunk limit before pausing cleanly")
    args = parser.parse_args()

    run_experiment(
        rounds=args.rounds,
        out_dir=args.output_dir,
        source_db=args.source_db,
        seed=args.seed,
        target_percent=args.account_seven_percent,
        retrain_every=args.retrain_every,
        max_live_snapshots=args.max_live_snapshots,
        commit_every=args.commit_every,
        votes_chunk_size=args.votes_chunk_size,
        store_sqlite_rounds=args.store_sqlite_rounds,
        progress_every=args.progress_every,
        stop_after=args.stop_after,
    )


if __name__ == "__main__":
    main()
