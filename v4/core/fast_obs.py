"""Numba-accelerated exact-parity observation update for high-throughput batch runs."""
from __future__ import annotations

import numba as nb
import numpy as np


@nb.njit(cache=True, parallel=True, fastmath=False)
def _observe_kernel(
    sender: int,
    receiver: int,
    yes: np.ndarray,
    no: np.ndarray,
    responded: np.ndarray,
    latency: np.ndarray,
    accepted: bool,
    overdraft: bool,
    threshold: float,
    counts: np.ndarray,
    party_yes: np.ndarray,
    party_decided: np.ndarray,
    overdraft_yes: np.ndarray,
    disputed_totals: np.ndarray,
    disputed_yes: np.ndarray,
    disputed_decided: np.ndarray,
    disputed_scores: np.ndarray,
    delay_samples: np.ndarray,
    recent: np.ndarray,
    sums: np.ndarray,
    rounds: np.ndarray,
    row_max: np.ndarray,
    row_flag: np.ndarray,
) -> None:
    n_val = yes.shape[0]
    n_acc = party_yes.shape[0]
    acc_flag = 1 if accepted else 0
    not_acc_flag = 0 if accepted else 1

    yes_sum = 0
    no_sum = 0
    for v in range(n_val):
        yv = 1 if yes[v] else 0
        nv = 1 if no[v] else 0
        rv = 1 if responded[v] else 0
        yes_sum += yv
        no_sum += nv
        counts[0, v] += yv
        counts[1, v] += nv
        counts[2, v] += rv
        counts[3, v] += yv & acc_flag
        counts[4, v] += nv & not_acc_flag
        counts[5, v] += (yv & not_acc_flag) | (nv & acc_flag)
        counts[6, v] += 1
        counts[7, v] += 1 - rv
        dec = yv | nv
        party_yes[sender, v] += yv
        party_yes[receiver, v] += yv
        party_decided[sender, v] += dec
        party_decided[receiver, v] += dec
        if overdraft:
            overdraft_yes[sender, v] += yv

    disputed = no_sum > yes_sum
    if disputed:
        for v in range(n_val):
            yv = 1 if yes[v] else 0
            nv = 1 if no[v] else 0
            dec = yv | nv
            disputed_totals[0, v] += yv
            disputed_totals[1, v] += dec
            disputed_yes[sender, v] += yv
            disputed_yes[receiver, v] += yv
            disputed_decided[sender, v] += dec
            disputed_decided[receiver, v] += dec

    cy = np.empty(n_val, dtype=np.float64)
    ctot = np.empty(n_val, dtype=np.float64)
    p1p = np.empty(n_val, dtype=np.float64)
    dy_tot = np.empty(n_val, dtype=np.float64)
    dn_tot = np.empty(n_val, dtype=np.float64)
    dp1p = np.empty(n_val, dtype=np.float64)
    for v in range(n_val):
        y0 = float(counts[0, v])
        n0 = float(counts[1, v])
        t0 = y0 + n0
        cy[v] = y0
        ctot[v] = t0
        pooled = (y0 + 0.5) / (t0 + 1.0)
        p1p[v] = pooled * (1.0 - pooled)
        if disputed:
            dy0 = float(disputed_totals[0, v])
            dn0 = float(disputed_totals[1, v])
            dy_tot[v] = dy0
            dn_tot[v] = dn0
            dp = (dy0 + 0.5) / (dn0 + 1.0)
            dp1p[v] = dp * (1.0 - dp)

    for a in nb.prange(n_acc):
        for v in range(n_val):
            if disputed:
                din = float(disputed_decided[a, v])
                dout = dn_tot[v] - din
                if din >= 3.0 and dout >= 3.0:
                    d_diff = float(disputed_yes[a, v]) / din - (dy_tot[v] - float(disputed_yes[a, v])) / dout
                    d_err = np.sqrt(dp1p[v] * (1.0 / din + 1.0 / dout))
                    ds = d_diff / d_err
                    disputed_scores[a, v] = np.float32(ds if ds > 0.0 else 0.0)
                else:
                    disputed_scores[a, v] = np.float32(0.0)

            in_n = float(party_decided[a, v])
            out_n = ctot[v] - in_n
            if in_n > 0.0 and out_n > 0.0:
                diff = float(party_yes[a, v]) / in_n - (cy[v] - float(party_yes[a, v])) / out_n
                err = np.sqrt(p1p[v] * (1.0 / in_n + 1.0 / out_n))
                ord_s = diff / err
                if ord_s < 0.0:
                    ord_s = 0.0
            else:
                ord_s = 0.0

            dscore = float(disputed_scores[a, v])
            sc = ord_s if ord_s >= dscore else dscore
            row_max[a, v] = sc
            row_flag[a, v] = 1 if sc > threshold else 0

    bias_max = np.empty(n_val, dtype=np.float64)
    bias_flagged = np.empty(n_val, dtype=np.float64)
    for v in range(n_val):
        mx = 0.0
        fl = 0
        for a in range(n_acc):
            sc = row_max[a, v]
            if sc > mx:
                mx = sc
            fl += row_flag[a, v]
        bias_max[v] = 50.0 if mx > 50.0 else mx
        bias_flagged[v] = float(fl)

    resp_vals = np.empty(n_val, dtype=np.float64)
    n_resp = 0
    for v in range(n_val):
        if responded[v]:
            resp_vals[n_resp] = latency[v]
            n_resp += 1
    if n_resp > 0:
        med = float(np.median(resp_vals[:n_resp]))
        ref = med if med > 1.0 else 1.0
    else:
        ref = 1.0

    idx = int(rounds[0])
    d_len = delay_samples.shape[0]
    slot = idx % d_len
    r_slot = idx % 3
    for v in range(n_val):
        delay_samples[slot, v] = latency[v] / ref

    buf = np.empty(d_len, dtype=np.float64)
    prior = 25.0
    for v in range(n_val):
        c = 0
        s_lat = 0.0
        for d in range(d_len):
            val = delay_samples[d, v]
            if np.isfinite(val):
                buf[c] = val
                s_lat += val
                c += 1
        if c > 0:
            mean_lat = s_lat / c
            arr = np.sort(buf[:c])
            p_idx = int(np.ceil(0.95 * c)) - 1
            p95_lat = arr[p_idx]
        else:
            mean_lat = 1.0
            p95_lat = 1.0

        y = float(counts[0, v])
        n = float(counts[1, v])
        online = float(counts[2, v])
        agree_y = float(counts[3, v])
        agree_n = float(counts[4, v])
        disagree = float(counts[5, v])
        total = float(counts[6, v])

        f0 = online / total
        f1 = mean_lat
        f2 = p95_lat
        f3 = (y + 0.938 * prior) / (y + n + prior)
        f4 = (agree_y + 0.995 * prior) / (y + prior)
        f5 = (agree_n + 0.996 * prior) / (n + prior)
        f6 = (disagree + 0.005 * prior) / (y + n + prior)
        f7 = bias_max[v]
        f8 = bias_flagged[v]

        recent[r_slot, v, 0] = f0
        recent[r_slot, v, 1] = f1
        recent[r_slot, v, 2] = f2
        recent[r_slot, v, 3] = f3
        recent[r_slot, v, 4] = f4
        recent[r_slot, v, 5] = f5
        recent[r_slot, v, 6] = f6
        recent[r_slot, v, 7] = f7
        recent[r_slot, v, 8] = f8

        sums[v, 0] += f0
        sums[v, 1] += f1
        sums[v, 2] += f2
        sums[v, 3] += f3
        sums[v, 4] += f4
        sums[v, 5] += f5
        sums[v, 6] += f6
        sums[v, 7] += f7
        sums[v, 8] += f8

    rounds[0] += 1


class FastObservationRunner:
    """Reusable scratch-buffer wrapper matching Observations.observe() bit-for-bit."""

    def __init__(self, obs) -> None:
        self.obs = obs
        n_acc, n_val = obs.party_yes.shape
        self._row_max = np.empty((n_acc, n_val), dtype=np.float64)
        self._row_flag = np.empty((n_acc, n_val), dtype=np.int32)

    def observe(
        self,
        sender: int,
        receiver: int,
        votes: np.ndarray,
        latency: np.ndarray,
        accepted: bool,
        overdraft: bool,
        threshold: float,
    ) -> None:
        obs = self.obs
        if not hasattr(obs, "delay_samples"):
            obs.delay_samples = np.full((32, obs.counts.shape[1]), np.nan)
        _observe_kernel(
            int(sender),
            int(receiver),
            votes == 1,
            votes == -1,
            np.isfinite(latency),
            latency,
            bool(accepted),
            bool(overdraft),
            float(threshold),
            obs.counts,
            obs.party_yes,
            obs.party_decided,
            obs.overdraft_yes,
            obs.disputed_totals,
            obs.disputed_yes,
            obs.disputed_decided,
            obs.disputed_scores,
            obs.delay_samples,
            obs.recent,
            obs.sums,
            obs.rounds,
            self._row_max,
            self._row_flag,
        )
