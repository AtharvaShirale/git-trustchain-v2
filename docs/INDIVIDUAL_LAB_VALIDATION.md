# Individual-mode trust cadence validation

## Acceptance criteria declared before comparison

- The 1,000-attempt control must reproduce the live tracker's closed windows, all 27 feature values and model predictions for identical voting evidence. Empty slots must add no evidence. A score computed at slot close may first affect proposer selection in the next slot.
- A candidate must keep the model's 1,000-attempt feature definition, coverage, missing-value policy, bias exposure and bias decay time scale. The rolling-three and expanding histories must retain their causal sample meaning. Each genuine voting attempt updates the evidence once, and correlated overlapping windows cannot be appended as independent history.
- A candidate must produce finite scores and normalized probabilities, preserve the trust floor and warm-up/cold-start rules, and handle retries and undecided attempts consistently with the control. It must show stable results on matching evidence and fit the existing bounded per-session workload before activation.
- A failed feature compatibility gate disqualifies activation regardless of runtime or apparent score responsiveness. Engineering comparisons do not establish held-out model validity.

For a constant raw-trust input, the proposed alpha preserves the control's EWMA retention after 1,000 attempts when the shorter cadence divides 1,000. It does not establish equivalence for changing predictions or overlapping windows. The current engine also handles prior scores and newcomer initialization separately.

## Result and selected cadence

Individual and Automatic modes retain non-overlapping 1,000-attempt observation windows and alpha 0.30. No model, threshold, banking-rule, observation-tracker, or proposer-lottery change was introduced. The initial learned state is prepared by running the actual paired engine with the session's seed and scheduled traffic. The lab pauses when the first learned scores apply. It retains both balances, pending requests, ordinals, observation history, and random-state progression. Explicit advancement can run scheduled traffic to one more trust version. Individual payments do not themselves admit additional scheduled traffic.

The control shadow replayed the same votes and outcomes through a separate observer for 13 windows. It matched the live closed data, bias evidence inspected by the shadow, and all 27 feature values exactly. Saved-model predictions at the first learned window matched the live trust engine input exactly. A focused empty-slot assertion confirmed that an empty slot does not advance evidence or trust.

| Shadow cadence | Scope | Outcome |
| --- | --- | --- |
| 1,000 attempts | 13 windows, aggregation and the comparison/scoring work | 7.98 s accumulated shadow time. The control matched. |
| 250 attempts | Four closures over the first 1,000 attempts and one inference | 0.87 s accumulated shadow time. The inference was finite, but the model's feature semantics changed. |
| 100 attempts | Ten closures over the first 1,000 attempts and one inference | 1.51 s accumulated shadow time. The inference was finite, but the model's feature semantics changed. |
| Per-attempt and arbitrary slot close | Engineering feasibility review | A one-attempt window cannot meet the 20-vote coverage rule. Arbitrary slot close has a variable number of voting attempts. Neither cadence was executed as an inference policy. |

The wall times are local diagnostics with different scopes. They do not estimate hosting resource usage or compare production inference cost. No labels were accessed.

At 250 or 100 attempts, closing more windows changes the amount of per-company exposure, the frequency of the 0.9 company decay, carry-forward behavior and the effective horizon of rolling-three and expanding features. The proposed alpha is approximately 0.085309 at 250 and 0.035039 at 100. It matches the control's cumulative retention for a constant raw-trust target, but cannot fix those input changes. Phase-shifted chains preserve the size of each window if kept separate. Their windows still reuse voting attempts across phases, so feeding each prediction into one effective EWMA would repeatedly apply overlapping evidence. No independently validated update rule exists here for assigning each increment of evidence to effective trust once. Finer-cadence operation stays disabled pending an agreed evidence rule and a feature-compatibility and model-validation protocol.

## Local demonstration

Seed 2026, baseline scenario. Preparation completed at slot 138 with 12,091 TrustChain voting attempts and 12,530 scheduled arrivals. Instrumented browser elapsed time was 40.09 s for preparation and 4.95 s for the explicit advance. The first two manual payments used trust version 1 and changed neither trust version nor the underlying scoring cadence. Explicit advancement reached version 2 at slot 152 with 13,025 attempts. The third payment used version 2.

| Manual payment | Traditional PoS proposer / finality | TrustChain proposer / finality | Settlement |
| --- | --- | --- | --- |
| 40000 | 374 / 48,175.07 ms | 374 / 48,174.71 ms | Committed on both |
| 40001 | 581 / 182.44 ms | 582 / 182.70 ms | Committed on both |
| 40002 | 374 / 253.50 ms | 726 / 12,217.74 ms | Committed on both |

All three payments were 100 simulated units, with a fee of 10 units for each committed ledger. Each settlement debited the sender by 110 units and credited the receiver by 100. Both ledgers conserved supply. The account history contained exactly the three manual payments. The fees, balances and nonce are the values of each respective ledger.

For validator 000, effective trust moved from 0.8314139503624203 to 0.8814136665886342. Its selection probability moved from 0.08294905199256914% to 0.08922930631854999%, and its predicted unreliability moved from 0.001953498791932192 to 0.0019203288835333207. The change was caused by a completed observation window and existing EWMA. It did not guarantee different proposers or faster finality. Browser verification also checked that unauthorized account access failed and that a mismatched session could not read the account.

## Portals and remaining decisions

The Paired Payment Lab is the simulated banking portal. The existing Ledger Explorer, Simulation and Validators views remain the research surfaces. The portal exposes account-specific manual history, balances, fees, exact paired receipts and per-validator vote and trust evidence. The existing expiring session capability protects reads and writes. The deployment remains single-owner and state is held in memory.

Issuing new ledger accounts still needs an approved funding source, monetary and nonce rules, and decisions about ownership and registration. A distinct observer or customer authentication role also needs approval of the intended audience and data-access policy. Neither is necessary to run the synthetic-account demonstration.
