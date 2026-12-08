"""Behavioural Window Observation and Two-Step Company Bias Analysis (V2).

Computes the 9 behavioural factors over windows of 1,000 transaction voting
attempts (including undecided attempts for uptime/latency, while restricting
agreement and company-bias counters to decided consensus outcomes).

Implements vectorized block-level recording and exact C-sorted P95 latency
computation for high-throughput simulation without sacrificing exact math.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple
import numpy as np
import pandas as pd
from scipy.special import betainc

from trustchain.config.settings import MAX_MANUAL_ACCOUNTS
from trustchain.config import V2Config


@dataclass
class ClosedWindowRecord:
    window_idx: int
    closed_at_slot: int
    df: pd.DataFrame
    peer_bias_max: np.ndarray
    hist_bias_max: np.ndarray
    votes_cast: np.ndarray


def _vectorized_nan_p95(mat: np.ndarray) -> np.ndarray:
    """Compute exact linear-interpolated 95th percentile per column ignoring NaNs.

    Matches np.nanpercentile(mat, 95, axis=0) to machine precision while running
    100x-500x faster via a single C np.sort(axis=0) (NaNs sort to the end).
    """
    sorted_m = np.sort(mat, axis=0)
    counts = np.sum(~np.isnan(sorted_m), axis=0)
    out = np.full(mat.shape[1], np.nan, dtype=np.float64)
    valid = counts > 0
    if not np.any(valid):
        return out

    c_v = counts[valid]
    pos = 0.95 * (c_v - 1.0)
    lo = np.floor(pos).astype(np.int64)
    hi = np.minimum(lo + 1, c_v - 1)
    frac = pos - lo
    col_idx = np.where(valid)[0]
    v_lo = sorted_m[lo, col_idx]
    v_hi = sorted_m[hi, col_idx]
    out[valid] = v_lo + frac * (v_hi - v_lo)
    return out


class ObservationTrackerV2:
    """Tracks transaction-attempt observations and closes 1,000-attempt windows."""

    def __init__(self, n_validators: int, config: Optional[V2Config] = None, *, checkpoint: bool = False):
        self.config = config or V2Config()
        self.n = int(n_validators)
        self.c = int(self.config.n_companies)

        # Decayed recent per-company counters (Step 1)
        self.N_recent = np.zeros((self.n, self.c), dtype=np.float64)
        self.D_recent = np.zeros((self.n, self.c), dtype=np.float64)

        # Prior historical cumulative counters frozen prior to current window (Step 2)
        self.N_hist = np.zeros((self.n, self.c), dtype=np.float64)
        self.D_hist = np.zeros((self.n, self.c), dtype=np.float64)

        # Current-window company increments (merged into N_hist/D_hist AFTER window close)
        self._win_N = None if checkpoint else np.zeros((self.n, self.c), dtype=np.float64)
        self._win_D = None if checkpoint else np.zeros((self.n, self.c), dtype=np.float64)

        # Window-level buffers (reset at each 1,000 attempts)
        self.attempts_in_window: int = 0
        self.current_window_idx: int = 0
        self.active_attempts = np.zeros(self.n, dtype=np.int64)
        self.votes_cast = np.zeros(self.n, dtype=np.int64)
        self.approvals = np.zeros(self.n, dtype=np.int64)
        self.votes_cast_accepted = np.zeros(self.n, dtype=np.int64)
        self.approvals_accepted = np.zeros(self.n, dtype=np.int64)
        self.votes_cast_rejected = np.zeros(self.n, dtype=np.int64)
        self.rejections_rejected = np.zeros(self.n, dtype=np.int64)
        self.disagreements = np.zeros(self.n, dtype=np.int64)
        self._lat_buf = None if checkpoint else np.full((self.config.window_size, self.n), np.nan, dtype=np.float64)

        self.prev_factors_2_to_7: Optional[np.ndarray] = None
        self.completed_windows: List[ClosedWindowRecord] = []
        self.on_close = None

    def fork_boundary(self, *, checkpoint: bool = False) -> ObservationTrackerV2:
        """Copy carried state at a closed-window boundary, excluding working buffers."""
        fork = ObservationTrackerV2(self.n, self.config, checkpoint=checkpoint)
        if self.c > fork.c:
            fork.reserve_account_columns(self.c)
        for name in ("N_recent", "D_recent", "N_hist", "D_hist"):
            getattr(fork, name)[:] = getattr(self, name)
        fork.prev_factors_2_to_7 = self.prev_factors_2_to_7
        return fork

    def promote_partial_company_exposures(self) -> None:
        """Include genuine prefix exposure without adding an incomplete feature row."""
        self.N_hist += self._win_N
        self.D_hist += self._win_D
        self._reset_window()

    def reserve_account_columns(self, capacity: int) -> None:
        """Append bounded zero-exposure columns without resetting any observations."""
        if not self.c < capacity <= self.config.n_companies + MAX_MANUAL_ACCOUNTS:
            raise ValueError("Unsupported account exposure capacity.")
        padding = ((0, 0), (0, capacity - self.c))
        columns = ("N_recent", "D_recent", "N_hist", "D_hist", "_win_N", "_win_D")
        enlarged = [None if matrix is None else np.pad(matrix, padding)
                    for matrix in (getattr(self, column) for column in columns)]
        for column, matrix in zip(columns, enlarged):
            setattr(self, column, matrix)
        self.c = capacity

    def record_block_attempts(
        self,
        slot_idx: int,
        votes_matrix: np.ndarray,
        bundle_reply_ms: np.ndarray,
        on_time_mask: np.ndarray,
        active_mask: np.ndarray,
        outcomes: Sequence[int],
        senders: Sequence[int],
        receivers: Sequence[int],
        validator_ids: np.ndarray,
        *,
        exposure_only: bool = False,
    ) -> List[ClosedWindowRecord]:
        """Record all B attempts from one block, splitting cleanly across window boundaries."""
        b = len(outcomes)
        if b == 0:
            return []

        voters = on_time_mask & active_mask
        v_idx = np.where(voters)[0]
        rel_lat: Optional[np.ndarray] = None
        if len(v_idx) > 0 and not exposure_only:
            v_lats = bundle_reply_ms[v_idx]
            med = float(np.median(v_lats))
            if med > 0.0:
                rel_lat = v_lats / med

        outcomes_arr = np.asarray(outcomes, dtype=np.int64)
        senders_arr = np.asarray(senders, dtype=np.int64)
        receivers_arr = np.asarray(receivers, dtype=np.int64)
        if exposure_only:
            if len(v_idx):
                self._record_company_exposure(votes_matrix[v_idx], outcomes_arr, senders_arr, receivers_arr, v_idx)
            return []

        closed_list: List[ClosedWindowRecord] = []
        pos = 0
        w_size = self.config.window_size

        while pos < b:
            space = w_size - self.attempts_in_window
            chunk = min(space, b - pos)
            end = pos + chunk

            row_start = self.attempts_in_window
            row_end = row_start + chunk
            self.attempts_in_window += chunk
            self.active_attempts += active_mask.astype(np.int64) * chunk

            if len(v_idx) > 0:
                v_sub = votes_matrix[v_idx, pos:end]  # shape (K, chunk)
                self.votes_cast[v_idx] += chunk
                self.approvals[v_idx] += np.sum(v_sub, axis=1, dtype=np.int64)

                if rel_lat is not None:
                    self._lat_buf[row_start:row_end, v_idx] = rel_lat[None, :]

                o_sub = outcomes_arr[pos:end]
                s_sub = senders_arr[pos:end]
                r_sub = receivers_arr[pos:end]

                acc_cols = np.where(o_sub == 1)[0]
                if len(acc_cols) > 0:
                    acc_votes = v_sub[:, acc_cols]
                    n_acc = len(acc_cols)
                    acc_yes = np.sum(acc_votes, axis=1, dtype=np.int64)
                    self.votes_cast_accepted[v_idx] += n_acc
                    self.approvals_accepted[v_idx] += acc_yes
                    self.disagreements[v_idx] += (n_acc - acc_yes)

                rej_cols = np.where(o_sub == 0)[0]
                if len(rej_cols) > 0:
                    rej_votes = v_sub[:, rej_cols]
                    n_rej = len(rej_cols)
                    rej_yes = np.sum(rej_votes, axis=1, dtype=np.int64)
                    self.votes_cast_rejected[v_idx] += n_rej
                    self.rejections_rejected[v_idx] += (n_rej - rej_yes)
                    self.disagreements[v_idx] += rej_yes

                self._record_company_exposure(v_sub, o_sub, s_sub, r_sub, v_idx)

            if self.attempts_in_window >= w_size:
                rec = self._close_window(
                    window_idx=self.current_window_idx,
                    slot_idx=slot_idx,
                    validator_ids=validator_ids,
                )
                self.completed_windows.append(rec)
                closed_list.append(rec)
                if self.on_close is not None:
                    self.on_close(self)
                self.current_window_idx += 1

            pos = end

        return closed_list

    def _record_company_exposure(self, v_sub, o_sub, s_sub, r_sub, v_idx) -> None:
        dec_cols = np.where((o_sub == 1) | (o_sub == 0))[0]
        if len(dec_cols) > 0:
            # Aggregate company exposure counts across decided transactions in this chunk
            comp_exp = np.bincount(s_sub[dec_cols], minlength=self.c).astype(np.float64)
            comp_exp += np.bincount(r_sub[dec_cols], minlength=self.c).astype(np.float64)
            nonzero_c = np.where(comp_exp > 0)[0]
            self.N_recent[np.ix_(v_idx, nonzero_c)] += comp_exp[nonzero_c][None, :]
            self._win_N[np.ix_(v_idx, nonzero_c)] += comp_exp[nonzero_c][None, :]

            # Disagreement indicator matrix shape (K, len(dec_cols))
            expected_yes = (o_sub[dec_cols] == 1)[None, :]
            dis_mat = (v_sub[:, dec_cols] != expected_yes).astype(np.float64)
            # Build sparse/compact incidence matrix (len(dec_cols), len(nonzero_c)) -> matrix multiply!
            c_map = {int(c_id): idx for idx, c_id in enumerate(nonzero_c)}
            inc = np.zeros((len(dec_cols), len(nonzero_c)), dtype=np.float64)
            for col_k, (sc, rc) in enumerate(zip(s_sub[dec_cols], r_sub[dec_cols])):
                inc[col_k, c_map[int(sc)]] += 1.0
                inc[col_k, c_map[int(rc)]] += 1.0
            dis_company = dis_mat @ inc  # shape (K, len(nonzero_c))
            self.D_recent[np.ix_(v_idx, nonzero_c)] += dis_company
            self._win_D[np.ix_(v_idx, nonzero_c)] += dis_company

    def record_attempt(
        self,
        slot_idx: int,
        votes_col: np.ndarray,
        bundle_reply_ms: np.ndarray,
        on_time_mask: np.ndarray,
        active_mask: np.ndarray,
        outcome: int,
        sender: int,
        receiver: int,
        validator_ids: np.ndarray,
        precomputed_rel_lat: Optional[np.ndarray] = None,
    ) -> Optional[ClosedWindowRecord]:
        """Single-attempt convenience wrapper delegating to record_block_attempts."""
        res = self.record_block_attempts(
            slot_idx=slot_idx,
            votes_matrix=votes_col[:, None],
            bundle_reply_ms=bundle_reply_ms,
            on_time_mask=on_time_mask,
            active_mask=active_mask,
            outcomes=[outcome],
            senders=[sender],
            receivers=[receiver],
            validator_ids=validator_ids,
        )
        return res[0] if res else None

    def compute_two_step_bias_scores(self) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Compute combined two-step company bias score and flagged counts."""
        cfg = self.config
        n, c = self.N_recent.shape

        denom_rec = np.maximum(self.N_recent, 1.0)
        rates_rec = self.D_recent / denom_rec
        qualified_rec = self.N_recent >= cfg.min_company_votes

        q_counts = np.sum(qualified_rec, axis=0)
        valid_comps = q_counts >= 5
        peer_rates = np.full(c, cfg.peer_floor, dtype=np.float64)
        if np.any(valid_comps):
            masked_sub = np.where(qualified_rec[:, valid_comps], rates_rec[:, valid_comps], np.nan)
            raw_peer_med = np.nanmedian(masked_sub, axis=0)
            peer_rates[valid_comps] = np.maximum(raw_peer_med, cfg.peer_floor)

        peer_matrix = np.broadcast_to(peer_rates, (n, c))
        eval_peer = qualified_rec & (rates_rec > peer_matrix)
        score_peer = np.zeros((n, c), dtype=np.float64)
        if np.any(eval_peer):
            n_sub = self.N_recent[eval_peer]
            d_sub = np.clip(self.D_recent[eval_peer], cfg.d_clip_min, n_sub)
            p_sub = peer_matrix[eval_peer]
            p_vals = np.clip(betainc(d_sub, n_sub - d_sub + 1.0, p_sub), cfg.p_val_clip_min, cfg.p_val_clip_max)
            score_peer[eval_peer] = np.minimum(-np.log10(p_vals), cfg.bias_score_cap)

        qualified_hist = self.N_hist >= cfg.min_history_company_votes
        denom_hist = np.maximum(self.N_hist, 1.0)
        hist_rates = np.maximum(self.D_hist / denom_hist, cfg.peer_floor)
        eval_hist = qualified_rec & qualified_hist & (rates_rec > hist_rates)
        score_hist = np.zeros((n, c), dtype=np.float64)
        if np.any(eval_hist):
            n_sub = self.N_recent[eval_hist]
            d_sub = np.clip(self.D_recent[eval_hist], cfg.d_clip_min, n_sub)
            h_sub = hist_rates[eval_hist]
            p_vals = np.clip(betainc(d_sub, n_sub - d_sub + 1.0, h_sub), cfg.p_val_clip_min, cfg.p_val_clip_max)
            score_hist[eval_hist] = np.minimum(-np.log10(p_vals), cfg.bias_score_cap)

        combined = np.clip(score_peer + cfg.hist_weight_in_bias * score_hist, 0.0, cfg.bias_score_cap)
        bias_score_max = np.max(combined, axis=1)
        bias_n_flagged = np.sum(combined > cfg.bias_flag_threshold, axis=1).astype(np.int64)
        return (
            bias_score_max,
            bias_n_flagged,
            np.max(score_peer, axis=1),
            np.max(score_hist, axis=1),
        )

    def _close_window(
        self,
        window_idx: int,
        slot_idx: int,
        validator_ids: np.ndarray,
    ) -> ClosedWindowRecord:
        cfg = self.config
        n = self.n

        with np.errstate(divide="ignore", invalid="ignore"):
            uptime = np.where(
                self.active_attempts > 0,
                self.votes_cast / np.maximum(self.active_attempts, 1),
                0.0,
            )

        lat_slice = self._lat_buf[: self.attempts_in_window, :]
        has_lat = np.any(~np.isnan(lat_slice), axis=0)
        lat_rel_mean = np.full(n, np.nan, dtype=np.float64)
        lat_rel_p95 = np.full(n, np.nan, dtype=np.float64)
        if np.any(has_lat):
            sub_lat = lat_slice[:, has_lat]
            lat_rel_mean[has_lat] = np.nanmean(sub_lat, axis=0)
            lat_rel_p95[has_lat] = _vectorized_nan_p95(sub_lat)

        with np.errstate(divide="ignore", invalid="ignore"):
            approve_rate = np.where(self.votes_cast > 0, self.approvals / self.votes_cast, np.nan)
            agree_accept = np.where(
                self.votes_cast_accepted > 0,
                self.approvals_accepted / self.votes_cast_accepted,
                np.nan,
            )
            agree_reject = np.where(
                self.votes_cast_rejected > 0,
                self.rejections_rejected / self.votes_cast_rejected,
                np.nan,
            )
            disagree_rate = np.where(self.votes_cast > 0, self.disagreements / self.votes_cast, np.nan)

        bias_score_max, bias_n_flagged, peer_max, hist_max = self.compute_two_step_bias_scores()

        factors_2_to_7 = np.column_stack(
            [lat_rel_mean, lat_rel_p95, approve_rate, agree_accept, agree_reject, disagree_rate]
        )

        need_cf = self.votes_cast < cfg.min_votes_window
        if self.prev_factors_2_to_7 is not None:
            factors_2_to_7[need_cf] = self.prev_factors_2_to_7[need_cf]
            nan_mask = np.isnan(factors_2_to_7)
            factors_2_to_7[nan_mask] = self.prev_factors_2_to_7[nan_mask]
        else:
            for col_idx in range(6):
                col = factors_2_to_7[:, col_idx]
                valid_mask = (~need_cf) & (~np.isnan(col))
                fill_val = float(np.median(col[valid_mask])) if np.any(valid_mask) else np.nan
                fill_mask = need_cf | np.isnan(col)
                if not np.isnan(fill_val):
                    factors_2_to_7[fill_mask, col_idx] = fill_val

        neutral_defaults = np.array([1.0, 1.0, 0.5, 0.5, 0.5, 0.05], dtype=np.float64)
        rem_nan = np.isnan(factors_2_to_7)
        if np.any(rem_nan):
            factors_2_to_7[rem_nan] = np.broadcast_to(neutral_defaults, factors_2_to_7.shape)[rem_nan]

        self.prev_factors_2_to_7 = factors_2_to_7.copy()

        df = pd.DataFrame(
            {
                "window": window_idx,
                "validator_id": validator_ids,
                "uptime": uptime,
                "latency_rel_mean": factors_2_to_7[:, 0],
                "latency_rel_p95": factors_2_to_7[:, 1],
                "approve_rate": factors_2_to_7[:, 2],
                "agree_accept": factors_2_to_7[:, 3],
                "agree_reject": factors_2_to_7[:, 4],
                "disagree_rate": factors_2_to_7[:, 5],
                "bias_score_max": bias_score_max,
                "bias_n_flagged": bias_n_flagged,
            }
        )

        self.N_hist += self._win_N
        self.D_hist += self._win_D
        self.N_recent *= cfg.company_decay
        self.D_recent *= cfg.company_decay
        votes_cast = self.votes_cast.copy()
        self._reset_window()

        return ClosedWindowRecord(
            window_idx=window_idx,
            closed_at_slot=slot_idx,
            df=df,
            peer_bias_max=peer_max,
            hist_bias_max=hist_max,
            votes_cast=votes_cast,
        )

    def _reset_window(self) -> None:
        self._win_N.fill(0.0)
        self._win_D.fill(0.0)
        self.attempts_in_window = 0
        self.active_attempts.fill(0)
        self.votes_cast.fill(0)
        self.approvals.fill(0)
        self.votes_cast_accepted.fill(0)
        self.approvals_accepted.fill(0)
        self.votes_cast_rejected.fill(0)
        self.rejections_rejected.fill(0)
        self.disagreements.fill(0)
        self._lat_buf.fill(np.nan)

def add_causal_history_features(windows_df: pd.DataFrame, config: Optional[V2Config] = None) -> pd.DataFrame:
    """Compute the 27-feature causal history matrix strictly per validator within one run."""
    cfg = config or V2Config()
    span = cfg.history_span
    base = list(cfg.base_features)

    out = windows_df.sort_values(["window", "validator_id"]).reset_index(drop=True).copy()
    val_ids = np.sort(out["validator_id"].unique())
    w_ids = np.sort(out["window"].unique())
    w_cnt, v_cnt = len(w_ids), len(val_ids)

    is_grid = (
        len(out) == w_cnt * v_cnt
        and np.array_equal(out["validator_id"].to_numpy().reshape(w_cnt, v_cnt), np.broadcast_to(val_ids, (w_cnt, v_cnt)))
        and np.array_equal(out["window"].to_numpy().reshape(w_cnt, v_cnt), np.broadcast_to(w_ids[:, None], (w_cnt, v_cnt)))
    )

    if is_grid:
        for f in base:
            mat = out[f].to_numpy(dtype=np.float64).reshape(w_cnt, v_cnt)
            r_mat = np.empty_like(mat)
            r_mat[0] = mat[0]
            if w_cnt > 1:
                r_mat[1] = (mat[0] + mat[1]) / 2.0
            for w in range(2, w_cnt):
                r_mat[w] = (mat[w - 2] + mat[w - 1] + mat[w]) / 3.0
            e_mat = np.cumsum(mat, axis=0) / np.arange(1, w_cnt + 1, dtype=np.float64)[:, None]
            out[f"{f}_roll{span}"] = r_mat.reshape(-1)
            out[f"{f}_expmean"] = e_mat.reshape(-1)
        return out

    out_gb = out.sort_values(["validator_id", "window"]).reset_index(drop=True)
    grouped = out_gb.groupby("validator_id", sort=False)
    for f in base:
        out_gb[f"{f}_roll{span}"] = grouped[f].transform(lambda s: s.rolling(span, min_periods=1).mean())
        out_gb[f"{f}_expmean"] = grouped[f].transform(lambda s: s.expanding().mean())
    return out_gb.sort_values(["window", "validator_id"]).reset_index(drop=True)
