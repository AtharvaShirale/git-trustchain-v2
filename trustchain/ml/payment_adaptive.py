"""Bounded observations and coverage-aware scoring for settled payments."""
from collections import deque
from dataclasses import dataclass, replace

import numpy as np


@dataclass
class AttemptBlock:
    start: int
    end: int
    args: dict
    votes: np.ndarray

    def replay(self, observer, low, high, *, exposure_only=False):
        part = slice(max(0, low - self.start), min(self.end, high) - self.start)
        args = dict(self.args)
        for name in ("outcomes", "senders", "receivers"):
            args[name] = args[name][part]
        votes = np.unpackbits(self.votes, axis=1, count=self.end - self.start).astype(bool)
        return observer.record_block_attempts(**args, votes_matrix=votes[:, part], exposure_only=exposure_only)


class PaymentAdaptiveTrust:
    """Keep at most two canonical anchors and their recent packed vote evidence."""

    def __init__(self, observer, history, scorer):
        self.config = observer.config
        self.n = observer.n
        self.scorer = scorer
        self.blocks = deque()
        self.anchors = deque([(0, observer.fork_boundary(checkpoint=True), history.fork())], maxlen=2)
        self.boundaries = {}
        self.end = 0
        self.last_vote = np.zeros(self.n, dtype=np.int64)
        self.last_inference = 0
        self.canonical_closed_at_slot = -1
        self.snapshot = None
        self.status = None
        observer.on_close = self.capture_boundary

    def record(self, args):
        end = self.end + len(args["outcomes"])
        context = {k: np.array(v, copy=True) if k != "slot_idx" else v
                   for k, v in args.items() if k != "votes_matrix"}
        self.blocks.append(AttemptBlock(self.end, end, context, np.packbits(args["votes_matrix"], axis=1)))
        voters = context["on_time_mask"] & context["active_mask"]
        self.last_vote[voters] = end
        self.end = end

    def capture_boundary(self, observer):
        self.boundaries[observer.current_window_idx] = observer.fork_boundary(checkpoint=True)

    def close(self, closed, history):
        end = (closed.window_idx + 1) * self.config.window_size
        self.anchors.append((end, self.boundaries.pop(closed.window_idx), history.fork()))
        while self.blocks and self.blocks[0].end <= self.anchors[0][0]:
            self.blocks.popleft()
        self.last_inference = end
        self.canonical_closed_at_slot = closed.closed_at_slot
        self.clear()

    def clear(self):
        self.snapshot = None
        self.status = None

    def evaluate(self, canonical, active, companies, payment_voted):
        if not payment_voted:
            return {"status": "no_payment_votes"}
        if canonical.is_warmup:
            return {"status": "warming_up"}
        if self.end <= self.last_inference:
            return {"status": "no_new_window_evidence"}
        window = self.config.window_size
        origin, anchor, prior = self.anchors[0]
        start = self.end - window
        if not origin <= start < origin + window:
            raise RuntimeError("Rolling observation anchor is out of range")

        observer = anchor.fork_boundary()
        if observer.c < companies:
            observer.reserve_account_columns(companies)
        if origin < start:
            for block in self.blocks:
                if block.start >= start:
                    break
                if block.end > origin:
                    block.replay(observer, origin, start, exposure_only=True)
            observer.promote_partial_company_exposures()

        closed = []
        for block in self.blocks:
            if block.end > start:
                closed.extend(block.replay(observer, start, self.end))
        if len(closed) != 1:
            raise RuntimeError("Adaptive inference requires one complete rolling window")
        row = closed[0]
        covered = row.votes_cast >= self.config.min_votes_window
        eligible = active & ~canonical.is_prior
        scored = eligible & covered & (self.last_vote > self.last_inference)
        retain = eligible & covered & ~scored
        fallback = active & ~scored & ~retain
        base = self.snapshot or canonical
        mode = np.full(self.n, "inactive", dtype=object)
        mode[fallback] = "canonical_low_coverage"
        mode[active & canonical.is_prior] = "canonical_prior"
        mode[retain] = "retained"
        mode[scored] = "model"
        previous = self.last_inference
        if np.any(scored):
            matrix = prior.fork().push_window(row.df)
            prediction = self.scorer.score_feature_matrix(matrix)
            if prediction.shape != (self.n,) or not np.all(np.isfinite(prediction)):
                raise RuntimeError("Adaptive prediction is invalid")
            gain = 1 - (1 - self.config.trust_ewma_alpha) ** (min(self.end - previous, window) / window)
            smooth = base.smoothed_trust + gain * (1 - prediction - base.smoothed_trust)
            p_bad = np.where(scored, prediction, base.p_bad)
            smooth = np.where(scored, smooth, base.smoothed_trust)
        else:
            gain = 0.0
            p_bad, smooth = base.p_bad, base.smoothed_trust

        use_adaptive = scored | retain
        p_bad = np.where(use_adaptive, p_bad, canonical.p_bad)
        smooth = np.where(use_adaptive, smooth, canonical.smoothed_trust)
        effective = np.where(use_adaptive, np.maximum(smooth, self.config.trust_floor), canonical.effective_trust)
        changed_fallback = np.any(effective != base.effective_trust)
        event = {
            "status": "model" if np.any(scored) else "canonical_fallback" if changed_fallback else "no_new_validator_evidence",
            "window_end_attempt": self.end, "window_start_attempt": start,
            "new_attempts": self.end - previous, "gain": gain,
            "scored_validators": int(scored.sum()), "retained_validators": int(retain.sum()),
            "canonical_validators": int(fallback.sum()),
        }
        self.status = (mode, row.votes_cast)
        self.last_inference = self.end
        if np.any(scored) or changed_fallback:
            self.snapshot = replace(canonical, trust_version=canonical.trust_version + 1,
                                    p_bad=p_bad, raw_trust=1 - p_bad, smoothed_trust=smooth,
                                    effective_trust=effective)
        return event
