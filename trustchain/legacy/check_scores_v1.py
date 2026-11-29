#!/usr/bin/env python3
"""Validate trust_scores.csv schema and basic invariants, including causality/leakage testing."""

import csv
import sys
from pathlib import Path


def validate_scores_file(path: str | Path, expected_rows_per_window: int = 1000) -> bool:
    path = Path(path)
    if not path.exists():
        print(f"FILE NOT FOUND: {path}")
        return False

    required_columns = ["window", "validator_id", "p_bad"]
    errors = []
    rows = 0
    window_counts = {}

    with open(path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not set(required_columns).issubset(set(reader.fieldnames)):
            missing = set(required_columns) - set(reader.fieldnames or [])
            print(f"ERRORS in {path}: Missing columns {missing}")
            return False

        for row_idx, row in enumerate(reader, start=1):
            rows += 1
            try:
                w = int(row["window"])
                vid = int(row["validator_id"])
            except (ValueError, TypeError):
                errors.append(f"row {row_idx}: non-integer window or validator_id: {row}")
                continue

            try:
                p_str = row["p_bad"]
                if p_str is None or p_str == "" or p_str.lower() in ("nan", "null"):
                    errors.append(f"row {row_idx}: NaN or null p_bad")
                    continue
                p = float(p_str)
                if p < 0.0 or p > 1.0 or p != p:  # p != p checks NaN
                    errors.append(f"row {row_idx}: p_bad={p} out of [0, 1] range or NaN")
            except (ValueError, TypeError):
                errors.append(f"row {row_idx}: cannot parse p_bad as float: {row}")

            window_counts[w] = window_counts.get(w, 0) + 1

    if expected_rows_per_window:
        for w, count in sorted(window_counts.items()):
            if count != expected_rows_per_window:
                errors.append(f"Window {w} has {count} rows; expected exactly {expected_rows_per_window}")

    if errors:
        print(f"ERRORS in {path} ({len(errors)} found):")
        for e in errors[:20]:
            print(f"  - {e}")
        if len(errors) > 20:
            print(f"  ... and {len(errors) - 20} more errors")
        return False

    print(f"OK: {path} — {rows} rows across {len(window_counts)} windows, schema valid and clean.")
    return True


def run_leakage_test() -> bool:
    """Proves that scores for window w do not change when windows >= w are altered."""
    import pandas as pd
    import numpy as np
    from score_validators import compute_trust_scores_from_windows

    # Create dummy windows dataframe (5 windows, 1000 validators each)
    windows_list = []
    base_features = [
        "uptime", "latency_rel_mean", "latency_rel_p95", "approve_rate",
        "agree_accept", "agree_reject", "disagree_rate", "bias_score_max", "bias_n_flagged"
    ]
    rng = np.random.default_rng(42)
    for w in range(5):
        for v in range(1000):
            row = {"window": w, "validator_id": v}
            for f in base_features:
                row[f] = float(rng.uniform(0.1, 1.0))
            windows_list.append(row)

    df_orig = pd.DataFrame(windows_list)

    # Modified: perturb windows >= 3 drastically
    df_mod = df_orig.copy()
    mask = df_mod["window"] >= 3
    for f in base_features:
        df_mod.loc[mask, f] = 999.0

    scores_orig = compute_trust_scores_from_windows(df_orig)
    scores_mod = compute_trust_scores_from_windows(df_mod)

    # Merge on window and validator_id for windows < 3
    sub_orig = scores_orig[scores_orig["window"] < 3].sort_values(["window", "validator_id"])
    sub_mod = scores_mod[scores_mod["window"] < 3].sort_values(["window", "validator_id"])

    diff = np.abs(sub_orig["p_bad"].to_numpy() - sub_mod["p_bad"].to_numpy())
    max_diff = float(np.max(diff))

    if max_diff > 1e-9:
        print(f"LEAKAGE TEST FAILED: max_diff = {max_diff} > 0 for windows < 3 when windows >= 3 were modified.")
        return False

    print("OK: Leakage test PASSED (max_diff = 0.0 for windows < 3). Strict causality preserved.")
    return True


def main():
    if len(sys.argv) < 2:
        print("Usage: check_scores.py <trust_scores.csv> [--test-leakage]")
        sys.exit(1)

    target_file = sys.argv[1]
    ok = validate_scores_file(target_file)

    if "--test-leakage" in sys.argv:
        leakage_ok = run_leakage_test()
        ok = ok and leakage_ok

    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
