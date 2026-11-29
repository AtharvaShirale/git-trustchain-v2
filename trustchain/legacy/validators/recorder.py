"""Metrics Recorder and Feature Extraction module for TrustChain.
Tracks per-round validator statistics, computes the 9 behavioral factors per window,
evaluates exact Beta-Binomial peer-relative bias scores, and handles history decay and carry-forward.
"""

from typing import Optional, List, Dict
import numpy as np
import pandas as pd
from scipy.special import betainc

from .config import Config
from .registry import ValidatorRegistry


class MetricsRecorder:
    """Records round-by-round consensus data and produces window factor matrices."""

    def __init__(self, registry: ValidatorRegistry, config: Optional[Config] = None):
        self.registry = registry
        self.config = config or registry.config
        n = registry.n_validators
        c = self.config.n_companies

        # Cumulative company counters across rounds (decayed by 0.9 at window close)
        self.N = np.zeros((n, c), dtype=np.float64)  # votes cast touching company
        self.D = np.zeros((n, c), dtype=np.float64)  # disagreements touching company

        # Window-level counters (reset at window close)
        self.k_non_skipped = 0
        self.votes_cast = np.zeros(n, dtype=np.int64)
        self.approvals = np.zeros(n, dtype=np.int64)
        self.votes_cast_accepted = np.zeros(n, dtype=np.int64)
        self.approvals_accepted = np.zeros(n, dtype=np.int64)
        self.votes_cast_rejected = np.zeros(n, dtype=np.int64)
        self.rejections_rejected = np.zeros(n, dtype=np.int64)
        self.disagreements = np.zeros(n, dtype=np.int64)

        # Store relative latencies for each validator in current window
        self.rel_latencies: List[List[float]] = [[] for _ in range(n)]

        # Previous window factors 2..7 for carry-forward
        # (latency_rel_mean, latency_rel_p95, approve_rate, agree_accept, agree_reject, disagree_rate)
        self.prev_factors_2_to_7: Optional[np.ndarray] = None

    def record_round(
        self,
        votes: np.ndarray,
        latencies: np.ndarray,
        online: np.ndarray,
        active: np.ndarray,
        outcome: int,
        sender: int,
        receiver: int,
    ) -> None:
        """Record statistics for one transaction round.
        
        Skipped rounds (outcome == -1) are completely ignored.
        """
        if outcome == -1:
            return

        self.k_non_skipped += 1
        voters = online & active
        if not np.any(voters):
            return

        voter_indices = np.where(voters)[0]
        v_votes = votes[voter_indices]
        v_lats = latencies[voter_indices]

        # 1. Update votes cast & approvals
        self.votes_cast[voter_indices] += 1
        self.approvals[voter_indices] += np.where(v_votes, 1, 0)

        # 2. Outcome agreement/disagreement splits
        if outcome == 1:
            self.votes_cast_accepted[voter_indices] += 1
            self.approvals_accepted[voter_indices] += np.where(v_votes, 1, 0)
            disagree_mask = ~v_votes
        else:  # outcome == 0
            self.votes_cast_rejected[voter_indices] += 1
            self.rejections_rejected[voter_indices] += np.where(~v_votes, 1, 0)
            disagree_mask = v_votes

        disagree_indices = voter_indices[disagree_mask]
        self.disagreements[disagree_indices] += 1

        # 3. Relative latency: validator latency / median latency of voters in this round
        median_lat = float(np.median(v_lats))
        if median_lat > 0:
            rel_lats = v_lats / median_lat
            for idx, r_lat in zip(voter_indices, rel_lats):
                self.rel_latencies[idx].append(float(r_lat))

        # 4. Update company counters N and D for sender and receiver
        # For sender
        self.N[voter_indices, sender] += 1.0
        if len(disagree_indices) > 0:
            self.D[disagree_indices, sender] += 1.0

        # For receiver
        self.N[voter_indices, receiver] += 1.0
        if len(disagree_indices) > 0:
            self.D[disagree_indices, receiver] += 1.0

    def compute_bias_scores(self) -> tuple[np.ndarray, np.ndarray]:
        """Compute bias_score_max and bias_n_flagged across companies for each validator.
        
        Formula:
          rate = D / max(N, 1)
          peer = max(median(rate over validators, per company), 0.01)
          where N >= 20 and rate > peer:
            d = clip(D, 1e-9, N)
            p = betainc(d, N - d + 1, peer)
            score = -log10(clip(p, 1e-50, 1))
          else:
            score = 0
          bias_score_max = max(score over companies)
          bias_n_flagged = count(score > 4.0)
        """
        n, c = self.N.shape
        cfg = self.config

        # 1. Compute validator disagreement rate per company
        denom = np.maximum(self.N, 1.0)
        raw_rates = self.D / denom
        # Only validators with N >= 20 qualify for non-zero rate in peer calculation
        qualified_for_rate = self.N >= cfg.min_company_votes
        rates_for_peer = np.where(qualified_for_rate, raw_rates, 0.0)

        # 2. Peer rate per company: median across all validators, floored at 0.01
        peer_medians = np.median(rates_for_peer, axis=0)  # shape (C,)
        peer_rates = np.maximum(peer_medians, cfg.peer_floor)  # shape (C,)

        # Broadcast peer_rates across validators: shape (N, C)
        peer_matrix = np.broadcast_to(peer_rates, (n, c))

        # 3. Identify (validator, company) pairs where N >= 20 and rate > peer
        eval_mask = qualified_for_rate & (raw_rates > peer_matrix)

        scores = np.zeros((n, c), dtype=np.float64)

        if np.any(eval_mask):
            N_sub = self.N[eval_mask]
            D_sub = self.D[eval_mask]
            peer_sub = peer_matrix[eval_mask]

            d_sub = np.clip(D_sub, cfg.d_clip_min, N_sub)
            a = d_sub
            b = N_sub - d_sub + 1.0

            # Exact upper tail of Binomial(N, peer): betainc(d, N - d + 1, peer)
            p_vals = betainc(a, b, peer_sub)
            p_vals_clipped = np.clip(p_vals, cfg.p_val_clip_min, cfg.p_val_clip_max)
            scores[eval_mask] = -np.log10(p_vals_clipped)

        bias_score_max = np.max(scores, axis=1)
        bias_n_flagged = np.sum(scores > cfg.bias_flag_threshold, axis=1).astype(np.int64)

        return bias_score_max, bias_n_flagged

    def close_window(self, window_idx: int) -> pd.DataFrame:
        """Compute the 9 factors for the closed window, apply carry-forward,
        decay N and D, and reset window buffers.
        """
        n = self.registry.n_validators
        cfg = self.config
        k = self.k_non_skipped

        # Factor 1: uptime = votes cast / K (0 if K == 0)
        uptime = self.votes_cast / float(k) if k > 0 else np.zeros(n, dtype=np.float64)

        # Factor 2 & 3: latency_rel_mean and latency_rel_p95
        lat_rel_mean = np.zeros(n, dtype=np.float64)
        lat_rel_p95 = np.zeros(n, dtype=np.float64)
        for i in range(n):
            lats = self.rel_latencies[i]
            if len(lats) > 0:
                arr = np.array(lats, dtype=np.float64)
                lat_rel_mean[i] = float(np.mean(arr))
                lat_rel_p95[i] = float(np.percentile(arr, 95))
            else:
                lat_rel_mean[i] = np.nan
                lat_rel_p95[i] = np.nan

        # Factor 4: approve_rate = approvals / votes_cast
        with np.errstate(divide="ignore", invalid="ignore"):
            approve_rate = np.where(self.votes_cast > 0, self.approvals / self.votes_cast, np.nan)

        # Factor 5: agree_accept = approvals_accepted / votes_cast_accepted
        with np.errstate(divide="ignore", invalid="ignore"):
            agree_accept = np.where(
                self.votes_cast_accepted > 0,
                self.approvals_accepted / self.votes_cast_accepted,
                np.nan,
            )

        # Factor 6: agree_reject = rejections_rejected / votes_cast_rejected
        with np.errstate(divide="ignore", invalid="ignore"):
            agree_reject = np.where(
                self.votes_cast_rejected > 0,
                self.rejections_rejected / self.votes_cast_rejected,
                np.nan,
            )

        # Factor 7: disagree_rate = disagreements / votes_cast
        with np.errstate(divide="ignore", invalid="ignore"):
            disagree_rate = np.where(
                self.votes_cast > 0,
                self.disagreements / self.votes_cast,
                np.nan,
            )

        # Factors 8 & 9: Bias scores
        bias_score_max, bias_n_flagged = self.compute_bias_scores()

        # Pack factors 2..7: shape (N, 6)
        factors_2_to_7 = np.column_stack([
            lat_rel_mean,
            lat_rel_p95,
            approve_rate,
            agree_accept,
            agree_reject,
            disagree_rate,
        ])

        # Carry-forward rules:
        # If validator cast < 20 votes in window, or a ratio has no denominator:
        # carry forward factors 2..7 from previous window (or median across validators on first window)
        need_carry_forward = self.votes_cast < cfg.min_votes_window

        if self.prev_factors_2_to_7 is not None:
            # Carry forward whole block if < 20 votes
            factors_2_to_7[need_carry_forward] = self.prev_factors_2_to_7[need_carry_forward]
            # Carry forward individual nan values if specific denominator was 0
            nan_mask = np.isnan(factors_2_to_7)
            factors_2_to_7[nan_mask] = self.prev_factors_2_to_7[nan_mask]
        else:
            # First window: fill missing / low-vote using median across validators with valid data
            for col_idx in range(6):
                col_vals = factors_2_to_7[:, col_idx]
                valid_mask = (~need_carry_forward) & (~np.isnan(col_vals))
                col_median = float(np.median(col_vals[valid_mask])) if np.any(valid_mask) else 1.0
                fill_mask = need_carry_forward | np.isnan(col_vals)
                factors_2_to_7[fill_mask, col_idx] = col_median

        # Any remaining nan (e.g. edge cases) filled with neutral defaults
        nan_remaining = np.isnan(factors_2_to_7)
        if np.any(nan_remaining):
            neutral_defaults = np.array([1.0, 1.0, 0.5, 0.5, 0.5, 0.05])
            factors_2_to_7[nan_remaining] = np.broadcast_to(neutral_defaults, factors_2_to_7.shape)[nan_remaining]

        # Save for next window
        self.prev_factors_2_to_7 = factors_2_to_7.copy()

        # Assemble final DataFrame in strict 9-factor order
        df = pd.DataFrame({
            "window": window_idx,
            "validator_id": self.registry.validator_id,
            "uptime": uptime,
            "latency_rel_mean": factors_2_to_7[:, 0],
            "latency_rel_p95": factors_2_to_7[:, 1],
            "approve_rate": factors_2_to_7[:, 2],
            "agree_accept": factors_2_to_7[:, 3],
            "agree_reject": factors_2_to_7[:, 4],
            "disagree_rate": factors_2_to_7[:, 5],
            "bias_score_max": bias_score_max,
            "bias_n_flagged": bias_n_flagged,
        })

        # Apply decay to cumulative company counters: N and D multiplied by 0.9
        self.N *= cfg.company_decay
        self.D *= cfg.company_decay

        # Reset window counters
        self.k_non_skipped = 0
        self.votes_cast.fill(0)
        self.approvals.fill(0)
        self.votes_cast_accepted.fill(0)
        self.approvals_accepted.fill(0)
        self.votes_cast_rejected.fill(0)
        self.rejections_rejected.fill(0)
        self.disagreements.fill(0)
        self.rel_latencies = [[] for _ in range(n)]

        return df
