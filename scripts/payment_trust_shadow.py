"""Payment-triggered inference over a bounded offline voting tape."""

from time import perf_counter

import numpy as np


def propose_shadow_update(previous_smoothed, predicted, elapsed, config, active, pinned, canonical_effective, raw_stake):
    """Estimate unpinned validators and keep the canonical newcomer gate."""
    if elapsed <= 0:
        raise ValueError("A shadow update requires newly elapsed voting evidence")
    gain = 1 - (1 - config.trust_ewma_alpha) ** (elapsed / config.window_size)
    estimate = previous_smoothed + gain * ((1 - predicted) - previous_smoothed)
    # Canonical prior supplies the pinned smoothed value separately at the caller.
    estimate = np.where(active & ~pinned, estimate, previous_smoothed)
    effective = np.where(active, np.maximum(estimate, config.trust_floor), 1.0)
    effective = np.where(active & pinned, canonical_effective, effective)
    weights = np.where(active, raw_stake * effective, 0)
    probabilities = weights / weights.sum()
    np.testing.assert_allclose(probabilities.sum(), 1.0)
    assert np.all(probabilities[~active] == 0)
    assert np.all(effective[active] >= config.trust_floor)
    return estimate, effective, probabilities, gain


def evaluate_payments(shadow, scorer, public, decisions, live_slots, pinned_at_slot):
    """Replay each needed phase once, up to its last requested endpoint."""
    started = perf_counter()
    fixed_offsets = {0, 250, 500, 750}
    points = {item["end"] for item in decisions if item["manual_attempts"] > 0}
    points = {end for end in points if 12_000 < end <= shadow.count}
    phases = {}
    metrics = {}
    for offset in sorted(fixed_offsets | {end % 1_000 for end in points}):
        requested = [end for end in points if end % 1000 == offset]
        phase_scores, metrics[offset] = shadow.replay(
            offset, scorer, through=None if offset in fixed_offsets else max(requested),
        )
        phases[offset] = phase_scores
    control = {end: (eligible_slot, predicted) for end, eligible_slot, predicted in phases[0]}
    assert len(control) >= 1
    control_end = max(control)
    initial_slot, _ = control[12_000]
    base = live_slots[initial_slot]
    blocks_by_end = {}
    seen = 0
    for block in shadow.blocks:
        size = block.outcomes.size
        for end in points:
            if seen < end <= seen + size:
                blocks_by_end[end] = block.context["slot_idx"]
        seen += size

    def update_series(entries):
        previous_end, last_slot = 12_000, initial_slot
        smooth, effective = base.smoothed_trust.copy(), base.effective_trust.copy()
        report = []
        entries = list(entries)
        for index, (end, eligible_slot, prediction) in enumerate(entries):
            actual = live_slots[eligible_slot]
            active = public.join_window <= ((eligible_slot * shadow.config.txs_per_slot_equiv) // shadow.config.window_size)
            pinned = pinned_at_slot[eligible_slot] & active
            starting = np.where(pinned | ~active, actual.smoothed_trust, smooth)
            smooth, adjusted, probability, gain = propose_shadow_update(
                starting, prediction, end - previous_end, shadow.config, active, pinned,
                actual.effective_trust, public.stake,
            )
            assert eligible_slot >= last_slot
            stats = {
                "attempt": end, "new_attempts": end - previous_end, "next_slot": eligible_slot,
                "new_eligible_slot": eligible_slot > last_slot,
                "eligible_for_selection": index == len(entries) - 1 or entries[index + 1][1] > eligible_slot,
                "gain": gain,
                "max_smoothed_difference": float(np.max(np.abs(smooth - actual.smoothed_trust))),
                "max_effective_difference": float(np.max(np.abs(adjusted - actual.effective_trust))),
                "max_effective_step": float(np.max(np.abs(adjusted - effective))),
                "validator_000_predicted_unreliability": float(prediction[0]),
                "validator_000_smoothed": float(smooth[0]), "validator_000_effective": float(adjusted[0]),
                "validator_000_probability": float(probability[0]),
            }
            report.append(stats)
            previous_end, last_slot, effective = end, eligible_slot, adjusted
        return report

    fixed_scores = sorted(score for phase in fixed_offsets for score in phases[phase]
                          if 12_000 < score[0] <= control_end)
    shadow_predictions = {end: (eligible_slot, predicted) for scores in phases.values() for end, eligible_slot, predicted in scores}
    payment_entries = sorted((end, shadow_predictions[end][0], shadow_predictions[end][1]) for end in points)
    for end, eligible, _ in payment_entries:
        expected_slot = next(item["slot"] for item in decisions if item["end"] == end)
        assert expected_slot >= blocks_by_end[end] + 1 >= eligible
        # A paired result can arrive after the last voting attempt. Delay until that result exists.
    result_slots = {item["end"]: item["slot"] for item in decisions if item["manual_attempts"] > 0}
    payment_updates = update_series((end, result_slots[end], prediction) for end, _, prediction in payment_entries)
    tape_bytes = sum(block.votes.nbytes + block.outcomes.nbytes + block.senders.nbytes + block.receivers.nbytes
                     + sum(v.nbytes for v in block.context.values() if isinstance(v, np.ndarray)) for block in shadow.blocks)
    return {"tape_attempts": shadow.count, "tape_array_bytes": tape_bytes,
            "runtime_seconds": perf_counter() - started, "phases": metrics, "fixed_250": update_series(fixed_scores),
            "payment_candidates": payment_updates, "payment_inputs": decisions, "control_attempts": sorted(control)}
