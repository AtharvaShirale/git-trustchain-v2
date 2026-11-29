import pytest
import pandas as pd
import numpy as np
from pathlib import Path
from score_validators import compute_trust_scores_from_windows
from check_scores import validate_scores_file, run_leakage_test

def test_scorer_and_check_scores(tmp_path):
    import os
    here = Path(__file__).resolve().parent
    candidates = [
        Path(os.environ.get("TRUSTCHAIN_REPO", "")) / "outputs" / "sample_experiment" / "windows.parquet",
        here.parent / "Sarthak's Work" / "outputs" / "sample_experiment" / "windows.parquet",
        here / "data" / "windows.parquet",
    ]
    windows_path = next((c for c in candidates if c.exists()), None)
    if windows_path is None:
        pytest.skip("windows.parquet not found; pass TRUSTCHAIN_REPO or ship data/windows.parquet")

    windows_df = pd.read_parquet(windows_path)
    # Take first 3 windows
    sub_df = windows_df[windows_df["window"] < 3].copy()
    
    scores = compute_trust_scores_from_windows(sub_df)
    out_csv = tmp_path / "test_trust_scores.csv"
    scores.to_csv(out_csv, index=False)

    assert validate_scores_file(out_csv, expected_rows_per_window=1000)

def test_causal_leakage():
    assert run_leakage_test()
