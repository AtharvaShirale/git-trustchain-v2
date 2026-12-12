# TrustChain V4 local website

See [V4 local setup and access limitations](docs/V4_LOCAL_WEBSITE.md) for the active three-page banking website. The notes below describe the archived V2.1 system.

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
├── frontend/            # React, TypeScript and Vite website
├── scripts/             # Calibration, offline training, paired experiments, 1M scale check, post-reveal eval, run_all
├── tests/               # Legacy V1 regression suite + V2 banking/consensus/causality/API test suites
├── models/              # Trained Joblib artifacts (gitignored)
├── outputs/             # Experiment analytics & diagnostics outputs (gitignored)
└── docs/                # Architecture & Decision Register
```

## Local setup

Install the Python package and frontend dependencies in the active workspace.

```powershell
python -m pip install -e ".[dev]"
Set-Location frontend
npm ci
```

Run the backend from the repository root and Vite from the frontend directory in separate terminals.

```powershell
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

```powershell
npm run dev
```

Open [localhost:5173](http://localhost:5173/). Vite sends API calls and WebSocket connections to the local backend. Keep the existing model and private validator workbook in their configured runtime locations. The backend loads the saved artifact. Training and research sweeps are separate workflows.

The main navigation is Home, Simulation, Transactions and Results. Home links to How It Works, Simulation contains Validator Explorer, and Transactions includes protected Banking when enabled. Research requires no code. Opening a live research page reserves an isolated browser-tab capability. Navigation preserves it. A research network is released explicitly or after five minutes without authorized HTTP activity, with an idle sweep every 15 seconds. The backend defaults to one active network across research and Banking to bound memory. For the local preview only, set `TRUSTCHAIN_LOCAL_SECOND_SLOT=1` for two simultaneous isolated networks. Both networks share read-only model and reference inputs. Balances, queues, random state, trust history and user payments belong to each network.

Protected Banking has Administrator and Customer roles. Set `TRUSTCHAIN_DATABASE_URL` only in the backend environment, using the approved Neon PostgreSQL project, and leave hosted Banking disabled until deployment is approved. The service requires hostname-verified TLS and uses a two-connection pool with no minimum. Local access also requires the existing private administrator code. Customers sign in with their account number and issued private code. The browser retains only a temporary session capability.

**Open research controls** selects the saved Banking network. **Return to ordinary research** selects the anonymous network. **End Research Session** releases temporary research. **Suspend Banking network** releases the protected engine and invalidates live sessions while preserving PostgreSQL state. Sign-out revokes that authenticated session and preserves durable data. Simulation Reset does not reset Banking.

Read the [Banking continuation report](docs/BANKING_CONTINUATION_RELEASE.md) for current checkpoint, archive and recovery behavior. The [persistent Banking handoff](docs/PERSISTENT_BANKING_RELEASE.md) covers private database setup and backup.

## Payment modes and research artifacts

Individual Mode can update learned trust after a voted paired payment. Preparation uses 12 completed fixed windows, each containing 1,000 attempts. Adaptive updates use the latest 1,000 genuine attempts with existing historical features, fresh observations and at least 20 on-time attempts per eligible validator. Sparse and pinned validators use canonical trust. Effective trust changes start with the next eligible slot. Automatic Simulation and Continuous Mode retain canonical scoring. All modes leave raw active stake and consensus thresholds unchanged. Sparse probability calibration remains weak under the synthetic link-outage stress test. See [payment-adaptive validation](docs/PAYMENT_ADAPTIVE_TRUST.md).

Analytics defaults to the checked-in corrected V2.1 research bundle. Historical V2.0 is separately selectable. Both bundles represent fixed-cadence research. The corrected million-request artifact missed its elapsed-time target and met its traced-allocation target.

For release checks and the bounded local verification results, see [the release candidate handoff](docs/LOCAL_RELEASE_CANDIDATE.md). Deployment requires owner approval. Archive the current backend/frontend revisions and configuration before a release, verify the backend and its protected runtime assets before publishing the compatible frontend, and roll both back to the prior approved revisions together if required. The detailed [release preparation notes](docs/RELEASE_PREPARATION.md) cover the existing Vercel and Render setup.

## Architecture & Invariants

- See [docs/ARCHITECTURE_AND_DECISIONS.md](docs/ARCHITECTURE_AND_DECISIONS.md) for the full Decision Register, Rule #1 Consensus Guard, Causal Application Boundary (`window k` applies strictly from `slot t+1`), Dual Target semantics (`Bad-240` ML reliability target vs `Bad-200` proposer evaluation), and intentional V1->V2 baseline calibrations (`D = 650 ms`, `7.5 req/s` baseline + `overload_8rps` stress scenario).
- The server reads the approved private validator workbook to construct the simulation. Live inference and public endpoints use derived observations and have no access to training labels or the sealed answer sheet.
- Post-reveal evaluation against the sealed hash requires explicit authorization: `python scripts/post_reveal_eval.py --authorize-reveal`.

## Troubleshooting

- **`model_available=false`**. For local use, restore the approved model at `models/trustchain_histgb_v2.joblib`. On Render, verify the mounted model file and the service environment variable in [PROJECT_STATUS.md](PROJECT_STATUS.md). The paired backend can run in `no_ml` mode when the scorer is unavailable.
- **Analytics tab empty**. The site serves the published bundle under `data/public/analytics` or the existing legacy export under `outputs/experiments`. New versioned runs need review before publication.
- **Port `8000` or `5173` conflict**: Set `VITE_API_BASE` / `VITE_WS_URL` if running FastAPI on a non-default port.
