"""Scale & Memory Verification (T-S1): 1,000,000-request V2 benchmark."""

from __future__ import annotations

import argparse

import os
os.environ.setdefault("OMP_NUM_THREADS", "1")

import json
import sys
import time
import tracemalloc
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trustchain.config import BankConfig, PathConfig, V2Config
from trustchain.experiments import run_paired_seed
from trustchain.exports import sanitize_for_json
from trustchain.ml import OfflineTrustScorer


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-file", type=Path, required=True)
    args = parser.parse_args()
    if args.output_file.exists():
        parser.error("Choose a new output file to preserve previous scale measurements.")
    paths = PathConfig()
    cfg = V2Config()
    b_cfg = BankConfig()
    scorer = OfflineTrustScorer.load(paths.default_model_path, config=cfg)

    tracemalloc.start()
    t0 = time.perf_counter()
    res = run_paired_seed(
        seed=2099,
        scenario="baseline",
        n_requests=1_000_000,
        scorer=scorer,
        config=cfg,
        bank_config=b_cfg,
        include_hidden_eval=True,
    )
    elapsed_s = time.perf_counter() - t0
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    peak_gb = peak_bytes / (1024.0 ** 3)

    payload = {
        "n_requests": 1_000_000,
        "seed": 2099,
        "elapsed_seconds": round(elapsed_s, 2),
        "elapsed_minutes": round(elapsed_s / 60.0, 2),
        "peak_traced_gb": round(peak_gb, 4),
        "meets_time_target_under_60min": elapsed_s < 3600.0,
        "meets_memory_target_under_4gb": peak_gb < 4.0,
        "traditional": res.traditional_metrics,
        "trustchain": res.trustchain_metrics,
    }
    out_file = args.output_file
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with out_file.open("x", encoding="utf-8") as output:
        json.dump(sanitize_for_json(payload), output, indent=2, allow_nan=False)
    print(json.dumps({k: v for k, v in payload.items() if k not in ("traditional", "trustchain")}, indent=2))
    print(f"Saved 1M scale check -> {out_file}")


if __name__ == "__main__":
    main()
