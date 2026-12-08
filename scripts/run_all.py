"""Reproducible end-to-end verification and experiment pipeline runner for TrustChain V2."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(cmd: list[str], cwd: Path = ROOT) -> None:
    print(f"\n>>> Running: {' '.join(cmd)}", flush=True)
    proc = subprocess.run(cmd, cwd=str(cwd), check=False)
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run reproducible TrustChain V2 verification & artifact pipeline.")
    parser.add_argument("--mode", choices=["smoke", "quick", "full"], default="quick")
    parser.add_argument("--workers", type=int, default=min(6, max(2, (os.cpu_count() or 4) // 2)))
    parser.add_argument("--skip-train", action="store_true", help="Reuse existing models/trustchain_histgb_v2.joblib")
    parser.add_argument("--with-scale-check", action="store_true", help="Include 1,000,000-request benchmark (T-S1)")
    parser.add_argument("--authorize-reveal", action="store_true", help="Run authorized post-reveal sealed evaluation")
    parser.add_argument("--with-frontend-build", action="store_true", help="Run ESLint, TypeScript, and Vite production build")
    args = parser.parse_args()

    py = sys.executable
    _run([py, "-m", "pytest", "tests/", "--ignore=tests/test_http_asgi.py", "-v"])
    _run([py, "scripts/calibrate_deadline.py"])

    if not args.skip_train:
        train_n = 40_000 if args.mode == "smoke" else 200_000
        _run([py, "scripts/train_scorer.py", "--n-requests", str(train_n), "--workers", str(args.workers)])

    output_dir = ROOT / "outputs" / datetime.now(timezone.utc).strftime("research_%Y%m%dT%H%M%S%fZ")
    _run([py, "scripts/run_experiments.py", "--mode", args.mode, "--workers", str(args.workers),
          "--output-dir", str(output_dir), *([] if args.authorize_reveal else ["--without-heldout"])])

    if args.with_scale_check:
        _run([py, "scripts/run_scale_check.py", "--output-file", str(output_dir / "scale_check_1m.json")])

    if args.authorize_reveal:
        _run([py, "scripts/post_reveal_eval.py", "--authorize-reveal"])

    if args.with_frontend_build:
        npm_bin = shutil.which("npm")
        if npm_bin is None:
            raise RuntimeError("npm executable not found on PATH")
        _run([npm_bin, "run", "lint"], cwd=ROOT / "frontend")
        _run([npm_bin, "run", "build"], cwd=ROOT / "frontend")

    print("\nPipeline completed successfully.", flush=True)


if __name__ == "__main__":
    main()
