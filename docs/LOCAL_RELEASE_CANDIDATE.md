# TrustChain local release candidate

## Access, sessions and Banking

Live Simulation, Validators and Transactions now open with an anonymous browser-tab capability. Banking administrator, customer and observer access still uses the protected Banking network. A research capability cannot read or reset that network. The administrator's **Open research controls** changes networks explicitly. **Return to ordinary research** restores the existing research network.

There is one simulation slot per backend by default. The local preview opts into two with `TRUSTCHAIN_LOCAL_SECOND_SLOT=1`. Allocation is lazy and each lease owns separate engines, ledgers, queues, observations and trust history. The process shares trained-model and validator reference inputs. It limits concurrent authorized operations and session creation. A full server responds with a capacity message and retry interval. Research releases its resources after five minutes without authorized HTTP activity, on a 15-second sweep, or through **End research session**. Protected networks release after 15 minutes without authorized activity or on explicit termination. No public lease can replace an active Banking network.

Payment recovery checks the original generation and idempotency key before retrying. A new generation cannot inherit an unresolved monetary request. The application preserves the live connection across pages in the same network, uses bounded reconnects and clears expired authorization. Issued customer accounts cannot be used as administrator funding sources or debited through generic administrator research payments. Approved bank-to-account funding, distinct per-ledger balances and exact accounting remain in place.

## Adaptive trust and resource measurements

The validated model, 27 features, rolling approximation, warm-up, eligibility rules, sparse fallback, smoothing and trust floor remain in use. A canonical close takes precedence when settlement occurs in the same slot. An adaptive inference error is recorded as unavailable after ledger settlement and leaves the preceding usable draw state intact. The integration injected a scorer exception after settlement and verified that both ledgers committed, retry reused the same ID, trust stayed at its previous version, and both ledgers conserved exactly. Both mode transitions were tested.

Rolling reconstruction now calculates only actual company exposures in the prefix that supplies prior company history. Discarded latency, approval and participation metrics are skipped. The feature-equivalence regression compared the resulting rolling observation rows exactly. Sequential real payments again advanced trust versions 1 through 6, with earlier versions used by the subsequent proposer draws. The live account check included original-to-original, original-to-new, new-to-new and new-to-original payments.

| Local measurement | Previous run | This focused run |
| --- | ---: | ---: |
| Median classifier scoring | 32.37 ms | 36.58 ms |
| Median complete adaptive inference | 483.15 ms | 572.00 ms |
| Process resident after five payments | 288.51 MiB | 332.92 MiB |
| Observed peak Windows working set | 346.92 MiB | 384.93 MiB |

The runs used different concurrent workloads and the new measurement was taken inside a pytest process. No end-to-end speedup or reduction in hosted memory was demonstrated. The new measurement and individual values are in `outputs/final-release/adaptive-measurement.json`. The previously measured weak probability calibration for sparse validators remains an open research limitation. No model retraining, dataset regeneration or historical experiment rerun was performed.

## Website

| Page | Changes |
| --- | --- |
| Home | Existing hero, logo, four highlights and interactive Draw. Shortened the copy and removed internal schema, model and Analytics metadata. The original Block Mesh follows each curved path to its endpoint before alternating direction, with gentler pointer motion and fades. Verified active animation and stable reduced-motion rendering. |
| Simulation | Compact controls and genuine warm-up progress, with seed, transport, formulas and lifecycle information in details. The original validator-grid and consensus-chart renderers retain their source hashes. |
| Validators | Priority table for identity, stake, effective trust, selection probability and participation. Detailed observations remain available on selection. Search is debounced and unavailable data has a distinct state. |
| Transactions | Separate payment and history areas, clear fee and total debit, paired settlement information and optional research evidence. Resolved receipts are retained in the browser instead of refetched on every poll. History fetches on demand. |
| Analytics | Fixed-cadence corrected V2.1 is the default and V2.0 remains selectable. Both load only from their published paths. Provenance is available in details. The corrected million-request artifact retains its missed time target and met traced-memory target. |
| How It Works | Short primary explanation of proposer selection, raw-stake voting, ledger settlement and causal inference. The technical architecture, formulas, training details and limitations remain expandable. |
| Banking | The protected workflow, independent balances and role tabs remain. Added explicit sign-out and protected-network termination controls, source authorization checks and serialized observer polling. |

The existing Geist and Geist Mono typefaces, logo and palette remain. Live numbers use tabular figures. Small nonzero selection probabilities remain visible. Navigation opens pages at the top and retains one connection for the active network. Page-level splitting reduced initial JavaScript from about 687 kB to 174 kB minified, or 194 kB to 56 kB gzip. The shared chart chunk loads on demand.

## Validation and release

- Focused research and adaptive/payment checks passed 9 tests. The final session, Banking, release and ASGI checks passed 10 tests, including one shared test. Coverage included isolation, capacity, expiry and disposal, capability scope, hosted forwarding and origins, invitation revocation, submission identity and generation, independent ledgers, inference failure, canonical precedence and both mode transitions.
- Desktop and mobile Chromium verified code-free research, Start/Pause/Resume/Step, learned preparation, two genuine sequential payments, the version used by the second proposer draw, the protected Banking context, Analytics V2.1/V2.0, page scrolling and Home motion settings. The Simulation screenshot shows both original renderers at slot 2. Nine screenshots are in `outputs/final-release/screenshots`. Browser results are in `outputs/final-release/browser.json`.
- The TypeScript/Vite production build and diff whitespace check passed. Protected renderer SHA-256 hashes remain `5773B2222093EE7A0A81D7287B4FA5CE96A528228709DB3478B8DFB2FD3026FE` for the validator canvas and `98C78A0A73874212B1285E0A05E119977EAD8322DDB60E71E016F141BBE9FF89` for the consensus chart.
- The updated preview is at [localhost:5173](http://localhost:5173/) with a loopback backend on port 8000. The backend restart cleared disposable in-memory sessions. Hosted Banking is disabled in the normal preview. Production configuration remains unchanged.
- Docker's Windows named pipe was unavailable. Container build, Linux resource measurements and production ingress are pending. The external action is to open Docker Desktop and start its Linux engine until `docker info` reports a server. No Git push, deployment or large benchmark was performed.

Important implementation files include `backend/research_sessions.py`, `backend/main.py`, `backend/session_manager.py`, `backend/demo_bank.py`, `trustchain/ml/payment_adaptive.py`, `trustchain/features/observation.py`, `frontend/src/App.tsx`, `frontend/src/api/client.ts` and `frontend/src/components/BlockMesh.tsx`.
