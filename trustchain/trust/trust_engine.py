"""Trust Engine for TrustChain V2.

Manages:
- Explicit 12-window warm-up (observation windows 0..11; explicit Bad-240 prior = 0.24)
- Strict observation-to-application causality (updates apply only in subsequent slots)
- EWMA smoothing: T_new = (1 - alpha) * T_prev + alpha * raw_trust
- Mandatory trust floor: effective_trust = max(T_new, 0.05) (or 0.0 in isolated ablation)
- Mid-run joiner cold start at the 25th percentile of active effective trust
- Full separation of raw_stake, p_bad, raw_trust, smoothed_trust, effective_trust
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import numpy as np

from trustchain.config import V2Config
from trustchain.validators.registry import PublicValidatorTable


@dataclass(frozen=True)
class TrustSnapshot:
    """Immutable trust state exposed to proposer selection for a slot."""

    trust_version: int            # 0 during warm-up, increments on each post-warmup update
    completed_obs_window: int     # Latest completed observation window (-1 if none)
    is_warmup: bool               # True while completed_obs_window < warmup_windows - 1 (0..11)
    p_bad: np.ndarray             # Predicted P(unreliable Bad-240), or prior 0.24 during warm-up
    raw_trust: np.ndarray         # 1 - p_bad
    smoothed_trust: np.ndarray    # EWMA state
    effective_trust: np.ndarray   # max(smoothed_trust, floor) or 1.0 during warm-up
    is_prior: np.ndarray          # True where value is warm-up/cold-start prior rather than ML inference


class TrustEngine:
    """Stateful causal trust accumulator operating solely on public validator data."""

    def __init__(
        self,
        public_table: PublicValidatorTable,
        config: Optional[V2Config] = None,
        alpha: Optional[float] = None,
        floor: Optional[float] = None,
        use_recency: bool = True,
    ):
        self.public = public_table
        self.config = config or V2Config()
        self.n = public_table.n_validators
        self.alpha = float(self.config.trust_ewma_alpha if alpha is None else alpha)
        self.floor = float(self.config.trust_floor if floor is None else floor)
        self.use_recency = bool(use_recency)

        self.trust_version = 0
        self.latest_completed_window = -1

        prior_p = float(self.config.warmup_prior_p_bad)
        self.p_bad = np.full(self.n, prior_p, dtype=np.float64)
        self.raw_trust = np.full(self.n, 1.0 - prior_p, dtype=np.float64)
        self.smoothed_trust = np.ones(self.n, dtype=np.float64)
        self.effective_trust = np.ones(self.n, dtype=np.float64)
        self.is_prior = np.ones(self.n, dtype=bool)

        # Track whether a validator has completed at least one active window post-join
        self._joined_obs_windows = np.zeros(self.n, dtype=np.int64)
        self._was_active_prev = (public_table.join_window == 0)

    def current_snapshot(self) -> TrustSnapshot:
        """Return immutable snapshot for the start of a slot (zero mid-slot mutation)."""
        is_warmup = (self.latest_completed_window + 1) < self.config.warmup_windows
        return TrustSnapshot(
            trust_version=self.trust_version,
            completed_obs_window=self.latest_completed_window,
            is_warmup=is_warmup,
            p_bad=self.p_bad.copy(),
            raw_trust=self.raw_trust.copy(),
            smoothed_trust=self.smoothed_trust.copy(),
            effective_trust=self.effective_trust.copy(),
            is_prior=self.is_prior.copy(),
        )

    def apply_completed_window(
        self,
        window_idx: int,
        predicted_p_bad: Optional[np.ndarray],
        active_at_window_end: np.ndarray,
    ) -> TrustSnapshot:
        """Incorporate a newly completed observation window for SUBSEQUENT slots.

        During windows 0..11 (warm-up), both systems remain on uniform stake-only
        selection (effective_trust = 1.0, p_bad = explicit 0.24 prior). Once window
        11 completes (12 windows = 12,000 attempts), subsequent slots use ML trust.
        """
        if window_idx != self.latest_completed_window + 1:
            raise ValueError(
                f"Expected sequential window {self.latest_completed_window + 1}, got {window_idx}"
            )
        self.latest_completed_window = window_idx
        n_completed = window_idx + 1

        if n_completed < self.config.warmup_windows or predicted_p_bad is None:
            # Warm-up: maintain explicit Bad-240 prior & uniform effective trust = 1.0
            prior_p = float(self.config.warmup_prior_p_bad)
            self.p_bad.fill(prior_p)
            self.raw_trust.fill(1.0 - prior_p)
            self.smoothed_trust.fill(1.0)
            self.effective_trust.fill(1.0)
            self.is_prior.fill(True)
            self._joined_obs_windows += active_at_window_end.astype(np.int64)
            self._was_active_prev = active_at_window_end.copy()
            return self.current_snapshot()

        p_bad = np.clip(np.asarray(predicted_p_bad, dtype=np.float64), 0.0, 1.0)
        raw_t = 1.0 - p_bad

        # Cold start for newly joined validators: 25th percentile of previously active effective trust
        newly_active = active_at_window_end & (~self._was_active_prev)
        prev_active_mask = self._was_active_prev
        cold_val = (
            float(np.percentile(self.effective_trust[prev_active_mask], self.config.cold_start_percentile))
            if np.any(prev_active_mask)
            else 1.0 - self.config.warmup_prior_p_bad
        )

        # First post-warmup window initializes smoothed_trust cleanly from prior/raw_t
        if self.trust_version == 0:
            if self.use_recency:
                # Start from neutral prior (1 - 0.24 = 0.76) blended with first observation
                base_prior = 1.0 - self.config.warmup_prior_p_bad
                new_smoothed = (1.0 - self.alpha) * base_prior + self.alpha * raw_t
            else:
                new_smoothed = raw_t.copy()
        else:
            if self.use_recency:
                new_smoothed = (1.0 - self.alpha) * self.smoothed_trust + self.alpha * raw_t
            else:
                new_smoothed = raw_t.copy()

        # Apply cold-start pinning for active newcomers during their pinning period
        self._joined_obs_windows += active_at_window_end.astype(np.int64)
        pin_limit = max(0, int(self.config.cold_start_pin_windows))
        still_pinned = active_at_window_end & (self._joined_obs_windows <= pin_limit) & (~(self.public.join_window == 0))
        if np.any(newly_active) or np.any(still_pinned):
            pin_mask = newly_active | still_pinned
            new_smoothed[pin_mask] = cold_val

        eff = np.maximum(new_smoothed, self.floor)
        # Inactive validators retain non-informative prior without contaminating active stats
        self.p_bad = p_bad
        self.raw_trust = raw_t
        self.smoothed_trust = new_smoothed
        self.effective_trust = np.where(active_at_window_end, eff, 1.0)
        self.is_prior = ~active_at_window_end | still_pinned
        self.trust_version += 1
        self._was_active_prev = active_at_window_end.copy()
        return self.current_snapshot()
