"""Calibrate voting deadline D and slow-proposer delay on development runs.

Measures honest vs slow validator deadline miss rates across candidate D values
on a 120-slot development simulation (seed=101, stake-only).
Target calibration:
  - Honest miss rate < 1.0% under ordinary conditions
  - Slow validator miss rate meaningfully higher (~25% to 50%)
"""

from __future__ import annotations

import sys
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trustchain.config import BankConfig, V2Config
from trustchain.bank import ExogenousDemandGenerator
from trustchain.validators import load_public_validators, load_world_registry
from trustchain.simulation import SlotSimulatorV2


def main() -> None:
    base_cfg = V2Config()
    bank_cfg = BankConfig()
    registry = load_world_registry(config=base_cfg)
    public = load_public_validators(config=base_cfg)

    n_req = 12_000  # ~125 slots at 8 req/s
    reqs = ExogenousDemandGenerator(seed=101, bank_config=bank_cfg, sim_config=base_cfg).generate_requests(n_req)

    # First run with generous deadline to collect empirical bundle_reply_ms distribution
    probe_cfg = V2Config(voting_deadline_ms=10_000.0)
    sim = SlotSimulatorV2(
        registry=registry,
        public_table=public,
        requests=reqs,
        policy="traditional",
        seed=101,
        scorer_mode="stake_only",
        config=probe_cfg,
        bank_config=bank_cfg,
        capture_live_detail=True,
    )

    honest_replies = []
    slow_replies = []
    honest_mask = registry.is_honest
    slow_mask = registry.is_honest_unreliable_slow

    while not sim.is_finished():
        bundle = sim.step_slot(capture_detail=True)
        if bundle is None or bundle.slot_record.block_tx_count == 0:
            continue
        # Inspect normal-proposer slots for baseline D calibration
        prop_type = str(registry.behavior_type[bundle.slot_record.proposer_id])
        if prop_type == "honest_unreliable_slow":
            continue
        replies = np.asarray(bundle.validator_states["reply_ms"], dtype=np.float64)
        honest_replies.append(replies[honest_mask])
        slow_replies.append(replies[slow_mask])

    h_arr = np.concatenate(honest_replies)
    s_arr = np.concatenate(slow_replies)
    print(f"Honest reply_ms quantiles (50/90/99/99.5): {np.percentile(h_arr, [50, 90, 99, 99.5]).round(1)}")
    print(f"Slow   reply_ms quantiles (25/50/75/90):   {np.percentile(s_arr, [25, 50, 75, 90]).round(1)}")
    print("\nCandidate deadline sweep:")
    for d in (450, 500, 550, 600, 650, 700, 750, 800, 850, 900, 1000, 1200):
        h_miss = float(np.mean(h_arr > d) * 100.0)
        s_miss = float(np.mean(s_arr > d) * 100.0)
        print(f"  D = {d:4d} ms | Honest miss = {h_miss:5.2f}% | Slow miss = {s_miss:5.2f}%")


if __name__ == "__main__":
    main()
