"""Slot-adapted environmental processes and latency calculation for TrustChain V2.

Adapts round-based Markov availability, regional outages, bad days, and network
congestion deliberately to slot time (1 slot ~ 96 external requests at 8 req/s)
while preserving exact stationary distributions and latency_noise_sigma = 0.20.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import numpy as np

from trustchain.config import V2Config
from trustchain.validators.registry import ValidatorWorldRegistry


@dataclass(frozen=True)
class SlotProcessState:
    online: np.ndarray          # shape (N,), bool: chain_online & region_ok & active
    bad_day: np.ndarray         # shape (N,), bool
    congestion_mult: float      # float >= 1.0
    active: np.ndarray          # shape (N,), bool: current_window >= join_window
    chain_online: np.ndarray    # shape (N,), bool
    region_outage: np.ndarray   # shape (n_regions,), bool


class WorldProcessesV2:
    """Slot-based environmental processes with isolated child RNG streams."""

    def __init__(
        self,
        registry: ValidatorWorldRegistry,
        config: Optional[V2Config] = None,
        seed: Optional[int] = None,
        enable_outages: bool = True,
        enable_bad_days: bool = True,
        enable_congestion: bool = True,
    ):
        self.registry = registry
        self.config = config or registry.config
        master_seed = seed if seed is not None else self.config.seed

        seed_seq = np.random.SeedSequence(master_seed)
        s_avail, s_outage, s_badday, s_cong = seed_seq.spawn(4)
        self.rng_avail = np.random.default_rng(s_avail)
        self.rng_outage = np.random.default_rng(s_outage)
        self.rng_badday = np.random.default_rng(s_badday)
        self.rng_congestion = np.random.default_rng(s_cong)

        self.enable_outages = enable_outages
        self.enable_bad_days = enable_bad_days
        self.enable_congestion = enable_congestion

        n = registry.n_validators
        self.chain_online = self.rng_avail.random(n) < self.registry.base_availability
        self.outage_remaining = np.zeros(self.config.n_regions, dtype=np.int64)
        self.bad_day_remaining = np.zeros(n, dtype=np.int64)
        self.congestion_remaining = 0
        self.current_congestion_mult = 1.0
        self.first_slot = True

        # Exact k-step Markov transition probabilities for k = txs_per_slot_equiv:
        # Preserves stationary distribution pi_on = recover / (down + recover).
        k = max(1, int(self.config.txs_per_slot_equiv))
        d = self.registry.down_prob
        r = self.registry.recover_prob
        denom = d + r
        with np.errstate(divide="ignore", invalid="ignore"):
            pi_on = np.where(denom > 0.0, r / denom, self.registry.base_availability)
        eig = 1.0 - denom
        one_minus_eig_k = 1.0 - np.power(eig, k)
        self._slot_down_prob = np.clip((1.0 - pi_on) * one_minus_eig_k, 0.0, 1.0)
        self._slot_recover_prob = np.clip(pi_on * one_minus_eig_k, 0.0, 1.0)

        # Event onset probabilities scaled from per-tx to per-slot: 1 - (1 - p)^k
        self._p_outage_slot = 1.0 - (1.0 - self.config.p_regional_outage_per_tx) ** k
        self._p_bad_day_slot = 1.0 - (1.0 - self.config.p_bad_day_per_tx) ** k
        self._p_congestion_slot = 1.0 - (1.0 - self.config.p_congestion_per_tx) ** k

        self._outage_slots_min = max(1, round(self.config.outage_len_min_tx / k))
        self._outage_slots_max = max(self._outage_slots_min, round(self.config.outage_len_max_tx / k))
        self._bad_day_slots_min = max(1, round(self.config.bad_day_len_min_tx / k))
        self._bad_day_slots_max = max(self._bad_day_slots_min, round(self.config.bad_day_len_max_tx / k))
        self._cong_slots_min = max(1, round(self.config.congestion_len_min_tx / k))
        self._cong_slots_max = max(self._cong_slots_min, round(self.config.congestion_len_max_tx / k))

    def step_slot(self, completed_observation_window: int) -> SlotProcessState:
        """Advance environmental processes by one 12 s slot."""
        n = self.registry.n_validators

        if self.first_slot:
            self.first_slot = False
        else:
            u_avail = self.rng_avail.random(n)
            trans_p = np.where(self.chain_online, self._slot_down_prob, self._slot_recover_prob)
            self.chain_online = self.chain_online ^ (u_avail < trans_p)

        # Regional outages
        for r in range(self.config.n_regions):
            if self.outage_remaining[r] == 0 and self.rng_outage.random() < self._p_outage_slot:
                dur = int(self.rng_outage.integers(self._outage_slots_min, self._outage_slots_max + 1))
                if self.enable_outages:
                    self.outage_remaining[r] = dur
        region_in_outage = self.outage_remaining > 0
        region_ok = ~region_in_outage[self.registry.region]

        # Validator bad days
        u_bd = self.rng_badday.random(n)
        start_bd = (self.bad_day_remaining == 0) & (u_bd < self._p_bad_day_slot)
        if np.any(start_bd):
            durs = self.rng_badday.integers(self._bad_day_slots_min, self._bad_day_slots_max + 1, size=n)
            if self.enable_bad_days:
                self.bad_day_remaining = np.where(start_bd, durs, self.bad_day_remaining)
        is_bad_day = self.bad_day_remaining > 0

        # Network congestion
        if self.congestion_remaining == 0:
            self.current_congestion_mult = 1.0
            if self.rng_congestion.random() < self._p_congestion_slot:
                c_dur = int(self.rng_congestion.integers(self._cong_slots_min, self._cong_slots_max + 1))
                c_mult = float(
                    self.rng_congestion.uniform(self.config.congestion_mult_min, self.config.congestion_mult_max)
                )
                if self.enable_congestion:
                    self.congestion_remaining = c_dur
                    self.current_congestion_mult = c_mult
        congestion_mult = self.current_congestion_mult

        # Exogenous join schedule (based on shared observation window milestone, not chain policy)
        is_active = completed_observation_window >= self.registry.join_window
        online = self.chain_online & region_ok & is_active

        state = SlotProcessState(
            online=online.copy(),
            bad_day=is_bad_day.copy(),
            congestion_mult=congestion_mult,
            active=is_active.copy(),
            chain_online=self.chain_online.copy(),
            region_outage=region_in_outage.copy(),
        )

        # Tick down after capturing state
        self.outage_remaining = np.maximum(0, self.outage_remaining - 1)
        self.bad_day_remaining = np.maximum(0, self.bad_day_remaining - 1)
        self.congestion_remaining = max(0, self.congestion_remaining - 1)
        if self.congestion_remaining == 0:
            self.current_congestion_mult = 1.0

        return state


def compute_slot_latencies(
    registry: ValidatorWorldRegistry,
    block_weights: np.ndarray,
    congestion_mult: float,
    bad_day: np.ndarray,
    rng: np.random.Generator,
    broadcast_offset_ms: float = 0.0,
    config: Optional[V2Config] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """Compute per-validator block arrival time and vote-bundle reply time.

    Preserves latency_noise_sigma = 0.20 (since base_latency_ms already includes
    the validator-level ~0.25 spread). Each validator sends ONE vote bundle after
    checking all transactions in the block.

    Returns:
        network_arrival_ms: shape (N,), slot-relative block arrival time
        bundle_reply_ms: shape (N,), slot-relative vote-bundle arrival time
    """
    cfg = config or registry.config
    n = registry.n_validators

    bad_day_mult = np.where(bad_day, cfg.bad_day_latency_mult, 1.0)
    net_noise = rng.lognormal(mean=0.0, sigma=cfg.latency_noise_sigma, size=n)
    network_delay_ms = registry.base_latency_ms * congestion_mult * net_noise * bad_day_mult
    network_arrival_ms = broadcast_offset_ms + network_delay_ms

    if len(block_weights) == 0:
        return network_arrival_ms, network_arrival_ms.copy()

    heaviness = np.clip(block_weights.astype(np.float64) / cfg.heaviness_ref, cfg.heaviness_min, cfg.heaviness_max)
    total_check_units = float(np.sum(heaviness))
    check_noise = rng.lognormal(mean=0.0, sigma=cfg.latency_noise_sigma, size=n)
    check_time_ms = cfg.check_time_per_tx_ms * total_check_units * registry.latency_multiplier * bad_day_mult * check_noise
    bundle_reply_ms = network_arrival_ms + check_time_ms
    return network_arrival_ms, bundle_reply_ms
