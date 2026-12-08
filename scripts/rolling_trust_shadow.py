"""Isolated, bounded replay of genuine 1,000-attempt observation windows."""

from dataclasses import dataclass
from time import perf_counter

import numpy as np
import pandas as pd

from trustchain.features.observation import ObservationTrackerV2, add_causal_history_features
from trustchain.ml.scorer import IncrementalHistoryTracker


@dataclass
class PackedBlock:
    context: dict
    votes: np.ndarray
    outcomes: np.ndarray
    senders: np.ndarray
    receivers: np.ndarray

    def replay(self, observer, skip):
        votes = np.unpackbits(self.votes, axis=1, count=len(self.outcomes)).astype(bool)
        return observer.record_block_attempts(
            **self.context, votes_matrix=votes[:, skip:], outcomes=self.outcomes[skip:],
            senders=self.senders[skip:], receivers=self.receivers[skip:],
        )


class RollingShadow:
    """Retain one tape and replay phases serially with the operational observer."""

    def __init__(self, config, n_validators, limit=13_000):
        if config.window_size != 1_000 or not 1_000 <= limit <= 18_000:
            raise ValueError("Rolling shadow requires a bounded tape and the operational window")
        self.config = config
        self.n = n_validators
        self.limit = limit
        self.blocks = []
        self.count = 0
        self.control = []

    def record(self, args, closed, control_prediction):
        for row in closed:
            if (row.window_idx + 1) * 1000 <= self.limit:
                self.control.append((row, control_prediction(row)))
        count = min(len(args["outcomes"]), self.limit - self.count)
        if count <= 0:
            return
        context = {key: args[key].copy() if isinstance(args[key], np.ndarray) else args[key]
                   for key in ("slot_idx", "bundle_reply_ms", "on_time_mask", "active_mask", "validator_ids")}
        block = PackedBlock(
            context, np.packbits(args["votes_matrix"][:, :count], axis=1),
            *(np.array(args[key][:count], dtype=np.int64) for key in ("outcomes", "senders", "receivers")),
        )
        self.blocks.append(block)
        self.count += count

    def replay(self, offset, scorer, *, through=None):
        start = perf_counter()
        observer = ObservationTrackerV2(self.n, self.config)
        history = IncrementalHistoryTracker(self.n, self.config)
        end = offset
        skip = offset
        records, scores, features = [], [], []
        for block in self.blocks:
            if through is not None and end >= through:
                break
            size = len(block.outcomes)
            if skip >= size:
                skip -= size
                continue
            for row in block.replay(observer, skip):
                end += self.config.window_size
                records.append(row.df)
                matrix = history.push_window(row.df)
                features.append(matrix)
                if offset == 0:
                    live, expected_prediction = self.control[row.window_idx]
                    assert row.df.equals(live.df)
                    np.testing.assert_array_equal(row.peer_bias_max, live.peer_bias_max)
                    np.testing.assert_array_equal(row.hist_bias_max, live.hist_bias_max)
                if row.window_idx + 1 >= self.config.warmup_windows:
                    prediction = scorer.score_feature_matrix(matrix)
                    assert np.isfinite(prediction).all() and ((0 <= prediction) & (prediction <= 1)).all()
                    if offset == 0:
                        np.testing.assert_array_equal(prediction, expected_prediction)
                    scores.append((end, row.closed_at_slot + 1, prediction))
            skip = 0
        if through is None:
            assert observer.current_window_idx == (self.count - offset) // 1000
            assert observer.attempts_in_window == (self.count - offset) % 1000
        else:
            assert end == through
        offline = add_causal_history_features(pd.concat(records, ignore_index=True), self.config)
        np.testing.assert_allclose(np.concatenate(features), offline[list(self.config.history_features)].to_numpy(),
                                   rtol=1e-13, atol=1e-13)
        return scores, {
            "windows": observer.current_window_idx, "open_attempts": observer.attempts_in_window,
            "raw_array_bytes": sum(value.nbytes for value in vars(observer).values() if isinstance(value, np.ndarray)),
            "seconds": perf_counter() - start,
        }

    def evaluate(self, scorer, raw_stake):
        phases = {}
        results = {}
        for offset in (0, 1, 250, 500, 750):
            phases[offset], results[offset] = self.replay(offset, scorer)
        baseline_start = 1 - self.config.warmup_prior_p_bad
        windows = phases[0]
        assert len(windows) == 2
        alpha = self.config.trust_ewma_alpha
        first_trust = (1 - alpha) * baseline_start + alpha * (1 - windows[0][2])
        control_after = (1 - alpha) * first_trust + alpha * (1 - windows[1][2])
        estimate = first_trust.copy()
        previous_end, previous_slot = windows[0][:2]
        updates = []
        for end, slot, prediction in sorted(score for phase in (0, 250, 500, 750)
                                            for score in phases[phase] if score[0] > previous_end):
            stride = end - previous_end
            gain = 1 - (1 - alpha) ** (stride / self.config.window_size)
            assert slot >= previous_slot and stride > 0
            raw = 1 - prediction
            updated = (1 - gain) * estimate + gain * raw
            assert np.max(np.abs(updated - estimate)) <= gain + 1e-12
            weights = raw_stake * np.maximum(updated, self.config.trust_floor)
            np.testing.assert_allclose((weights / weights.sum()).sum(), 1.0)
            updates.append({"end_attempt": end, "applied_from_slot": slot,
                            "max_effective_step": float(np.max(np.abs(updated - estimate))),
                            "p95_prediction_shift_from_first": float(np.quantile(np.abs(prediction - windows[0][2]), .95))})
            previous_end, previous_slot, estimate = end, slot, updated
        np.testing.assert_allclose((1 - (1 - (1 - alpha) ** .25)) ** 4, 1 - alpha)
        tape_bytes = sum(block.votes.nbytes + block.outcomes.nbytes + block.senders.nbytes + block.receivers.nbytes
                         + sum(val.nbytes for val in block.context.values() if isinstance(val, np.ndarray))
                         for block in self.blocks)
        return {"recorded_once": self.count, "packed_array_bytes": tape_bytes, "phases": results, "updates": updates,
                "attempt_12001_p95_prediction_shift": float(np.quantile(np.abs(phases[1][0][2] - windows[0][2]), .95)),
                "p95_effective_difference_at_13000": float(np.quantile(np.abs(estimate - control_after), .95)),
                "max_effective_difference_at_13000": float(np.max(np.abs(estimate - control_after)))}
