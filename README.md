# TrustChain V2 — Behaviour-Aware Validator Selection for Blockchain Consensus

TrustChain V2 is a simulated Proof-of-Stake (PoS) consensus and banking workbench investigating whether learned operational reliability (`HistGradientBoostingClassifier` + EWMA + floor) improves proposer selection, slot utilization, transaction inclusion delay, and fairness while keeping raw-stake `2/3` consensus votes strictly invariant.

## Repository Layout

```text
trustchain_v2/
├── trustchain/
│   ├── config/          # PathConfig, BankConfig, calibrated V2Config
│   ├── validators/      # Registry (public vs private), Markov world processes, 6 proposer behaviors, sealed helpers
│   ├── bank/            # Exogenous Poisson demand, minor-unit Ledger, non-blocking queue Mempool
│   ├── consensus/       # Integer 2/3 raw-stake consensus engine & vote accumulation timelines
│   ├── features/        # Vectorized 1,000-attempt window observer & two-step company bias analysis
│   ├── ml/              # Offline calibrated HistGradientBoosting scorer & incremental 27-feature tracker
│   ├── trust/           # Strict causal TrustEngine (12-window warm-up, EWMA, 0.05 floor, cold start) & proposer lottery
│   ├── simulation/      # SimPy-backed paired SlotSimulatorV2
│   ├── experiments/     # M1-M8 metric computation & PairedSeedResult runner
│   ├── exports/         # RFC-8259 safe JSON, Parquet, and legacy-compatible trust_scores.csv
│   └── legacy/          # Preserved V1 Sarthak & Shreyansh modules
├── backend/             # FastAPI + WebSocket simulation server (zero private label leakage)
├── frontend/            # React + TypeScript + Vite web application (Midnight & Sand visual system)
├── scripts/             # Calibration, offline training, paired experiments, 1M scale check, post-reveal eval, run_all
├── tests/               # Legacy V1 regression suite + V2 banking/consensus/causality/API test suites
├── models/              # Trained Joblib artifacts (gitignored)
├── outputs/             # Experiment analytics & diagnostics outputs (gitignored)
└── docs/                # Architecture & Decision Register
```

## Quickstart & Local Execution

### 1. Install Dependencies

```powershell
cd trustchain_v2
python -m pip install -e ".[dev]"
cd frontend
npm install
cd ..
```

### 2. Run Verification Tests & Calibration

```powershell
# All V1 legacy & V2 unit/route tests (inside sandbox or standard local shell)
python -m pytest tests/ --ignore=tests/test_http_asgi.py -v

# Live FastAPI TestClient & WebSocket ASGI test (normal host shell)
python -m pytest tests/test_http_asgi.py -v

# Deadline calibration check
python scripts/calibrate_deadline.py
```

### 3. Train Offline Model & Run Comparative Experiments

```powershell
# Train 27-feature & 21-feature HistGradientBoosting models on 10 stake-only seeds (700 permitted train IDs)
python scripts/train_scorer.py --workers 4

# Execute paired Traditional PoS vs TrustChain evaluation across unseen seeds, scenarios, and ablations
python scripts/run_experiments.py --mode quick --workers 4

# Optional: run 1,000,000-request throughput/memory check (T-S1)
python scripts/run_scale_check.py

# Optional: full orchestrated pipeline
python scripts/run_all.py --mode quick --with-frontend-build
```

### 4. Launch Backend + Web Platform Locally

Terminal 1 (FastAPI backend on port `8000`):

```powershell
cd trustchain_v2
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Terminal 2 (React + Vite frontend on port `5173`):

```powershell
cd trustchain_v2/frontend
npm run dev
```

Open `http://localhost:5173` in a browser (the Vite dev server proxies `/api` and `/ws` directly to `http://127.0.0.1:8000`).

## Architecture & Invariants

- See [docs/ARCHITECTURE_AND_DECISIONS.md](docs/ARCHITECTURE_AND_DECISIONS.md) for the full Decision Register, Rule #1 Consensus Guard, Causal Application Boundary (`window k` applies strictly from `slot t+1`), Dual Target semantics (`Bad-240` ML reliability target vs `Bad-200` proposer evaluation), and intentional V1->V2 baseline calibrations (`D = 650 ms`, `7.5 req/s` baseline + `overload_8rps` stress scenario).
- Production serving and live API routes strictly forbid reading private ground-truth files (`validator_properties.xlsx`, `train_labels.csv`, `sealed/answer_sheet.csv`).
- Post-reveal evaluation against the sealed hash requires explicit authorization: `python scripts/post_reveal_eval.py --authorize-reveal`.

## Troubleshooting

- **`model_available=false`**. For local use, restore the approved model at `models/trustchain_histgb_v2.joblib`. On Render, verify the mounted model file and the service environment variable in [PROJECT_STATUS.md](PROJECT_STATUS.md). The paired backend can run in `no_ml` mode when the scorer is unavailable.
- **Analytics tab empty**: Run `python scripts/run_experiments.py` to generate `outputs/experiments/analytics_bundle.json`.
- **Port `8000` or `5173` conflict**: Set `VITE_API_BASE` / `VITE_WS_BASE` if running FastAPI on a non-default port.
