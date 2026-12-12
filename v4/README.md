# TrustChain Version 4 Bank Simulator

Authoritative design specification: [EDI Version 4 System Specification](EDI%20Version%204%20System%20Specification.html).

This directory is a self-contained Flask application and SQLite-backed consensus simulator comparing two vote-tallying systems on identical shared ballots:

- **Traditional PoS** — each participating validator's vote weight is its simulation `raw_stake` (comparison only).
- **TrustChain** — each participating validator's vote weight is `raw_stake * prior_trust`, learned from causal observed behavior (authoritative settlement decision).

---

## Running

Install dependencies from `requirements.txt` into your Python environment:

```powershell
pip install -r requirements.txt
```

Start the server from this folder (`Version 4/`):

- **Windows PowerShell**: `.\start.ps1` (or `python server.py`)
- **Windows Command Prompt**: `start.bat`
- **Linux / macOS bash**: `bash start.sh`

The server listens on `http://127.0.0.1:8001` by default (override with `BANK_PORT`). Use `EDI_DATABASE` to point to a disposable SQLite file when testing instead of the retained `data/experiment.sqlite3`.

| URL | Page |
| --- | --- |
| `/` or `/admin` | Admin Visualiser: latest comparison, paginated history, side panel, bias/overdraft doubt list |
| `/user` | Customer Portal: pick an account `0..299`, send a payment, view settlement & history |

Restart the server after editing `core/` or `server.py`.

---

## Directory Layout

```
Version 4/
├── EDI Version 4 System Specification.html  # Authoritative Version 4 spec
├── server.py                                # Flask app: user & admin APIs, static serving
├── start.sh / start.bat / start.ps1         # Cross-platform server launchers
├── warmup.py                                # One-time 10,000-round warm-up runner
├── run_research.py                          # Spec-baseline post-warmup batch runner
├── run_1m_experiment.py                     # Fast 1M all-pairs runner + full CSV report generator
├── probe_trustchain_examples.py             # Disposable probe & illustrative scenario check
├── requirements.txt                         # Python dependencies (Flask, scikit-learn 1.8.0, etc.)
├── core/
│   ├── experiment.py                        # Version 4 engine: BankState, tally, SQLite journal, retraining
│   ├── observations.py                      # 27 causal features + bias/overdraft doubt detector
│   ├── retraining.py                        # HistGradientBoosting + Platt calibrator trainer
│   ├── ml_bundle.py                         # Serializable model bundle & calibrator classes
│   ├── engine.py                            # Configs, ValidatorStore, TrustModel, state singleton
│   └── bootstrap_validators.py              # Legacy manual workbook helper (unused by simulation)
├── data/
│   ├── experiment.sqlite3                   # Persistent SQLite WAL ledger (rounds, models, snapshots, checkpoints)
│   ├── private/validator_properties.xlsx    # Sealed 0..999 validator roles, stake, region, latency
│   ├── public/validators_public.csv         # Public validator columns (0..999)
│   ├── public/bank_names.txt                # Reference bank display names
│   ├── training/manifest.json               # Checksum-verified archived parquet splits
│   └── tx_history.json                      # Legacy pre-V4 JSON history (unused by V4)
├── models/
│   ├── trustchain_v4.joblib                 # Starter scikit-learn 1.8.0 bundle (edi-v4-r0000000)
│   └── trustchain_histgb_v2.joblib          # Legacy V2 model retained for older fingerprint reference
├── static/
│   ├── admin.html / admin.js / admin.css    # Admin Visualiser UI (Overview, History, Doubt List, Side Panel)
│   └── user.html / user.js / user.css       # User Portal UI
└── tests/
    ├── test_retraining.py                   # Causal feature, dispute detector, checkpoint & retrain tests
    └── test_server_and_flows.py             # Flask route, validation, pagination & research-guard tests
```

---

## HTTP API

All API endpoints return JSON. Validation failures return HTTP `400`, conflicts (such as manual sends during an incomplete warm-up) return `409`, and missing records return `404`.

### System
- `GET /api/health` — Model verification (`model_available`, `model_verified`, `model_version`, `model_output`, `sklearn_version_match`) and current SQLite `round`.
- `GET /api/config` — Fixed counts (`n_companies=300`, `n_validators=1000`), amount bounds (`100..20000`), `transfer_fee=10.0`, `base_score=0.7`.

### User Portal
- `GET /api/user/accounts` — List fixed customer accounts `0..299` (`id`, `name`, `balance`).
- `POST /api/user/login` — Body `{account_id}` (`0..299`).
- `POST /api/user/logout` — Clears client session state.
- `POST /api/user/signup` — Returns `403` (the experiment uses 300 fixed accounts).
- `GET /api/user/balance?account_id=<id>` — Current balance and `tx_count`.
- `GET /api/user/transactions?account_id=<id>&limit=100&offset=0&order=desc` — Paginated account history.
- `POST /api/user/send` — Body `{sender, receiver, amount, seed}`. Runs a shared-ballot round (`proposal_valid=True`, subject to sender balance check).

### Admin Visualiser
- `GET /api/admin/transaction` — Latest SQLite round plus labelled illustrative scenarios (`404` with `examples` if empty).
- `GET /api/admin/transaction/<tx_id>` — Full round comparison including per-validator ballots and weights.
- `GET /api/admin/history?limit=100&offset=0&order=desc` — Paginated SQLite chain (`total`, `limit`, `offset`, `chain`, `examples`).
- `POST /api/admin/compare` — Body `{sender, receiver, amount, seed, proposal_valid}`.
- `GET /api/admin/doubt` — Observed account–validator pairs with `excess_approval_score > 4.0` or `overdraft_approvals > 0`.

---

## Simulation & ML Overview

1. **Accounts & Validators**: 300 fixed customer accounts (`0..299`, starting balance `10,000,000`, `10`-unit fee on settlement) are independent of the 1,000 sealed validators (`0..999`: `760 honest`, `100 biased`, `50 always_yes`, `50 always_no`, `20 slow`, `20 offline`). The 100 biased validators hold `66.70%` of total raw stake; the remaining 900 hold `33.30%`.
2. **Voting & Tally**: Ballots are generated once per round (`650 ms` deadline inclusive for slow validators). Null/abstaining ballots are excluded from both numerator and denominator. Acceptance requires participating weight `> 0` and `yes_weight >= 2 * no_weight` (`>= 2/3`); otherwise the outcome is `rejected`.
3. **ML Scoring & Retraining**: After each round's ballots and outcome are observed by `Observations`, `BankState._predict()` scores all 1,000 validators in one batch (`1 - p_bad`), updating each validator's running-mean trust (`floor 0.05`) for future rounds. Every 100 rounds saves a snapshot and checkpoint; every 1,000 rounds fits and activates a new `HistGradientBoostingClassifier` + `PlattCalibrator` transactionally from `train_01..05.parquet` plus accumulated live snapshots.
4. **Warm-up & Research Batch Runs**:
   - Warm-up (run once): `python warmup.py --initial-balance 10000000 --account-seven-percent 5 --seed 20260205`
   - Post-warmup research run: `python run_research.py --rounds 1000000 --account-seven-percent 5 --seed 20260206 --database data/research.sqlite3`

---

## Testing

Run the full test suite (all tests use temporary SQLite databases and leave `data/experiment.sqlite3` untouched):

```powershell
python -m unittest discover -s tests -v
```
