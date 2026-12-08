# Banking integration and payment-triggered shadow

## Activation criteria recorded before comparison

- Both experimental candidates must use full 1,000-attempt windows, phase-local coverage, carry-forward, company bias and all 27 history features. Reconstruct only phases required by the measured update schedule and assert compatibility with the offline feature builder.
- Run an independent seed with real sequential payments. A payment-triggered update requires at least one genuine vote attempt on that payment, newly available evidence, and completion of the full phase warm-up. Pending or no-vote/expired payments cannot trigger an update. Any scheduled work already queued is part of the estimation window and is reported separately.
- Only scores available at slot close may affect the next slot. Use the elapsed number of newly recorded network attempts once for the EWMA gain. Keep smoothed trust distinct from floor-adjusted effective trust. Use selection-time eligibility for normalized probabilities. Keep newcomer opportunity counts on the canonical clock, with cold-start behavior checked independently.
- Exercise low coverage, bias, behaviour change, and late joining in controlled fixtures. The values must be finite, the causal and floor invariants must pass, and the diagnostic must report both array storage and measured process memory where available.
- Live activation additionally requires independent predictive validation against an approved outcome set under both the existing and candidate schedules. Compare discrimination, calibration and subgroup stability including late joiners and low coverage. Matching engineering behavior or showing different trust values alone cannot satisfy this requirement.

## Completed banking and permissions

The Banking tab is enabled only for a local backend configured with `TRUSTCHAIN_LOCAL_BANK_ADMIN`. The startup code must contain at least 32 characters. In this mode the existing owner claim requires that code or a valid existing owner capability. The preview is bound to loopback. The code is held outside the repository and is entered only when unlocking local administration.

| Role | Access |
| --- | --- |
| Administrator | Existing owner capability and owner WebSocket, research details, preparation, network advancement, reset, profile assignment and revocation, observer-code issuance. |
| Customer | Account-bound capability, two current balances, fees, customer-related payment history and receipts. A submitted payment derives its sender on the server. The backend may run only until that specific payment resolves. |
| Read-only observer | Polls an explicit aggregate endpoint with scenario, slot, status, attempt count, trust version and committed counts. No customer records, mutation routes or owner WebSocket. |

Assignments are exclusive per synthetic account. Codes are opaque, stored as digests and cleared on session reset or process restart. The owner can revoke a customer or rotate the observer code. Customer credentials are session-scoped capabilities for a local demonstration. There is no durable banking persistence, public registration, account issuance or external service.

Customer submissions share the same authoritative paired receipts, votes, ledgers and trust versions as the research page. Resubmitting the same key returns the existing payment. The request schema rejects a caller-supplied sender. Both ledgers conserve funds separately. Previously scheduled traffic stays in the original queues. The customer action neither advances scheduled arrivals nor changes trust methodology.

## Implementation references

- `backend/demo_bank.py` implements scoped customer and observer handlers and controlled assignments.
- `backend/main.py` gates the owner bootstrap and checks loopback access for the demo. The existing owner WebSocket remains owner-only.
- `backend/session_manager.py` clears role state with the simulation generation and retains the existing authoritative payment engine.
- `frontend/src/pages/BankingPage.tsx` implements customer, administrator and observer views. `frontend/src/components/PaymentLab.tsx` refreshes research data from the shared session and labels network-wide trust updates.
- `scripts/payment_trust_shadow.py` selects only the phases required for fixed cadence and genuine payment boundaries, spends a gain per newly elapsed attempt count, and keeps smoothed scores and floor-adjusted scores separate. `scripts/rolling_trust_shadow.py` can stop at the last required endpoint of an experimental phase.
- `tests/test_demo_bank.py` covers local role enforcement and idempotency. `tests/test_rolling_trust_shadow.py` covers the controlled observations, pinning and active-stake probabilities.

## Independent-seed demonstration

Seed 1937 reached learned trust version 1 at slot 138 with 12,014 voting attempts. Both ledgers had admitted 12,269 scheduled requests and had 255 outstanding each. Preparation took 10.06 seconds in the completed instrumented run. The customer then sent three 100-unit payments, each with a 10-unit fee on each committed ledger. No new scheduled requests were admitted during the sequence.

| Payment | Traditional PoS | TrustChain | Manual and other TrustChain attempts |
| --- | --- | --- | --- |
| 40000 | Validator 532, slot 139, 12.264 s | Validator 536, slot 139, 12.264 s | 1 manual, 182 other |
| 40001 | Validator 276, slot 140, 183.394 ms | Validator 280, slot 140, 180.478 ms | 1 manual, 1 other |
| 40002 | Validator 467, slot 141, 174.580 ms | Validator 472, slot 141, 174.580 ms | 1 manual, 1 other |

Both ledgers committed all three payments, conserved funds, and used identical finality on two of them. All three used live TrustChain version 1; no live inference occurred during them. Duplicate retries returned the original IDs. An explicitly requested advance after the sequence supplied the remainder of the diagnostic tape and reached the second control update.

## Payment-triggered feasibility

The frozen control reproduced both learned predictions at attempts 12,000 and 13,000. The fixed-250 shadow evaluated at 12,250, 12,500, 12,750 and 13,000. At 13,000 its largest effective-trust difference from the original control was 0.206031. The payment-triggered shadow evaluated after actual resolution at attempts 12,197, 12,199 and 12,201, first eligible in slots 140, 141 and 142. The first elapsed interval included 14 tail attempts from the preparation slot that were beyond the 12,000-attempt inference boundary, then one manual and 182 previously queued attempts. Each subsequent interval contributed two genuine attempts. Each reported event was in a distinct slot; when a candidate emits several predictions in a slot, only the last score can be used for the next proposer draw.

| Inference trigger | Elapsed evidence since last inference input | EWMA gain | Largest effective-trust step |
| --- | ---: | ---: | ---: |
| Payment 40000 | 197 | 0.06785320 | 0.04462347 |
| Payment 40001 | 2 | 0.00071310 | 0.00043714 |
| Payment 40002 | 2 | 0.00071310 | 0.00042971 |

Validator 000 had the same predicted unreliability, 0.00524322, at all three payment-triggered inferences. Its smoothed and effective trust rose from 0.84253106 to 0.84274808 across those three shadow updates through smoothing. Its probability moved from 0.084516% to 0.084542%. These are experimental estimates. Live proposer selection never used them.

The diagnostic stores votes once, reconstructs only three observed payment offsets plus the fixed-phase set, and releases each observer before replaying the next. Full phase prefixes remain necessary for exact expanding history and accumulated bias. The seven serial replays took 26.76 seconds total. Packed arrays occupied 4,488,000 bytes and one observer's NumPy arrays occupied 22,512,000 bytes. These counts exclude other allocations. Shadow process memory was unavailable in the instrumented run. A separate sample of the running localhost backend showed 225,648,640 bytes working set, which is an idle-preview measurement rather than shadow memory or hosting usage.

The normalized probability calculation uses the next slot's active validators. Experimental estimates carry canonical newcomer priors for validators still pinned and do not increment the canonical pin clock. Controlled fixtures verified carry-forward under low coverage, changing company bias, exact bias decay, floor effects, newcomer pinning and inactive stake exclusion. This is an engineering check of the update policy. It does not validate candidate predictions on independently labelled late joiners or other subgroups.

**Decision:** The operational cadence remains 1,000 attempts with EWMA alpha 0.30 in all modes. Matching time-weighted retention cannot establish predictive reliability under shifted histories. Before activating either faster candidate, an approved independent outcome set is needed to compare calibration and discrimination against the frozen control, including low-coverage, late-joining and changing-behaviour groups. The measured deviations and unchanged prediction alone establish neither predictive improvement nor degradation. No retraining or sealed data access occurred.

## Verification and open decisions

Eleven focused tests passed. A separate two-slot Automatic Simulation smoke check used common arrivals and conserved both ledgers. The browser verified administrator, customer and observer access, cross-account receipt denial, duplicate requests, owner-only WebSocket access, genuine payment settlement, research synchronization, a narrow mobile layout and the non-sticky receipt header. Both protected canvas and chart source hashes matched the approved versions. The build passed with the existing bundle-size warning. Nothing was deployed or pushed.

Local access is through **Banking → Administrator**, then use the operator's local code. Start Individual Mode from research controls, optionally prepare it, then assign accounts. Enter a customer or observer code in a separate browser profile to demonstrate that role independently. The backend restart for this update cleared the prior in-memory session. A new ledger account still requires approved issuance rules. The current observer scope is aggregate-only, and broadening it would require a data-access decision.
