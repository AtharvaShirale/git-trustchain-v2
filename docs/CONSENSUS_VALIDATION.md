# Consensus correction validation protocol

The following criteria are fixed before inspecting shadow results. Run matched baseline and bad-rich inputs at seeds 2001–2003 and 30,000 generated requests per side. The shadow runs the original control flow and checks how often the shortcut masks a raw-stake rejection. Run the same matrix with the correction and the existing model. Exclude the sealed evaluation data and held-out labels.

1. Require zero conservation failures or negative balances, exact paired warm-up proposer/decision parity, and at least one non-prior trust update per TrustChain run. Require finite probabilities in [0, 1] from the original 27-feature artifact and exact next-slot application.
2. Require no new consensus-accepted overlay-invalid events relative to the matched original run on either policy, and investigate any change in consensus-rejected overlay-valid events. A verified implementation of the written rejection rule may increase the latter metric. Report both separately and keep prior outputs versioned.
3. As a workload regression gate, require corrected TrustChain commitment rates and missed-or-empty slot rates to stay within 2 percentage points of the original matched TrustChain rates in each run. Require the median three-seed TrustChain-versus-PoS commitment-rate difference in each scenario to stay within 2 percentage points of its original value. These are engineering screening tolerances for the frozen scorer, not proof of scientific equivalence, classification accuracy, or calibration.
4. A gate failure requires investigation before interpreting results. Label-based validation is distinct and needs an authorized evaluation protocol. A change to the model, labels, population or observation methodology requires approval.

## Reproduction and lineage

- Original code baseline is Git commit `8fc0010`. The independent shadow read on each original attempt observes the actual on-time NO stake without changing the result or engine state. The old binary and artifacts are preserved.
- The matched diagnostic outputs are `outputs/consensus_shadow_v2.1_retry.json` and `outputs/consensus_corrected_v2.1.json`. All engineering gates passed. There were zero shortcut attempts and zero masked rejections in 360,000 offered requests across the twelve side runs. Both safety counters were zero on every side, and committed counts, missed-or-empty rates and all measured gate fields matched. The corrected run recorded 108,000 non-prior validator/window scores and preserved paired warm-up parity.
- The targeted synthetic regression contains 34 of 100 stake voting NO inside the deadline with only 50 of 100 total on-time stake. It verifies rejection at that reply and also covers an undecidable transaction in the same block. A separate case preserves the strict one-third boundary. This confirms the bug can occur even though the diagnostic matrix did not exercise it naturally.
- The larger matched rerun uses the historical scoped plan of ten 200,000-request baseline pairs and three 60,000-request seeds per scenario and ablation. New outputs use `outputs/research_consensus_v2.1` with the held-out diagnostic and per-validator exports disabled. The separate scale run writes to the same versioned directory. Existing published and offline exports remain in place.
- Published historical baseline hashes are `894754a1934eda48afd928b76b0e5482ec3dd6633894608ccfadaaaec2e6fbca` for analytics and `384971cb7b83122984544726a06b55cdbbfa2bd5dd92b69f0c192e5a524d6ad8` for the scale summary.

## Scoped rerun results

All 46 matched pairs completed, including baseline, scenarios and ablations. Both versions cover 8,320,000 offered requests across 92 side runs. The corrected rerun took about 70.3 minutes on the local workstation. Both M7 counters remained zero on every side run. Other metrics changed in six side runs under the same published inputs.

| Count across the scoped matrix | Traditional historical → corrected | TrustChain historical → corrected |
| --- | --- | --- |
| Committed | 3,935,012 → 3,935,013 | 3,929,825 → 3,929,826 |
| Rejected | 213,378 → 213,378 | 163,151 → 163,081 |
| Expired | 11,553 → 11,553 | 66,975 → 67,044 |
| Pending at end | 0 → 0 | 0 → 0 |

The TrustChain count changes occurred in the no-ML ablation at seed 2002. The reporting includes lifecycle, latency, utilization and proposer metrics even when the consensus safety counters are zero. The corrected runs reuse the existing scorer and no-bias model wherever the corresponding method calls for them. The results establish behaviour under this scoped matrix. Held-out predictive calibration and accuracy require a separately authorized evaluation.
