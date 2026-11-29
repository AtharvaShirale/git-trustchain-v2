"""Simulation Engine for TrustChain.
Orchestrates one round at a time across world processes, voting, latency,
consensus, and metrics recording with independent reproducible RNG streams.
"""

from dataclasses import dataclass
from typing import Optional, Dict, Any
import numpy as np
import pandas as pd

from .config import Config
from .registry import ValidatorRegistry, load_registry
from .processes import WorldProcesses
from .voting import compute_votes
from .latency import compute_latencies
from .consensus import evaluate_consensus, ConsensusResult
from .recorder import MetricsRecorder


@dataclass
class RoundResult:
    tx_id: int
    round_no: int
    window: int
    outcome: int               # 1 = accepted, 0 = rejected, -1 = skipped
    skipped: bool
    decision_ms: float         # NaN if skipped
    yes_share: float
    no_share: float
    online_share: float
    window_closed: bool

    # Optional details for live demo loading bar
    validator_votes: Optional[np.ndarray] = None    # 1=YES, 0=NO, -1=offline/no vote
    latencies: Optional[np.ndarray] = None          # ms
    online: Optional[np.ndarray] = None             # bool array
    timeline: Optional[Dict[str, Any]] = None       # timeline of arrivals


class SimulationEngine:
    """Manages the end-to-end lifecycle of transaction rounds and windows."""

    def __init__(
        self,
        registry: Optional[ValidatorRegistry] = None,
        config: Optional[Config] = None,
        seed: Optional[int] = None,
        planned_run: Optional[int] = None,
        enable_outages: bool = True,
        enable_bad_days: bool = True,
        enable_congestion: bool = True,
    ):
        self.config = config or Config()
        self.registry = registry or load_registry(config=self.config)
        self.master_seed = seed if seed is not None else self.config.seed
        self.planned_run = planned_run or self.config.run_length

        # Split master seed into 3 independent streams: world, votes, latency
        seed_seq = np.random.SeedSequence(self.master_seed)
        s_world, s_votes, s_latency = seed_seq.spawn(3)

        self.processes = WorldProcesses(
            registry=self.registry,
            config=self.config,
            seed=s_world.generate_state(1)[0],
            enable_outages=enable_outages,
            enable_bad_days=enable_bad_days,
            enable_congestion=enable_congestion,
        )
        self.rng_votes = np.random.default_rng(s_votes)
        self.rng_latency = np.random.default_rng(s_latency)

        self.recorder = MetricsRecorder(self.registry, self.config)

        self.current_round = 0
        self._latest_window_features: Optional[pd.DataFrame] = None

    def process_transaction(
        self,
        tx_id: int,
        sender: int,
        receiver: int,
        weight: int,
        truth_valid: bool,
        detail: bool = False,
    ) -> RoundResult:
        """Execute a full round for one transaction.
        
        Order:
        1. World update (availability, regional outage, bad days, congestion, active)
        2. Votes (vectorized compute_votes)
        3. Latency (vectorized compute_latencies)
        4. Consensus (evaluate_consensus)
        5. Recording (record_round)
        """
        round_no = self.current_round
        window_idx = round_no // self.config.window_size

        # 1. World processes update
        world_state = self.processes.step(current_window=window_idx)
        online = world_state.online
        active = world_state.active
        bad_day = world_state.bad_day
        congestion_mult = world_state.congestion_mult

        # 2. Compute votes
        votes = compute_votes(
            registry=self.registry,
            truth_valid=truth_valid,
            sender=sender,
            receiver=receiver,
            round_no=round_no,
            planned_run=self.planned_run,
            bad_day=bad_day,
            rng=self.rng_votes,
            config=self.config,
        )

        # 3. Compute latencies
        latencies = compute_latencies(
            registry=self.registry,
            weight=weight,
            congestion_mult=congestion_mult,
            bad_day=bad_day,
            rng=self.rng_latency,
            config=self.config,
        )

        # 4. Evaluate consensus
        consensus_res = evaluate_consensus(
            registry=self.registry,
            votes=votes,
            latencies=latencies,
            online=online,
            active=active,
            config=self.config,
            include_timeline=detail,
        )

        # 5. Record round in metrics recorder
        self.recorder.record_round(
            votes=votes,
            latencies=latencies,
            online=online,
            active=active,
            outcome=consensus_res.outcome,
            sender=sender,
            receiver=receiver,
        )

        # Check if window closed
        self.current_round += 1
        window_closed = (self.current_round % self.config.window_size == 0)
        if window_closed:
            self._latest_window_features = self.recorder.close_window(window_idx)

        # Build optional demo detail
        validator_votes = None
        v_lats = None
        v_online = None
        timeline = None

        if detail:
            # 1 = YES, 0 = NO, -1 = offline / no vote
            validator_votes = np.where(online & active, np.where(votes, 1, 0), -1)
            v_lats = latencies.copy()
            v_online = (online & active).copy()
            timeline = consensus_res.timeline

        return RoundResult(
            tx_id=tx_id,
            round_no=round_no,
            window=window_idx,
            outcome=consensus_res.outcome,
            skipped=consensus_res.skipped,
            decision_ms=consensus_res.decision_ms,
            yes_share=consensus_res.yes_stake_share,
            no_share=consensus_res.no_stake_share,
            online_share=consensus_res.online_stake_share,
            window_closed=window_closed,
            validator_votes=validator_votes,
            latencies=v_lats,
            online=v_online,
            timeline=timeline,
        )

    def pop_window_features(self) -> Optional[pd.DataFrame]:
        """Retrieve and clear the features DataFrame of the window that just closed."""
        features = self._latest_window_features
        self._latest_window_features = None
        return features
