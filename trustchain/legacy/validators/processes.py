"""World Environment Processes for TrustChain.
Simulates availability Markov chains, regional outages, validator bad days,
and network congestion with reproducible independent random streams.
"""

from dataclasses import dataclass
from typing import Optional
import numpy as np

from .config import Config
from .registry import ValidatorRegistry


@dataclass
class ProcessState:
    online: np.ndarray             # shape (N,), bool: online & region_ok & active
    bad_day: np.ndarray            # shape (N,), bool: validator on bad day
    congestion_mult: float         # float: network congestion multiplier (1.0 or 1.5..3.0)
    active: np.ndarray             # shape (N,), bool: validator has joined
    chain_online: np.ndarray       # shape (N,), bool: state in Markov chain
    region_outage: np.ndarray      # shape (10,), bool: regions currently in outage


class WorldProcesses:
    """Manages environmental processes across simulation rounds."""

    def __init__(
        self,
        registry: ValidatorRegistry,
        config: Optional[Config] = None,
        seed: Optional[int] = None,
        enable_outages: bool = True,
        enable_bad_days: bool = True,
        enable_congestion: bool = True,
    ):
        self.registry = registry
        self.config = config or registry.config
        master_seed = seed if seed is not None else self.config.seed

        # Spawn 4 dedicated child RNG streams for zero-cross-talk isolation
        seed_seq = np.random.SeedSequence(master_seed)
        s_avail, s_outage, s_badday, s_congestion = seed_seq.spawn(4)
        self.rng_avail = np.random.default_rng(s_avail)
        self.rng_outage = np.random.default_rng(s_outage)
        self.rng_badday = np.random.default_rng(s_badday)
        self.rng_congestion = np.random.default_rng(s_congestion)

        self.enable_outages = enable_outages
        self.enable_bad_days = enable_bad_days
        self.enable_congestion = enable_congestion

        n = registry.n_validators
        # 1. Initialize availability Markov chain with base_availability
        u_init = self.rng_avail.random(n)
        self.chain_online = u_init < self.registry.base_availability

        # 2. Regional outage state
        self.outage_remaining = np.zeros(self.config.n_regions, dtype=np.int64)

        # 3. Bad day state
        self.bad_day_remaining = np.zeros(n, dtype=np.int64)

        # 4. Network congestion state
        self.congestion_remaining = 0
        self.current_congestion_mult = 1.0

        self.first_round = True

    def step(self, current_window: int = 0) -> ProcessState:
        """Advance world processes for one round and return current state.
        
        Order:
        1. Availability chain
        2. Regional outages
        3. Bad days
        4. Congestion
        5. Active
        6. online = chain_online & region_not_in_outage & active
        Timers tick down after flags are read for this round.
        """
        n = self.registry.n_validators

        # 1. Availability Markov chain update
        if self.first_round:
            self.first_round = False
        else:
            u_avail = self.rng_avail.random(n)
            transition_prob = np.where(self.chain_online, self.registry.down_prob, self.registry.recover_prob)
            toggle = u_avail < transition_prob
            self.chain_online = self.chain_online ^ toggle

        # 2. Regional outages update
        # Check if new outages start for regions not currently in outage
        for r in range(self.config.n_regions):
            if self.outage_remaining[r] == 0:
                if self.rng_outage.random() < self.config.p_regional_outage:
                    duration = int(self.rng_outage.integers(self.config.outage_len_min, self.config.outage_len_max + 1))
                    if self.enable_outages:
                        self.outage_remaining[r] = duration

        region_in_outage = self.outage_remaining > 0
        region_ok = ~region_in_outage[self.registry.region]

        # 3. Bad days update
        # Check if new bad days start for validators not currently on one
        u_badday = self.rng_badday.random(n)
        start_badday = (self.bad_day_remaining == 0) & (u_badday < self.config.p_bad_day)
        if np.any(start_badday):
            durations = self.rng_badday.integers(
                self.config.bad_day_len_min,
                self.config.bad_day_len_max + 1,
                size=n,
            )
            if self.enable_bad_days:
                self.bad_day_remaining = np.where(start_badday, durations, self.bad_day_remaining)

        is_bad_day = self.bad_day_remaining > 0

        # 4. Congestion update
        if self.congestion_remaining == 0:
            self.current_congestion_mult = 1.0
            if self.rng_congestion.random() < self.config.p_congestion:
                c_dur = int(self.rng_congestion.integers(self.config.congestion_len_min, self.config.congestion_len_max + 1))
                c_mult = float(self.rng_congestion.uniform(self.config.congestion_mult_min, self.config.congestion_mult_max))
                if self.enable_congestion:
                    self.congestion_remaining = c_dur
                    self.current_congestion_mult = c_mult

        congestion_mult = self.current_congestion_mult

        # 5. Active validators based on join window
        is_active = current_window >= self.registry.join_window

        # 6. Combined online status
        online = self.chain_online & region_ok & is_active

        # Capture state for this round
        state = ProcessState(
            online=online.copy(),
            bad_day=is_bad_day.copy(),
            congestion_mult=congestion_mult,
            active=is_active.copy(),
            chain_online=self.chain_online.copy(),
            region_outage=region_in_outage.copy(),
        )

        # 7. Counters tick down after flags for this round have been read
        self.outage_remaining = np.maximum(0, self.outage_remaining - 1)
        self.bad_day_remaining = np.maximum(0, self.bad_day_remaining - 1)
        self.congestion_remaining = max(0, self.congestion_remaining - 1)
        if self.congestion_remaining == 0:
            self.current_congestion_mult = 1.0

        return state
