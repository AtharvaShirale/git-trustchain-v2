# TrustChain V2 Architecture, Invariants & Decision Register

## 1. Non-Negotiable Architectural Boundaries

1. **Rule #1 Consensus Invariance:** Consensus voting decisions strictly evaluate exact integer `2/3` thresholds over **raw active stake** (`S = sum(stake_int[active])`):
   - **Accept:** earliest reply moment where `3 * cum_yes_stake_int >= 2 * S`
   - **Reject:** earliest reply moment where `3 * cum_no_stake_int > S`
   - **Undecided:** deadline `D` (`650 ms`) elapses with neither threshold crossed; the immutable transaction returns to the mempool retry queue.
   - Trust scores affect **proposer lottery weights only** (`proposer_weight = raw_stake * effective_trust`) and are explicitly guarded against mutating consensus stake arrays.

2. **Strict Observation-to-Application Causality:**
   - Behavioural metrics are computed over fixed windows of `1,000` transaction voting attempts.
   - Windows `0..11` (`12,000` attempts) serve as a stake-only warm-up with an explicit neutral Bad-240 prior `p_bad = 0.24` (`effective_trust = 1.0`).
   - Window `k` updates (`HistGradientBoostingClassifier` inference -> EWMA smoothing `alpha = 0.30` -> trust floor `0.05`) are committed only after slot `t` finishes and take effect starting at slot `t + 1`. Mid-slot trust updates are prohibited.

3. **Runtime & Public Label Isolation:**
   - The backend reads the private validator workbook to construct the simulated world's behaviour. Runtime ML scoring does not read training labels or the sealed evaluation sheet. Public APIs, WebSocket streams, and the frontend receive public validator fields and derived scores only.
   - Runtime ML scoring loads a pre-trained Joblib artifact (`models/trustchain_histgb_v2.joblib`) without online refitting. Validator-grouped out-of-fold evaluation compared identity, Platt, and isotonic calibration. The operational artifact selected identity and applies no fitted probability calibrator.

4. **Decoupled Banking Ledger & Exact Accounting:**
   - Exogenous Poisson requests enter chain-local mempool queues without executing transfers at arrival.
   - Sequential intra-block validation uses a copy-on-write `LedgerOverlay` enforcing all six validity checks in exact order (`signature`, `sender_active`, `nonce`, `balance >= amount + fee`, `receiver_active`, `daily_limit`), tracked in exact integer minor units (`money_scale = 100`).
   - Every slot asserts exact conservation: `sum(balances) + fees == initial_supply + income_issued`.

## 2. Calibrated Design & Operational Decisions

| Decision Area | Final Authoritative Choice | Rationale & Verification |
|---|---|---|
| Simulator Engine | Single `SlotSimulatorV2` parameterized by `policy` (`traditional` vs `trustchain`) | Guarantees paired comparison on shared exogenous requests, outages/congestion/bad days, and per-slot proposer random draws `u[t]`. |
| Slot Timing & Capacity | `12 s` virtual slot, max `B = 100` txs/block | Models genuine queuing, mempool retries, block utilization, and empty/missed slot capacity loss. |
| Baseline Arrival Rate & TTL | `7.5 req/s` (`90 req/slot`), `max_tx_age_slots = 60` (`8.0 req/s` retained as `overload_8rps` stress scenario) | Empirical calibration showed `8.0 req/s` (`96 req/slot`) chronically exceeds Traditional PoS sustained capacity (~93 tx/slot due to ~7% `always_no` + `offline` empty/missed slots); `7.5 req/s` remains stationary with genuine bursts (`max mempool ~429`). |
| Voting Deadline `D` | `650.0 ms` | Calibrated on dev runs after fixing `honest_unreliable_slow` block broadcast delay: Honest miss `0.18%` (<1% goal), Slow miss `46.68%` (within 25%-50% target). |
| ML Model & Target | `HistGradientBoostingClassifier` only, targeting `Bad-240` (`0` = reliable, `1` = unreliable, `p_bad = P(unreliable)`) across 27 history features | Explicitly excludes Random Forest; trained offline on 10 stake-only seeds (700 permitted `train_labels.csv` IDs) with dynamic late-turner labels (`0` pre-30%, `1` post-30%, drop transition window) and validator-grouped OOF calibration comparison. Identity was selected. |
| Proposer Selection Mode | Weighted random draw (`weighted_draw`) primary; `argmax` tested in dedicated scenario (`argmax_vs_draw`) | Prevents deterministic monopolization by a single top validator while steadily shifting block proposal away from unreliable nodes. |
| Cold-Start Policy | 25th percentile of active `effective_trust`, pinned for newcomer initialization window (`mid_run_joiners` scenario) | Protects against cold-start gaming while giving legitimate late joiners an initial opportunity to earn trust. |

## 3. Dual Target Semantics (Training vs Headline Evaluation)

- **ML Target (`Bad-240`):** Includes adversarial proposers (`biased`, `always_yes`, `always_no` = 200) plus operationally unreliable nodes (`honest_unreliable_offline`, `honest_unreliable_slow` = 40), giving the classifier an unambiguous operational unreliability signal (`p_bad`).
- **Headline Proposer Evaluation (`Bad-200` + Operational Reliability):** Tracks reduction in `Bad-200` proposed slots (M1) and final `Bad-200` selection share (M2) alongside missed/empty slots (M3), inclusion delay & target/rival fairness (M4), invalid block waste (M5), decision/finality latency (M6), and consensus safety errors (M7).
