# TrustChain local website status

The active website is the V4 local Banking preview. See [V4 local setup and access limitations](docs/V4_LOCAL_WEBSITE.md). It uses Flask and the copied SQLite ledger, with Home, Customer and Admin. V4 applies prior trust to voting weight and uses TrustChain's decision for settlement. The preview is loopback-only. Hosted V4 Banking remains blocked by missing role and account authorization.

The status below records the previous V2.1 system and its historical verification.

# TrustChain V2 project status

Protected Banking uses a versioned PostgreSQL checkpoint and journal with two roles. Its protected engine was tested beyond 96 manual payments and slot 1,200. Existing saved networks migrate on the first authorized open. See [Banking continuation and release verification](docs/BANKING_CONTINUATION_RELEASE.md) and the [previous Banking verification](docs/PERSISTENT_BANKING_RELEASE.md).

The latest local Individual Mode activates coverage-aware, payment-triggered trust. Automatic Simulation and Continuous Mode retain fixed-window inference. See [payment-adaptive validation](docs/PAYMENT_ADAPTIVE_TRUST.md) for the current operational decision and release blockers.

The local release candidate separates anonymous research from protected Banking. The production-compatible default allows one active network, and the local preview opts into two. See [local release candidate handoff](docs/LOCAL_RELEASE_CANDIDATE.md) for lifecycle, interface and verification details.

## Local consensus correction and payment lab

- The local engine uses the documented raw-stake rejection threshold when on-time stake falls short of acceptance quorum. The pre-declared validation protocol and matched diagnostics are recorded in [CONSENSUS_VALIDATION.md](docs/CONSENSUS_VALIDATION.md).
- The Transactions page includes a paired lab with Individual and Continuous modes, idempotent payment admission, independent ledgers, attempt receipts and per-validator evidence. The existing scorer and observation schedule apply. Switching modes preserves state and pauses automatic admission until resumed.
- Each network has its own expiring capability and state. WebSockets serve authenticated observations and ping replies. Public research labs retain the 96-payment and 1,200-slot limits. Research runs write to versioned local directories.
- Deployment remains at the previously verified production code until explicitly approved. Temporary research labs remain in memory. Protected Banking recovers from PostgreSQL.
- A local mixed run resolved 96 manual payments alongside 40,000 automatic requests on each side in 503 slots with exact conservation. The Windows process peaked at 319.35 MiB of resident memory. Render CPU and memory headroom remain unmeasured for this version.
- The complete local suite passed 83 tests. The later focused run passed 12 tests on the final payment and consensus changes, including the browser flow for Individual Mode, a real trust update, mixed-traffic payment resolution, validator paging, and access denial for another browser. Frontend lint and the production build passed.

## Implemented

- React, TypeScript and Vite provide Home, Simulation, Transactions and Results. How It Works, Validator Explorer and Protected Banking are available through those sections. FastAPI serves REST and WebSocket routes. Each network runs separate Traditional PoS and TrustChain engines on common seeded exogenous inputs.
- The SimPy/NumPy simulator models 1,000 validators and 300 accounts. The approved HistGradientBoosting bundle uses 27 causal features and reports `histgb_bad240_27f_v2.0`. The paired live session uses 40,000 requests. The first score update follows 12,000 voting attempts and applies to the next slot. Consensus, ledger rules, and experimental design are captured in the [decision register](docs/ARCHITECTURE_AND_DECISIONS.md).
- Committed public analytics report the scoped status `scoped_10base_200k_3scen_60k` and include scenario, ablation, and scale outputs. The stored one-million-request check reports 52.78 minutes and 2.0118 GB of peak traced allocations. That offline evidence does not measure container RSS or demonstrate fit on Render Free.

## Deployment

- Private GitHub repository [git-trustchain-v2](https://github.com/AtharvaShirale/git-trustchain-v2), branch `main`. The takeover started from clean commit `69dc69c`.
- Frontend [trust-chain](https://trust-chain-drab.vercel.app/) on Vercel, configured with the Render API and WebSocket endpoints.
- Backend [trustchain](https://trustchain-m4jk.onrender.com/api/health) on Render. The handoff records Singapore, Docker, automatic deploys from `main`, and the Free plan with 512 MB RAM and 0.1 CPU. Cloudflare Quick Tunnel is reserved for local preview.
- In the service's Environment tab, keep the existing Base64 Secret Files `trustchain_histgb_v2.b64` and `validator_properties.b64` with these exact runtime settings. A dashboard change requires a deploy to take effect. [Render environment and secret files](https://render.com/docs/configure-environment-variables)

  ```dotenv
  TRUSTCHAIN_MODEL_PATH=/etc/secrets/trustchain_histgb_v2.b64
  TRUSTCHAIN_PRIVATE_EXCEL_PATH=/etc/secrets/validator_properties.b64
  ```

## Model loading incident

- Production returned healthy HTTP and analytics with `model_available=false`, citing `/app/models/trustchain_histgb_v2.joblib`. `SimulationSessionManager` passed the default path as an explicit argument, which took precedence over both model environment overrides. The fix delegates path resolution to `OfflineTrustScorer.load`. Explicit paths still work for offline tooling. The container pins scikit-learn 1.9.1 to match the existing bundle.
- The Dockerfile no longer copies the model directory. Git and Docker exclusions cover the Base64 secret formats, and decoder errors no longer include payload excerpts. Public model diagnostics report the exception class without exposing the exception text. The private workbook remains a runtime input to build the validator world.

## Production verification on 30 November 2026

- Commit `3995e25` restored the model on Render. `/api/health` reported `model_available=true`, version `histgb_bad240_27f_v2.0`, and no model error. The deployed Vercel build targets the Render URL, and Render returns the Vercel CORS origin.
- Secure WebSocket snapshots, ping/pong, warm-up progress, and paired slot events were observed. The default run crossed 12,000 voting attempts in about 33 seconds. At slot 201 the TrustChain payload reported trust version 6 and Traditional PoS reported trust version 0. Ten sampled TrustChain validator rows had distinct, non-prior scores.
- The same session emitted `simulation_completed` at slot 503 and both transaction explorers reported 40,000 rows. The observer connection was reopened at slot 202 after a probe parsing error, then remained connected through the final event 270 seconds later. This demonstrates a single successful baseline run on Render Free.
- The public analytics endpoint served the scoped bundle and million-request summary. The response contained aggregate results without validator IDs or the private fields checked. No model, workbook, sealed dataset, or credential files were found by the private path and extension checks on tracked files and reachable Git history.
- The local frontend production build passed, as did all five deployment and HTTP/WebSocket integration tests outside the Windows sandbox. The sandboxed full suite stalled when Windows asyncio tried to open a loopback socket pair for an ASGI test.

## Remaining work

- Check Render's CPU and memory metrics and logs for operating headroom, restarts, and historical secret-loader diagnostics. The Windows browser control could not determine the Chrome URL, so the dashboard inspection did not complete. Render can spin down after 15 minutes idle or restart the service, which drops the in-memory session. [Render service metrics](https://render.com/docs/service-metrics) and [Render Free limitations](https://render.com/docs/free)
- Website review is deferred until deployment verification is complete and the user agrees on page-by-page changes.
