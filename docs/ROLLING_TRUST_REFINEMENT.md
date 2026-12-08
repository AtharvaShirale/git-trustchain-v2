# Rolling 1,000-attempt trust shadow

## Predeclared acceptance criteria

1. The phase-zero replay must match the live observer's feature rows, bias scores, and saved-model predictions at the original cadence. Empty evidence must leave histories and trust unchanged.
2. Offset windows must contain exactly 1,000 consecutive voting attempts. Within each phase, rolling-three and expanding histories, minimum coverage, missingness, and decayed company exposure must advance only at its own non-overlapping closes. Match the existing offline history calculation and verify phase replay is invariant to splitting a block without changing its latency context.
3. Replay only predictions that have completed the same number of phase-local warm-up windows. An experimental fusion must spend update weight only on newly available evidence, respect the 0.05 floor and probability normalization, and apply after the closing slot. Check constant-input EWMA equivalence and report stability and response to real changing predictions. Keep cold-start pinning unmodified in live operation.
4. Retain one packed input tape, replay phases serially, and report elapsed time and memory bounds. This is an engineering gate. Enabling a different inference distribution also requires evidence that the model retains adequate reliability under the phase-shifted histories, including startup, bias and late joiners. One unlabelled baseline can reject a candidate or establish feasibility, but cannot verify predictive reliability for those cases.

The prototype is isolated from the proposer lottery and does not change live or saved research results.

## Result and activation decision

The operational bundle is `histgb_bad240_27f_v2.0`, a 27-feature HistGradientBoostingClassifier. Its recorded calibration method is `none`, and its calibrator is null. The architecture register now records the identity calibration choice.

The shadow captured 13,000 genuine TrustChain voting attempts once into a bounded, bit-packed tape. Each phase replay used the operational observer with a full 1,000-attempt window. Phase 0 closed windows at 1,000, 2,000, and so on. Phase 1 closed first at 1,001, and phases 250, 500 and 750 first closed at 1,250, 1,500 and 1,750. Within a phase, every window was disjoint from the previous one, and each phase had its own carry-forward, bias counters and rolling-three and expanding history. Only one observer was replayed at a time.

| Check | Measured result |
| --- | --- |
| Phase-zero control | 13 closed windows. Live base features and both bias arrays matched exactly. The learned model outputs at 12,000 and 13,000 matched exactly. |
| Offset reconstruction | Each shifted phase closed 12 full windows. All phase feature histories matched the offline feature builder within 1e-13. A separate test matched features and bias arrays across an arbitrary split with unchanged slot context. |
| One-attempt offset | The phase beginning at attempt 2 produced a valid prediction at attempt 12,001. The 95th-percentile absolute prediction change compared with attempt 12,000 was zero. This was one offset, not per-attempt inference across the run. |
| 250-attempt updates | Updates became available at attempts 12,250, 12,500, 12,750 and 13,000, for slots 140, 146, 149 and 152 respectively. The candidate never entered live selection. |
| Stability | At 13,000, absolute effective trust differences against the original control were 0.037408 at the 95th percentile and 0.208010 at maximum. During the intermediate updates, the 95th-percentile prediction shift from the first learned prediction reached 0.142538. These differences do not tell us which estimate was more accurate. |
| Causality and invariance | The shadow timestamps an update for the slot after window close. The browser observed production version 2 from slot 152 and the next payment used it. An isolated empty slot changed neither attempt count, trust version nor effective trust vector. |
| Cost | The packed arrays occupied 4,542,000 bytes and one replay observer's NumPy arrays occupied 22,512,000 bytes. These are array sizes, not process RSS. Phase replay times were about 8.07 s, 6.72 s, 5.13 s, 5.70 s and 6.10 s for offsets 0, 1, 250, 500 and 750. |

The fusion used a 250-attempt step with `alpha = 0.08530878`. Its cumulative retention over four steps matches alpha 0.30 for a constant raw-trust target. On the real phase-shifted sequences, each target used a different history prefix for expanding means and company bias. The shadow preserved the shape and mechanics of the 27 features, but the saved model's predictive reliability for those shifted histories is unverified. The observed trust drift is large enough that this gap matters. The one-offset experiment also gives no estimate of the cost of scoring on every attempt. A straightforward online 250-attempt implementation would keep four histories and make up to four times as many ML calls after warm-up.

**Activation decision:** Individual, Continuous and Automatic modes retain the original 1,000-attempt schedule. The smallest next step is an approved offline validation of one fixed 250-attempt configuration against the frozen control on independent evidence with documented outcomes. It must cover startup, low-coverage validators, company bias and late joiners, and measure calibration, subgroup stability and operational cost. New training is warranted only if that validation shows a reliability loss that cannot be addressed by the update rule. No training or sealed data was used in this work.

## Payment Lab and trust attribution

The main view now shows simulated profiles, current account balances, fees and payment controls, compact paired results and a trust analysis. Manual history, scheduled queue counters, validator votes and Ledger Explorer are expandable. Each attempt records raw stake, effective trust, weight, actual selection probability, the same validator's normalized stake-only baseline, and the shared draw when the policy samples. Rows distinguish attempts in different slots. Current balances are separate from historical balances at settlement.

Seed 2026 prepared at slot 138 after 12,091 TrustChain voting attempts and 12,530 scheduled arrivals. Both ledgers retained 439 scheduled requests. The instrumented browser took 39.10 s to prepare and 4.34 s to advance explicitly to version 2. At that point, 179 scheduled requests remained on Traditional PoS and 242 on TrustChain.

| Payment | Traditional PoS | TrustChain | Inference during payment |
| --- | --- | --- | --- |
| 40000 | Proposer 374, slot 142, finality 48.175 s | Proposer 374, slot 142, finality 48.175 s | None. Both attempts used the same slot draw of 0.37271288. |
| 40001 | Proposer 581, slot 143, finality 182.44 ms | Proposer 582, slot 143, finality 182.70 ms | None. Both attempts used the same slot draw of 0.59464446. |
| 40002 | Proposer 374, slot 152, finality 253.50 ms | Proposer 726, slot 153, finality 12.218 s | None. It used version 2, reached by explicit advancement before admission. |

All three payments committed on both ledgers. Each ledger debited 110 simulated units and credited 100. Both ledgers conserved funds. The manual account history showed the three manual payments separately from scheduled activity.

In the explicit advance to version 2, validator 000's predicted unreliability fell from 0.00195350 to 0.00192033. Raw trust moved from 0.99804650 to 0.99807967. Effective trust rose from 0.83141395 to 0.88141367, of which 0.04998977 was smoothing toward the previous raw trust and 0.00000995 was the contribution of the changed prediction. Its proposer probability moved from 0.082949% to 0.089229%. The UI attributes this to the completed network window.

Seven focused tests passed, including the packed offset replay, empty evidence, account history, insufficient funds, ledger conservation and Continuous Mode. The browser verified account access guards, real votes and sequential settlement. The frontend build passed. The validator canvas and consensus chart source hashes matched the previous implementation. No research suites or large benchmarks ran.

Important files include `scripts/rolling_trust_shadow.py`, `tests/test_rolling_trust_shadow.py`, `backend/session_manager.py`, `trustchain/simulation/slot_engine.py`, `frontend/src/components/PaymentLab.tsx`, `frontend/src/pages/TransactionsPage.tsx` and `docs/ARCHITECTURE_AND_DECISIONS.md`.

New account issuance requires an approved funding and ownership policy. Separate observer or customer access requires an approved data-access policy. The current local simulator uses synthetic profiles and keeps its session in memory.
