"""Shared exogenous Poisson transaction demand generator for fair paired runs."""

from __future__ import annotations

from typing import List, Optional
import numpy as np

from trustchain.config import BankConfig, V2Config
from trustchain.bank.models import CheckFailureReason, ExogenousRequest

FAULT_CHOICES = (
    CheckFailureReason.INVALID_SIGNATURE,
    CheckFailureReason.SENDER_INACTIVE,
    CheckFailureReason.NONCE_MISMATCH,
    CheckFailureReason.INSUFFICIENT_BALANCE,
    CheckFailureReason.RECEIVER_INACTIVE,
    CheckFailureReason.DAILY_LIMIT_EXCEEDED,
)


class ExogenousDemandGenerator:
    """Generates a deterministic, policy-independent request stream for paired chains."""

    def __init__(
        self,
        seed: int = 42,
        bank_config: Optional[BankConfig] = None,
        sim_config: Optional[V2Config] = None,
    ):
        self.seed = int(seed)
        self.bank_cfg = bank_config or BankConfig()
        self.sim_cfg = sim_config or V2Config()

        # Isolated child streams so one aspect cannot perturb another
        ss = np.random.SeedSequence(self.seed)
        s_time, s_party, s_amt, s_wt, s_fault = ss.spawn(5)
        self.rng_time = np.random.default_rng(s_time)
        self.rng_party = np.random.default_rng(s_party)
        self.rng_amt = np.random.default_rng(s_amt)
        self.rng_wt = np.random.default_rng(s_wt)
        self.rng_fault = np.random.default_rng(s_fault)

        companies = np.arange(self.bank_cfg.n_companies, dtype=np.float64)
        zipf = 1.0 / (companies + 1.0)
        self.company_probs = zipf / zipf.sum()

        self.req_counter = 0
        self.current_time_ms = 0.0
        self._mean_interarrival_ms = 1000.0 / float(self.sim_cfg.arrival_rate_per_sec)

    def next_request(self) -> ExogenousRequest:
        """Generate the next exogenous external transaction request."""
        req_id = self.req_counter
        self.req_counter += 1

        inter_ms = float(self.rng_time.exponential(self._mean_interarrival_ms))
        self.current_time_ms += inter_ms
        request_day = req_id // self.bank_cfg.txs_per_day

        sender = int(self.rng_party.choice(self.bank_cfg.n_companies, p=self.company_probs))
        recv_probs = self.company_probs.copy()
        recv_probs[sender] = 0.0
        recv_probs /= recv_probs.sum()
        receiver = int(self.rng_party.choice(self.bank_cfg.n_companies, p=recv_probs))

        amt_minor = int(
            self.rng_amt.integers(
                self.bank_cfg.min_amount_minor,
                self.bank_cfg.max_amount_minor + 1,
            )
        )

        weight = self.bank_cfg.base_weight
        if self.rng_wt.random() < self.bank_cfg.p_batch:
            weight += self.bank_cfg.batch_extra_weight
        if self.rng_wt.random() < self.bank_cfg.p_large:
            weight += self.bank_cfg.large_extra_weight

        is_target = (
            sender == self.bank_cfg.target_company_id
            or receiver == self.bank_cfg.target_company_id
        )
        p_invalid = (
            self.bank_cfg.p_invalid_company7
            if is_target
            else self.bank_cfg.p_invalid_general
        )
        if self.rng_fault.random() < p_invalid:
            fault_idx = int(self.rng_fault.integers(0, len(FAULT_CHOICES)))
            fault_kind = FAULT_CHOICES[fault_idx]
        else:
            fault_kind = CheckFailureReason.NONE

        return ExogenousRequest(
            req_id=req_id,
            arrival_ms=self.current_time_ms,
            request_day=request_day,
            sender=sender,
            receiver=receiver,
            intended_amount_minor=amt_minor,
            fee_minor=self.bank_cfg.transfer_fee_minor,
            weight=weight,
            fault_kind=fault_kind,
        )

    def generate_requests(self, count: int) -> List[ExogenousRequest]:
        """Generate a fixed sequence of external requests via fast vectorized sampling."""
        if count <= 0:
            return []

        inter_arr = self.rng_time.exponential(self._mean_interarrival_ms, size=count)
        arrivals = self.current_time_ms + np.cumsum(inter_arr)
        self.current_time_ms = float(arrivals[-1])

        senders = self.rng_party.choice(self.bank_cfg.n_companies, size=count, p=self.company_probs)
        # Draw receivers via rejection-free inverse-CDF conditional on sender != receiver
        u_recv = self.rng_party.random(count)
        cdf = np.cumsum(self.company_probs)
        cdf[-1] = 1.0

        amts = self.rng_amt.integers(
            self.bank_cfg.min_amount_minor,
            self.bank_cfg.max_amount_minor + 1,
            size=count,
        )
        u_batch = self.rng_wt.random(count)
        u_large = self.rng_wt.random(count)
        u_fault = self.rng_fault.random(count)
        fault_picks = self.rng_fault.integers(0, len(FAULT_CHOICES), size=count)

        out: List[ExogenousRequest] = []
        base_id = self.req_counter
        self.req_counter += count
        fee = self.bank_cfg.transfer_fee_minor
        base_w = self.bank_cfg.base_weight
        bw_extra = self.bank_cfg.batch_extra_weight
        lw_extra = self.bank_cfg.large_extra_weight
        p_b = self.bank_cfg.p_batch
        p_l = self.bank_cfg.p_large
        target = self.bank_cfg.target_company_id
        p_inv_gen = self.bank_cfg.p_invalid_general
        p_inv_t = self.bank_cfg.p_invalid_company7
        txs_per_day = self.bank_cfg.txs_per_day

        # Precompute sender-excluded CDF matrix for O(1) vectorized receiver draw
        probs = self.company_probs
        n_c = self.bank_cfg.n_companies
        receivers = np.empty(count, dtype=np.int64)
        for s_val in np.unique(senders):
            mask = senders == s_val
            p_r = probs.copy()
            p_r[s_val] = 0.0
            p_r /= p_r.sum()
            c_r = np.cumsum(p_r)
            c_r[-1] = 1.0
            receivers[mask] = np.searchsorted(c_r, u_recv[mask], side="right").clip(0, n_c - 1)

        for i in range(count):
            req_id = base_id + i
            s_i = int(senders[i])
            r_i = int(receivers[i])
            w_i = base_w + (bw_extra if u_batch[i] < p_b else 0) + (lw_extra if u_large[i] < p_l else 0)
            p_inv = p_inv_t if (s_i == target or r_i == target) else p_inv_gen
            fk = FAULT_CHOICES[int(fault_picks[i])] if u_fault[i] < p_inv else CheckFailureReason.NONE
            out.append(
                ExogenousRequest(
                    req_id=req_id,
                    arrival_ms=float(arrivals[i]),
                    request_day=req_id // txs_per_day,
                    sender=s_i,
                    receiver=r_i,
                    intended_amount_minor=int(amts[i]),
                    fee_minor=fee,
                    weight=w_i,
                    fault_kind=fk,
                )
            )
        return out
