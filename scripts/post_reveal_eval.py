"""Restricted Post-Reveal Evaluation Script (Authorized Reveal Only).

Verifies the committed SHA-256 hash of data/private/sealed/answer_sheet.csv,
computes per-cohort TP/FP/TN/FN and precision-recall summaries strictly on
the 300 held-out test validators (plus all 1,000), and never alters the seal.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, precision_recall_curve, roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trustchain.config import PathConfig
from trustchain.validators import load_held_out_ids, load_sealed_for_authorized_reveal, verify_sealed_hash


def main() -> None:
    parser = argparse.ArgumentParser(description="Restricted post-reveal evaluation against sealed answer sheet.")
    parser.add_argument("--scores", type=str, default=None, help="Path to exported trust_scores.csv")
    parser.add_argument("--authorize-reveal", action="store_true", help="Explicit authorization to open sealed sheet")
    args = parser.parse_args()

    paths = PathConfig()
    ok, comp, exp = verify_sealed_hash()
    print(f"Sealed SHA-256 check: ok={ok} (hash={comp})")
    if not ok:
        sys.exit(1)

    if not args.authorize_reveal:
        print("Reveal not authorized (pass --authorize-reveal to open sealed/answer_sheet.csv). Reporting pending.")
        sys.exit(0)

    scores_path = Path(args.scores) if args.scores else (paths.experiments_dir / "trust_scores_seed2001.csv")
    if not scores_path.exists():
        print(f"Scores file not found: {scores_path}")
        sys.exit(1)

    sealed = load_sealed_for_authorized_reveal(authorized=True)
    scores = pd.read_csv(scores_path)
    held_ids = load_held_out_ids()

    # Evaluate post-warmup (window >= 12) on held-out validators
    post = scores[(scores["window"] >= 12) & (scores["validator_id"].isin(held_ids))].copy()
    merged = post.merge(sealed, on="validator_id", how="left")
    merged["flagged"] = merged["p_bad"] >= 0.5

    cohorts = []
    for beh, sub in merged.groupby("behavior_type"):
        y240 = sub["is_bad_240"].astype(int).to_numpy()
        y200 = sub["is_bad_200"].astype(int).to_numpy()
        flg = sub["flagged"].astype(int).to_numpy()
        tp = int(np.sum((flg == 1) & (y240 == 1)))
        fp = int(np.sum((flg == 1) & (y240 == 0)))
        tn = int(np.sum((flg == 0) & (y240 == 0)))
        fn = int(np.sum((flg == 0) & (y240 == 1)))
        cohorts.append(
            {
                "behavior_type": str(beh),
                "n_validators": int(sub["validator_id"].nunique()),
                "mean_p_bad": round(float(sub["p_bad"].mean()), 4),
                "flag_rate": round(float(sub["flagged"].mean()), 4),
                "tp_bad240": tp,
                "fp_bad240": fp,
                "tn_bad240": tn,
                "fn_bad240": fn,
                "is_bad_200": bool(y200[0]),
                "is_bad_240": bool(y240[0]),
            }
        )

    y_all = merged["is_bad_240"].astype(int).to_numpy()
    p_all = merged["p_bad"].to_numpy()
    prec_curve, rec_curve, _ = precision_recall_curve(y_all, p_all)
    report = {
        "sealed_sha256": comp,
        "held_out_validators": len(held_ids),
        "roc_auc_bad240": round(float(roc_auc_score(y_all, p_all)), 4),
        "pr_auc_bad240": round(float(average_precision_score(y_all, p_all)), 4),
        "cohorts": cohorts,
        "pr_curve_points": [
            {"precision": round(float(pr), 4), "recall": round(float(rc), 4)}
            for pr, rc in zip(prec_curve[:: max(1, len(prec_curve) // 25)], rec_curve[:: max(1, len(rec_curve) // 25)])
        ],
    }
    out_path = paths.diagnostics_dir / "post_reveal_report.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
