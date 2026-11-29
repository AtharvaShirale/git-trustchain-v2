# TrustChain V2 project status

## Implemented

- React, TypeScript, and Vite provide Home, Simulation, Validators, Transactions, Analytics, and Methodology. FastAPI serves REST and WebSocket routes. The live backend holds one shared, in-memory paired session, with separate Traditional PoS and TrustChain engines using common seeded exogenous inputs.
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

## Production verification and remaining work

- Confirm the deployed health model version, WebSocket snapshot and slot events, post-warm-up validator scores, and the public analytics endpoint after deploying the fix.
- Measure production memory, CPU, throughput, and connection continuity across a normal 40,000-request run before treating Render Free as reliable for live demonstrations. Render can spin down after 15 minutes idle or restart the service, which drops the in-memory session. [Render Free limitations](https://render.com/docs/free)
- Website review is deferred until deployment verification is complete and the user agrees on page-by-page changes.
