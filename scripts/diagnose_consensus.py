"""Compare the original shortcut and corrected engine without sealed evaluation."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trustchain.experiments.paired_runner import run_paired_seed
from trustchain.ml.scorer import OfflineTrustScorer
from trustchain.simulation import slot_engine


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["shadow", "corrected"])
    parser.add_argument("output", type=Path)
    parser.add_argument("--seeds", type=int, nargs="+", default=[2001, 2002, 2003])
    parser.add_argument("--requests", type=int, default=30_000)
    args = parser.parse_args()
    metrics = []
    counts = Counter()
    original = slot_engine.evaluate_block_consensus

    def observe(*pos, **kw):
        result = original(*pos, **kw)
        if args.phase == "shadow":
            votes = kw["votes_matrix"]
            stake = kw["registry"].stake_int[result.on_time_mask]
            eligible = result.total_active_stake_int
            if eligible and len(result.tx_results) and 3 * result.on_time_stake_int < 2 * eligible:
                no_stake = stake @ ~votes[result.on_time_mask]
                suppressed = 3 * no_stake > eligible
                if any(tx.outcome != -1 for tx in result.tx_results):
                    raise RuntimeError("Shadow requires the original engine")
                counts["shortcut_attempts"] += len(result.tx_results)
                counts["masked_rejections"] += int(np.count_nonzero(suppressed))
        return result

    with args.output.open("x", encoding="utf-8") as output:
        scorer = OfflineTrustScorer.load()
        assert len(scorer.bundle.feature_names) == 27
        slot_engine.evaluate_block_consensus = observe
        try:
            for scenario in ("baseline", "bad_rich"):
                for seed in args.seeds:
                    counts.clear()
                    result = run_paired_seed(seed, scenario, args.requests, scorer, include_hidden_eval=False)
                    trad, tc = result.traditional_run, result.trustchain_run
                    warmup = [s for s in tc.slot_records if s.is_warmup]
                    parity = all(
                        (slot.proposer_id, slot.accepted_count, slot.rejected_count, slot.undecided_count)
                        == (other.proposer_id, other.accepted_count, other.rejected_count, other.undecided_count)
                        for slot, other in zip(warmup, trad.slot_records)
                    ) and len(trad.slot_records) >= len(warmup)
                    scored = [row for row in tc.trust_rows if not row["is_prior"]]
                    versions = {s.slot_idx: s.trust_version for s in tc.slot_records}
                    applied = sorted({row["applied_from_slot"] for row in scored})
                    next_slot = all(
                        versions[slot] > versions[slot - 1] for slot in applied if slot in versions
                    )
                    row = dict(scenario=scenario, seed=seed, shadow=dict(counts), warmup_parity=parity,
                               scoring_rows=len(scored), probabilities_valid=all(0 <= x["p_bad"] <= 1 for x in scored),
                               next_slot_application=next_slot, sides={})
                    for side, run, run_metrics in (("traditional", trad, result.traditional_metrics),
                                                    ("trustchain", tc, result.trustchain_metrics)):
                        row["sides"][side] = dict(
                            committed=run.total_committed, requests=run.total_requests,
                            conservation=run.conservation_ok,
                            missed_or_empty=run_metrics["m3_missed_or_empty_rate"],
                            wrongly_accepted_invalid=run.wrongly_accepted_invalid,
                            wrongly_rejected_valid=run.wrongly_rejected_valid,
                        )
                    metrics.append(row)
                    print(json.dumps(row), flush=True)
                    del result, trad, tc, scored
        finally:
            slot_engine.evaluate_block_consensus = original
        json.dump(dict(phase=args.phase, model=scorer.bundle.model_version, runs=metrics), output, indent=2)


if __name__ == "__main__":
    main()
