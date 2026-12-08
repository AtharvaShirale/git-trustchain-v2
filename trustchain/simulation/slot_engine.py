"""Integrated SimPy + Vectorized NumPy Slot Engine for TrustChain V2.

Single unified V2 engine supporting both Traditional PoS and TrustChain policies:
  - Exogenous Poisson request arrivals driven through SimPy virtual time
  - Per-slot immutable trust snapshot (strict causality; no mid-slot updates)
  - Slot-indexed deterministic RNG streams preventing cross-policy RNG drift
  - Proposer block construction (6 behavioural types)
  - Vectorized ledger-derived validator voting and network/check latencies
  - Exact integer 2/3 raw-stake consensus with slot-relative voting deadline D
  - Consensus-gated ledger commits and exact accounting conservation
  - 1,000-attempt observation windows feeding offline ML scorer & Trust Engine
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Optional, Sequence
import numpy as np
import pandas as pd
import simpy

from trustchain.config import BankConfig, V2Config
from trustchain.bank import (
    CheckFailureReason,
    ExogenousDemandGenerator,
    ExogenousRequest,
    Ledger,
    Mempool,
    TxStatus,
    V2Transaction,
)
from trustchain.validators import (
    PublicValidatorTable,
    ValidatorWorldRegistry,
    WorldProcessesV2,
    compute_slot_latencies,
)
from trustchain.validators.agents import BlockBuildResult, build_proposed_block, compute_block_votes
from trustchain.consensus import BlockConsensusResult, evaluate_block_consensus
from trustchain.features import ClosedWindowRecord, ObservationTrackerV2
from trustchain.ml import IncrementalHistoryTracker, OfflineTrustScorer, non_ml_agreement_scores
from trustchain.ml.payment_adaptive import PaymentAdaptiveTrust
from trustchain.trust import PolicyName, ProposerSelectionRecord, SelectionMode, TrustEngine, TrustSnapshot, select_proposer
from .payment import PaymentAttempt

LAB_MAX_SLOTS = 1200


@dataclass
class SlotRecord:
    slot_idx: int
    slot_start_ms: float
    broadcast_offset_ms: float
    proposer_id: int
    proposer_raw_stake: float
    proposer_effective_trust: float
    proposer_weight: float
    proposer_prob: float
    proposer_status: str
    is_warmup: bool
    trust_version: int
    block_tx_count: int
    block_invalid_count: int
    accepted_count: int
    rejected_count: int
    undecided_count: int
    committed_count: int
    wrongly_accepted_invalid: int
    wrongly_rejected_valid: int
    mempool_size_after: int
    online_active_count: int
    on_time_count: int
    online_stake_share: float
    on_time_stake_share: float
    mean_decision_ms: float
    tx_attempts_cumulative: int
    closed_windows_in_slot: List[int] = field(default_factory=list)


@dataclass
class LiveSlotBundle:
    """Rich single-slot snapshot emitted for backend WebSocket / UI inspection."""

    slot_record: SlotRecord
    selection: ProposerSelectionRecord
    trust_snapshot: TrustSnapshot
    block_txs: List[Dict[str, Any]]
    featured_timeline: Optional[Dict[str, Any]]
    validator_states: Dict[str, Any]
    ledger_summary: Dict[str, Any]
    closed_windows: List[ClosedWindowRecord]


@dataclass
class SimulationRunResult:
    policy: PolicyName
    selection_mode: SelectionMode
    seed: int
    scenario: str
    slot_records: List[SlotRecord]
    windows: List[pd.DataFrame]
    trust_rows: List[Dict[str, Any]]  # window, validator_id, p_bad, effective_trust, is_prior, applied_from_slot
    transactions: List[V2Transaction]
    total_requests: int
    total_attempts: int
    total_committed: int
    total_rejected: int
    total_expired: int
    total_pending_end: int
    wrongly_accepted_invalid: int
    wrongly_rejected_valid: int
    conservation_ok: bool
    conservation_diff_minor: int
    ledger_summary: Dict[str, Any]


class SlotSimulatorV2:
    """Unified discrete-event + vectorized V2 blockchain simulator."""

    def __init__(
        self,
        registry: ValidatorWorldRegistry,
        public_table: PublicValidatorTable,
        requests: Sequence[ExogenousRequest],
        policy: PolicyName = "trustchain",
        selection_mode: SelectionMode = "weighted_draw",
        seed: int = 42,
        scorer: Optional[OfflineTrustScorer] = None,
        scorer_mode: str = "offline_ml",  # "offline_ml" | "no_ml" | "stake_only"
        config: Optional[V2Config] = None,
        bank_config: Optional[BankConfig] = None,
        alpha: Optional[float] = None,
        floor: Optional[float] = None,
        use_recency: bool = True,
        capture_live_detail: bool = False,
        max_slots: Optional[int] = None,
        interactive: bool = False,
        retain_research_history: bool = True,
    ):
        self.registry = registry
        self.public_table = public_table
        self.requests = list(requests)
        self.total_requests = len(self.requests)
        self.policy = policy
        self.selection_mode = selection_mode
        self.seed = int(seed)
        self.scorer = scorer
        self.scorer_mode = scorer_mode
        self.config = config or registry.config
        self.bank_cfg = bank_config or BankConfig()
        self.capture_live_detail = capture_live_detail
        self.interactive = interactive
        self.retain_research_history = retain_research_history
        self._auto_clock_ms = 0.0
        self._bank_day_origin = None
        self._manual_queue: list[ExogenousRequest] = []
        self.payment_attempts: dict[int, list[PaymentAttempt]] = {}

        if self.policy == "trustchain" and self.scorer_mode == "offline_ml" and self.scorer is None:
            raise ValueError("OfflineTrustScorer is required for trustchain policy in offline_ml mode")

        # Baseline immutable raw integer consensus stake (Rule #1 guard)
        self._base_reg_stake_int = registry.stake_int.copy()
        self._base_pub_stake_int = public_table.stake_int.copy()

        # SimPy environment & ledger/mempool state
        self.env = simpy.Environment(initial_time=0.0)
        self.ledger = Ledger(config=self.bank_cfg)
        self.mempool = Mempool(bank_config=self.bank_cfg, sim_config=self.config)

        # World environmental processes
        env_seed = int(np.random.SeedSequence([self.seed, 101]).generate_state(1)[0])
        self.world = WorldProcessesV2(registry=self.registry, config=self.config, seed=env_seed)

        # Observation & ML & Trust Engine
        self.observer = ObservationTrackerV2(n_validators=self.registry.n_validators, config=self.config)
        self.history_tracker = IncrementalHistoryTracker(n_validators=self.registry.n_validators, config=self.config)
        self.trust_engine = TrustEngine(
            public_table=self.public_table,
            config=self.config,
            alpha=alpha,
            floor=floor,
            use_recency=use_recency,
        )
        self.payment_adaptive = None

        # Tracking buffers
        self.all_txs: Dict[int, V2Transaction] = {}
        self.slot_records: List[SlotRecord] = []
        self.slot_totals = (0, 0, 0, 0)
        self.keep_slot_records = True
        self.trust_rows: List[Dict[str, Any]] = []
        self._arrived_count = 0
        self._total_attempts = 0
        self._wrongly_accepted_invalid = 0
        self._wrongly_rejected_valid = 0
        self._slot_idx = 0

        # Bound max slots reasonably after all requests arrive
        if interactive:
            self.max_slots = LAB_MAX_SLOTS
        elif max_slots is not None:
            self.max_slots = int(max_slots)
        else:
            last_arrival = self.requests[-1].arrival_ms if self.requests else 0.0
            est_arrival_slots = int(np.ceil(last_arrival / self.config.slot_duration_ms)) + 1
            self.max_slots = est_arrival_slots + self.config.max_tx_age_slots + 25

        # Record initial window 0 application-prior metadata
        init_snap = self.trust_engine.current_snapshot()
        self._record_trust_application_rows(window_idx=0, applied_from_slot=0, snap=init_snap)

        # Register SimPy arrival process
        if not interactive:
            self.env.process(self._arrival_process())

    def queue_payment(self, request: ExogenousRequest) -> None:
        self._manual_queue.append(request)
        self.payment_attempts[request.req_id] = []

    def enable_payment_adaptive(self) -> None:
        if self.policy != "trustchain" or self.scorer_mode != "offline_ml" or self._total_attempts:
            raise ValueError("Adaptive observations must start on a new learned TrustChain session")
        self.payment_adaptive = PaymentAdaptiveTrust(self.observer, self.history_tracker, self.scorer)

    def live_trust_snapshot(self) -> TrustSnapshot:
        if self.payment_adaptive is not None and self.payment_adaptive.snapshot is not None:
            return self.payment_adaptive.snapshot
        return self.trust_engine.current_snapshot()

    def use_canonical_trust(self) -> None:
        if self.payment_adaptive is None:
            return
        if self.payment_adaptive.snapshot is not None:
            self.trust_engine.trust_version += 1
        self.payment_adaptive.clear()

    def payment_had_on_time_votes(self, payment_id: int) -> bool:
        return any(np.any(attempt.active & attempt.online &
                         (attempt.reply_ms <= attempt.summary["deadline_ms"]))
                   for attempt in self.payment_attempts[payment_id])

    def apply_payment_trust(self, payment_id: int) -> Optional[dict]:
        if self.payment_adaptive is None:
            return None
        if self.payment_adaptive.canonical_closed_at_slot == self._slot_idx - 1:
            return {"status": "canonical_boundary"}
        active = self.public_table.join_window <= (
            self._slot_idx * self.config.txs_per_slot_equiv // self.config.window_size
        )
        version = self.trust_engine.trust_version
        previous = (self.payment_adaptive.snapshot, self.payment_adaptive.status, self.payment_adaptive.last_inference)
        try:
            event = self.payment_adaptive.evaluate(
                self.trust_engine.current_snapshot(), active, self.observer.c,
                self.payment_had_on_time_votes(payment_id),
            )
        except Exception:
            # Settlement has already occurred. Preserve the last usable draw policy.
            self.payment_adaptive.snapshot, self.payment_adaptive.status, self.payment_adaptive.last_inference = previous
            return {"status": "unavailable"}
        snapshot = self.payment_adaptive.snapshot
        if snapshot is not None and snapshot.trust_version > version:
            self.trust_engine.trust_version = snapshot.trust_version
            event["applied_from_slot"] = self._slot_idx
            event["trust_version"] = snapshot.trust_version
        return event

    def _admit_lab_requests(self, slot_start_ms: float, automatic: bool) -> None:
        if automatic:
            if self._slot_idx:
                self._auto_clock_ms += self.config.slot_duration_ms
            while self._arrived_count < self.total_requests:
                request = self.requests[self._arrived_count]
                if request.arrival_ms > self._auto_clock_ms:
                    break
                arrived_at = slot_start_ms - (self._auto_clock_ms - request.arrival_ms)
                admitted_slot = int(arrived_at // self.config.slot_duration_ms)
                self.ledger.advance_day_to(request.request_day)
                self.mempool.admit_request(replace(request, arrival_ms=arrived_at), self.ledger, admitted_slot)
                self._arrived_count += 1
        if self.max_slots is None and self._slot_idx >= LAB_MAX_SLOTS:
            if self._bank_day_origin is None:
                self._bank_day_origin = (self._slot_idx, self.ledger.current_day)
            start_slot, start_day = self._bank_day_origin
            expected_per_slot = self.config.arrival_rate_per_sec * self.config.slot_duration_ms / 1000
            elapsed_days = int((self._slot_idx - start_slot) * expected_per_slot // self.bank_cfg.txs_per_day)
            self.ledger.advance_day_to(start_day + elapsed_days)
        for request in self._manual_queue:
            self.mempool.admit_request(request, self.ledger, self._slot_idx)
        self._manual_queue.clear()

    def _arrival_process(self):
        """SimPy process admitting shared external requests at their Poisson arrival times."""
        for req in self.requests:
            wait = req.arrival_ms - float(self.env.now)
            if wait > 0.0:
                yield self.env.timeout(wait)
            if req.request_day > self.ledger.current_day:
                self.ledger.advance_day_to(req.request_day)
            admitted_slot = int(float(self.env.now) // self.config.slot_duration_ms)
            self.mempool.admit_request(req, self.ledger, current_slot=admitted_slot)
            self._arrived_count += 1

    def is_finished(self) -> bool:
        if self.interactive:
            return self.max_slots is not None and self._slot_idx >= self.max_slots
        all_arrived = self._arrived_count >= self.total_requests
        drained = self.mempool.size() == 0
        return (all_arrived and drained) or (self._slot_idx >= self.max_slots)

    def _slot_rng(self, stream_tag: int, slot_idx: int) -> np.random.Generator:
        return np.random.default_rng(np.random.SeedSequence([self.seed, stream_tag, slot_idx]))

    def _record_trust_application_rows(
        self,
        window_idx: int,
        applied_from_slot: int,
        snap: TrustSnapshot,
    ) -> None:
        if not self.retain_research_history:
            return
        vids = self.public_table.validator_id
        for i in range(self.public_table.n_validators):
            self.trust_rows.append(
                {
                    "window": int(window_idx),
                    "validator_id": int(vids[i]),
                    "p_bad": float(np.round(snap.p_bad[i], 6)),
                    "effective_trust": float(snap.effective_trust[i]),
                    "is_prior": bool(snap.is_prior[i]),
                    "applied_from_slot": int(applied_from_slot),
                }
            )

    def step_slot(self, capture_detail: Optional[bool] = None, automatic: bool = False) -> Optional[LiveSlotBundle]:
        """Advance virtual time to the next slot and execute the complete slot lifecycle."""
        if self.is_finished():
            return None

        detail = self.capture_live_detail if capture_detail is None else capture_detail
        t = self._slot_idx
        slot_start_ms = float(t * self.config.slot_duration_ms)

        # Advance SimPy clock to slot_start_ms so only requests with arrival_ms <= slot_start_ms are in mempool
        if self.interactive:
            self._admit_lab_requests(slot_start_ms, automatic)
        elif slot_start_ms > float(self.env.now):
            self.env.run(until=slot_start_ms)

        # Rule #1 invariant verification at slot start
        if not np.array_equal(self.registry.stake_int, self._base_reg_stake_int):
            raise RuntimeError("Rule #1 violation: registry.stake_int modified")
        if not np.array_equal(self.public_table.stake_int, self._base_pub_stake_int):
            raise RuntimeError("Rule #1 violation: public_table.stake_int modified")

        # 1. Immutable trust snapshot BEFORE slot begins
        snap = self.live_trust_snapshot()

        # 2. Exogenous environmental step (shared joining schedule based on slot_idx)
        exogenous_obs_win = int((t * self.config.txs_per_slot_equiv) // self.config.window_size)
        env_state = self.world.step_slot(completed_observation_window=exogenous_obs_win)

        # 3. Shared slot uniform draw u[t]
        u_rng = self._slot_rng(1001, t)
        u_draw = float(u_rng.random())

        # 4. Proposer selection
        selection = select_proposer(
            slot_idx=t,
            public_table=self.public_table,
            effective_trust=snap.effective_trust,
            active_mask=env_state.active,
            policy=self.policy,
            u_draw=u_draw,
            trust_version=snap.trust_version,
            mode=self.selection_mode,
            expected_raw_stake_int=self._base_pub_stake_int,
        )
        prop_id = selection.proposer_id
        prop_online = bool(env_state.online[prop_id])

        # 5. Proposer builds block
        exog_progress = (self._arrived_count / self.total_requests) if self.total_requests > 0 else 0.0
        prop_rng = self._slot_rng(4001, t)
        build_res: BlockBuildResult = build_proposed_block(
            proposer_id=prop_id,
            proposer_online=prop_online,
            registry=self.registry,
            mempool=self.mempool,
            ledger=self.ledger,
            rng=prop_rng,
            exogenous_progress=exog_progress,
            config=self.config,
        )
        block_txs = build_res.txs

        # 6. Vectorized validator voting and latencies
        vote_rng = self._slot_rng(3001, t)
        lat_rng = self._slot_rng(2001, t)

        votes_matrix, ledger_valid, ledger_reasons = compute_block_votes(
            registry=self.registry,
            block_txs=block_txs,
            ledger=self.ledger,
            bad_day=env_state.bad_day,
            rng=vote_rng,
            exogenous_progress=exog_progress,
            config=self.config,
        )
        block_weights = np.array([tx.weight for tx in block_txs], dtype=np.int64)
        _, bundle_reply_ms = compute_slot_latencies(
            registry=self.registry,
            block_weights=block_weights,
            congestion_mult=env_state.congestion_mult,
            bad_day=env_state.bad_day,
            rng=lat_rng,
            broadcast_offset_ms=build_res.broadcast_offset_ms,
            config=self.config,
        )

        # 7. Exact raw-stake 2/3 consensus
        cons_res: BlockConsensusResult = evaluate_block_consensus(
            registry=self.registry,
            votes_matrix=votes_matrix,
            bundle_reply_ms=bundle_reply_ms,
            online=env_state.online,
            active=env_state.active,
            deadline_ms=self.config.voting_deadline_ms,
            config=self.config,
            include_timelines=detail,
            timeline_indices=(0,),
            expected_raw_stake_int=self._base_reg_stake_int,
        )

        # 8. Process transaction outcomes, ledger commits, and observation attempts
        n_invalid_in_block = int(np.sum(~ledger_valid)) if len(ledger_valid) > 0 else 0
        acc_cnt = 0
        rej_cnt = 0
        und_cnt = 0
        comm_cnt = 0
        slot_wrong_acc = 0
        slot_wrong_rej = 0
        decision_times: List[float] = []
        pending_closed_windows: List[ClosedWindowRecord] = []
        block_summaries: List[Dict[str, Any]] = []
        featured_timeline: Optional[Dict[str, Any]] = None
        evidence_probabilities: Optional[np.ndarray] = None
        block_outcomes: List[int] = []
        block_senders: List[int] = []
        block_receivers: List[int] = []

        for j, tx in enumerate(block_txs):
            self.all_txs[tx.tx_id] = tx
            tx_res = cons_res.tx_results[j]
            block_outcomes.append(tx_res.outcome)
            block_senders.append(tx.sender)
            block_receivers.append(tx.receiver)
            tx.attempt_count += 1
            if tx.first_included_slot is None:
                tx.first_included_slot = t
            tx.last_included_slot = t
            tx.consensus_outcome = tx_res.outcome
            abs_decision_ms = slot_start_ms + tx_res.decision_ms
            tx.decision_ms = abs_decision_ms
            self._total_attempts += 1

            is_valid = bool(ledger_valid[j])
            attempts = self.payment_attempts.get(tx.req_id)
            before = self.payment_accounts(tx) if attempts is not None else None
            if tx_res.outcome == 1:
                acc_cnt += 1
                decision_times.append(tx_res.decision_ms)
                if not is_valid:
                    slot_wrong_acc += 1
                    self._wrongly_accepted_invalid += 1
                committed_ok, reason = self.ledger.commit_tx(tx, commit_ms=abs_decision_ms)
                if committed_ok:
                    comm_cnt += 1
                else:
                    tx.status = TxStatus.ACCEPTED
                    tx.failure_reason = reason
                self.mempool.remove_finalized(tx.tx_id, ledger=self.ledger)
            elif tx_res.outcome == 0:
                rej_cnt += 1
                decision_times.append(tx_res.decision_ms)
                if is_valid:
                    slot_wrong_rej += 1
                    self._wrongly_rejected_valid += 1
                tx.status = TxStatus.REJECTED
                tx.failure_reason = ledger_reasons[j]
                self.mempool.rejected_count += 1
                self.mempool.remove_finalized(tx.tx_id, ledger=self.ledger)
            else:
                und_cnt += 1
                tx.failure_reason = ledger_reasons[j]
                self.mempool.return_undecided(tx)

            if attempts is not None:
                if evidence_probabilities is None:
                    active_raw_stake = float(self.public_table.stake[env_state.active].sum())
                    evidence_probabilities = selection.all_probabilities
                    if self.selection_mode == "argmax":
                        evidence_probabilities = np.zeros_like(evidence_probabilities)
                        evidence_probabilities[selection.proposer_id] = 1
                attempts.append(PaymentAttempt(
                    summary={
                        "slot": t, "proposer_id": selection.proposer_id,
                        "proposer_weight": selection.proposer_weight,
                        "proposer_effective_trust": selection.effective_trust,
                        "proposer_raw_stake": selection.raw_stake,
                        "stake_only_probability": selection.raw_stake / active_raw_stake,
                        "selection_mode": selection.mode,
                        "shared_draw": selection.u_draw if selection.mode == "weighted_draw" else None,
                        "proposer_probability": float(evidence_probabilities[selection.proposer_id]),
                        "trust_version": snap.trust_version, "nonce": tx.nonce,
                        "outcome": tx_res.outcome, "status": tx.status.value,
                        "block_validation": ledger_reasons[j].value,
                        "ledger_validation": tx.failure_reason.value if tx_res.outcome == 1 else None,
                        "deadline_ms": self.config.voting_deadline_ms,
                        "decision_offset_ms": tx_res.decision_ms, "decision_ms": abs_decision_ms,
                        "deciding_validator_id": tx_res.deciding_validator_id,
                        "yes_stake_int": tx_res.yes_stake_int, "no_stake_int": tx_res.no_stake_int,
                        "total_active_stake_int": tx_res.total_active_stake_int,
                        "before": before, "after": self.payment_accounts(tx),
                    },
                    active=env_state.active, online=env_state.online,
                    votes=votes_matrix[:, j].copy(), reply_ms=bundle_reply_ms,
                    weights=selection.all_weights, probabilities=evidence_probabilities,
                    trust=snap.effective_trust,
                ))

            if detail:
                if featured_timeline is None and tx_res.timeline is not None:
                    featured_timeline = {
                        "tx_id": tx.tx_id,
                        "sender": tx.sender,
                        "receiver": tx.receiver,
                        "amount": round(tx.amount_minor / self.bank_cfg.money_scale, 2),
                        "outcome": tx_res.outcome,
                        "decision_ms": round(tx_res.decision_ms, 2),
                        "deadline_ms": self.config.voting_deadline_ms,
                        "broadcast_offset_ms": round(build_res.broadcast_offset_ms, 2),
                        **tx_res.timeline,
                    }
                block_summaries.append(
                    {
                        "tx_id": tx.tx_id,
                        "sender": tx.sender,
                        "receiver": tx.receiver,
                        "amount": round(tx.amount_minor / self.bank_cfg.money_scale, 2),
                        "fee": round(tx.fee_minor / self.bank_cfg.money_scale, 2),
                        "nonce": tx.nonce,
                        "weight": tx.weight,
                        "status": tx.status.value,
                        "outcome": tx_res.outcome,
                        "committed": tx.committed,
                        "decision_ms": round(tx_res.decision_ms, 2),
                        "failure_reason": tx.failure_reason.value,
                    }
                )

        if len(block_txs) > 0:
            observation = dict(
                slot_idx=t,
                votes_matrix=votes_matrix,
                bundle_reply_ms=bundle_reply_ms,
                on_time_mask=cons_res.on_time_mask,
                active_mask=env_state.active,
                outcomes=block_outcomes,
                senders=block_senders,
                receivers=block_receivers,
                validator_ids=self.public_table.validator_id,
            )
            if self.payment_adaptive is not None:
                self.payment_adaptive.record(observation)
            pending_closed_windows = self.observer.record_block_attempts(**observation)

        # 9. Mempool expiry & conservation verification
        expired_txs = self.mempool.expire_stale(current_slot=t, ledger=self.ledger)
        for etx in expired_txs:
            self.all_txs[etx.tx_id] = etx
        cons_ok, cons_diff = self.ledger.verify_conservation()
        if not cons_ok:
            raise RuntimeError(f"Accounting conservation violated at slot {t}: diff={cons_diff}")

        # 10. Apply completed observation windows ONLY AFTER slot finishes (effective from slot t + 1)
        closed_ids: List[int] = []
        for closed in pending_closed_windows:
            closed_ids.append(closed.window_idx)
            feat_27 = self.history_tracker.push_window(closed.df)
            n_completed = closed.window_idx + 1
            if n_completed < self.config.warmup_windows or self.scorer_mode == "stake_only":
                p_bad = None
            elif self.scorer_mode == "no_ml":
                p_bad = non_ml_agreement_scores(closed.df)
            else:
                p_bad = self.scorer.score_feature_matrix(feat_27)

            new_snap = self.trust_engine.apply_completed_window(
                window_idx=closed.window_idx,
                predicted_p_bad=p_bad,
                active_at_window_end=env_state.active,
            )
            if self.payment_adaptive is not None:
                self.payment_adaptive.close(closed, self.history_tracker)
            # Record trust scores keyed by the NEXT application window index (strictly causal)
            self._record_trust_application_rows(
                window_idx=closed.window_idx + 1,
                applied_from_slot=t + 1,
                snap=new_snap,
            )

        online_share = (
            cons_res.online_active_stake_int / cons_res.total_active_stake_int
            if cons_res.total_active_stake_int > 0
            else 0.0
        )
        on_time_share = (
            cons_res.on_time_stake_int / cons_res.total_active_stake_int
            if cons_res.total_active_stake_int > 0
            else 0.0
        )
        mean_dec = float(np.mean(decision_times)) if decision_times else float("nan")

        slot_rec = SlotRecord(
            slot_idx=t,
            slot_start_ms=slot_start_ms,
            broadcast_offset_ms=build_res.broadcast_offset_ms,
            proposer_id=prop_id,
            proposer_raw_stake=selection.raw_stake,
            proposer_effective_trust=selection.effective_trust,
            proposer_weight=selection.proposer_weight,
            proposer_prob=selection.selection_probability,
            proposer_status=build_res.proposer_status,
            is_warmup=snap.is_warmup,
            trust_version=snap.trust_version,
            block_tx_count=len(block_txs),
            block_invalid_count=n_invalid_in_block,
            accepted_count=acc_cnt,
            rejected_count=rej_cnt,
            undecided_count=und_cnt,
            committed_count=comm_cnt,
            wrongly_accepted_invalid=slot_wrong_acc,
            wrongly_rejected_valid=slot_wrong_rej,
            mempool_size_after=self.mempool.size(),
            online_active_count=cons_res.online_active_count,
            on_time_count=cons_res.on_time_count,
            online_stake_share=online_share,
            on_time_stake_share=on_time_share,
            mean_decision_ms=mean_dec,
            tx_attempts_cumulative=self._total_attempts,
            closed_windows_in_slot=closed_ids,
        )
        slots, missed, transactions, invalid = self.slot_totals
        self.slot_totals = (slots + 1, missed + int(slot_rec.proposer_status in ("missed_offline", "empty_always_no")),
                            transactions + slot_rec.block_tx_count, invalid + slot_rec.block_invalid_count)
        if self.keep_slot_records:
            self.slot_records.append(slot_rec)
        self._slot_idx += 1

        if not detail:
            return None

        # Build public-only validator grid state (0=inactive, 1=offline, 2=late, 3=voted_yes, 4=voted_no, 5=on_time_empty)
        n = self.public_table.n_validators
        grid_codes = np.zeros(n, dtype=np.int64)
        grid_codes[~env_state.active] = 0
        grid_codes[env_state.active & (~env_state.online)] = 1
        grid_codes[env_state.active & env_state.online & (~cons_res.on_time_mask)] = 2
        if len(block_txs) > 0:
            # Representative vote state on first tx in block for grid visualization
            first_votes = votes_matrix[:, 0]
            ot_active = cons_res.on_time_mask & env_state.active
            grid_codes[ot_active & first_votes] = 3
            grid_codes[ot_active & (~first_votes)] = 4
        else:
            ot_active = cons_res.on_time_mask & env_state.active
            grid_codes[ot_active] = 5

        ledger_summary = {
            "current_day": self.ledger.current_day,
            "committed_count": self.ledger.committed_count,
            "rejected_count": self.mempool.rejected_count,
            "expired_count": self.mempool.expired_count,
            "mempool_size": self.mempool.size(),
            "fees_collected": round(self.ledger.total_fees_collected_minor / self.bank_cfg.money_scale, 2),
            "conservation_ok": cons_ok,
        }

        return LiveSlotBundle(
            slot_record=slot_rec,
            selection=selection,
            trust_snapshot=snap,
            block_txs=block_summaries,
            featured_timeline=featured_timeline,
            validator_states={
                "codes": grid_codes.tolist(),
                "proposer_id": prop_id,
                "reply_ms": np.round(bundle_reply_ms, 2).tolist(),
            },
            ledger_summary=ledger_summary,
            closed_windows=pending_closed_windows,
        )

    def payment_accounts(self, tx: V2Transaction | ExogenousRequest) -> dict:
        states = {}
        for role, account_id in (("sender", tx.sender), ("receiver", tx.receiver)):
            account = self.ledger.accounts[account_id]
            states[role] = {
                "balance_minor": account.balance_minor,
                "nonce": account.nonce,
                "daily_spent_minor": account.daily_spent_minor,
            }
        return states

    def run_all(self) -> SimulationRunResult:
        """Execute full simulation until all external requests settle or max_slots reached."""
        while not self.is_finished():
            self.step_slot(capture_detail=False)

        cons_ok, cons_diff = self.ledger.verify_conservation()
        windows = [rec.df for rec in self.observer.completed_windows]
        all_txs_with_waiting = list(self.all_txs.values())
        all_txs_with_waiting.extend(self.mempool.preview_waiting_transactions(self.ledger))
        return SimulationRunResult(
            policy=self.policy,
            selection_mode=self.selection_mode,
            seed=self.seed,
            scenario=self.registry.scenario_name,
            slot_records=self.slot_records,
            windows=windows,
            trust_rows=self.trust_rows,
            transactions=all_txs_with_waiting,
            total_requests=self.total_requests,
            total_attempts=self._total_attempts,
            total_committed=self.ledger.committed_count,
            total_rejected=self.mempool.rejected_count,
            total_expired=self.mempool.expired_count,
            total_pending_end=self.mempool.size(),
            wrongly_accepted_invalid=self._wrongly_accepted_invalid,
            wrongly_rejected_valid=self._wrongly_rejected_valid,
            conservation_ok=cons_ok,
            conservation_diff_minor=cons_diff,
            ledger_summary={
                "current_day": self.ledger.current_day,
                "committed_count": self.ledger.committed_count,
                "rejected_count": self.mempool.rejected_count,
                "expired_count": self.mempool.expired_count,
                "mempool_size": self.mempool.size(),
                "fees_collected": self.ledger.total_fees_collected_minor / self.bank_cfg.money_scale,
                "income_issued": self.ledger.total_income_issued_minor / self.bank_cfg.money_scale,
            },
        )
