"""Thread-safe paired simulation session manager for FastAPI + WebSocket streaming."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import asdict, replace
import json
import logging
import secrets
import threading
import time
import uuid
from typing import Any, Deque, Dict, List, Optional, Set
import numpy as np

from trustchain.config.settings import MAX_MANUAL_ACCOUNTS
from trustchain.config import BankConfig, V2Config
from trustchain.bank import CheckFailureReason, ExogenousDemandGenerator, ExogenousRequest, V2Transaction
from trustchain.bank.models import TxStatus
from trustchain.ml import OfflineTrustScorer
from trustchain.simulation import LiveSlotBundle, SlotSimulatorV2
from trustchain.trust import SelectionMode
from trustchain.trust.proposer import compute_proposer_weights
from trustchain.validators import (
    PublicValidatorTable,
    ValidatorWorldRegistry,
    apply_scenario_overrides,
    load_world_registry,
)

logger = logging.getLogger(__name__)

SCENARIO_DEFINITIONS: List[Dict[str, str]] = [
    {"id": "baseline", "label": "Baseline Population", "description": "Standard 1,000-validator population (22.6% Bad-200 stake share) with calibrated 7.5 req/s Poisson demand."},
    {"id": "bad_rich", "label": "High Malicious Stake (Bad-Rich)", "description": "Bad-200 stake elevated to 42% (> 1/3 blocking minority) to test stress resilience and safety limits."},
    {"id": "bad_poor", "label": "Low Malicious Stake (Bad-Poor)", "description": "Bad-200 stake reduced to 8% to inspect selection overhead under benign conditions."},
    {"id": "multi_company_bias", "label": "Multi-Company Bias", "description": "Biased validators target accounts 007, 001, 002, and 003 rather than a single company."},
    {"id": "late_turners", "label": "Accelerated Late Turners", "description": "40 biased validators behave honestly until 30% progress before transitioning."},
    {"id": "mid_run_joiners", "label": "Mid-Run Joiners (Cold Start)", "description": "New validators join at observation windows 15 and 22 initialized at the 25th percentile."},
    {"id": "alternative_bias", "label": "Alternative Bias (Rival Skipping)", "description": "Negative-direction bias skipping target and rival transactions without positive approval inflation."},
    {"id": "argmax_vs_draw", "label": "Deterministic Argmax Variant", "description": "TrustChain uses deterministic argmax instead of weighted random draw for comparison."},
    {"id": "overload_8rps", "label": "Overload Demand Stress (8 req/s)", "description": "Elevated 8.0 req/s (96 req/slot) arrival stress exceeding Traditional PoS sustained capacity."},
]

VALID_SCENARIO_IDS = {s["id"] for s in SCENARIO_DEFINITIONS}


def _tx_to_public_dict(tx: V2Transaction, money_scale: int) -> Dict[str, Any]:
    return {
        "tx_id": tx.tx_id,
        "req_id": tx.req_id,
        "sender": tx.sender,
        "receiver": tx.receiver,
        "amount": round(tx.amount_minor / money_scale, 2),
        "fee": round(tx.fee_minor / money_scale, 2),
        "nonce": tx.nonce,
        "weight": tx.weight,
        "arrival_ms": round(tx.arrival_ms, 2),
        "admitted_slot": tx.admitted_slot,
        "materialized_day": tx.materialized_day,
        "status": tx.status.value,
        "attempt_count": tx.attempt_count,
        "first_included_slot": tx.first_included_slot,
        "last_included_slot": tx.last_included_slot,
        "decision_ms": round(tx.decision_ms, 2) if tx.decision_ms is not None else None,
        "commit_ms": round(tx.commit_ms, 2) if tx.commit_ms is not None else None,
        "consensus_outcome": tx.consensus_outcome,
        "committed": tx.committed,
        "failure_reason": tx.failure_reason.value,
    }


class SimulationSessionManager:
    """Manages one genuine paired V2 simulation session at a time."""

    def __init__(self, n_requests: int = 40_000, *, adaptive_payments: bool = False, assets=None, lab_mode=None):
        self.adaptive_payments = adaptive_payments
        self.config = V2Config()
        self.bank_config = BankConfig()
        self.n_requests = int(n_requests)

        self._lock = threading.RLock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._clients: Set[Any] = set()
        self._pending_updates: Deque[tuple] = deque(maxlen=4)
        self._delivery_scheduled = False
        self._owner_token: Optional[str] = None
        self._owner_touched = time.monotonic()
        self._activity_touched = self._owner_touched

        # Load immutable base assets once
        self.scorer: Optional[OfflineTrustScorer] = None
        self.model_error: Optional[str] = None
        if assets is None:
            self._base_registry = load_world_registry(config=self.config)
            self._load_scorer()
        else:
            self._base_registry, self.scorer, self.model_error = assets
        self._public_table = self._base_registry.to_public()

        # Session state
        self.session_id: str = str(uuid.uuid4())
        self.status: str = "ready"
        self.scenario: str = "baseline"
        self.seed: int = 2026
        self.speed: float = 1.0
        self.seq: int = 0
        self.error_message: Optional[str] = None

        self._trad_sim: Optional[SlotSimulatorV2] = None
        self._tc_sim: Optional[SlotSimulatorV2] = None
        self._active_reg: Optional[ValidatorWorldRegistry] = None

        self._slot_history: Deque[Dict[str, Any]] = deque(maxlen=400)
        self._latest_bundle_payload: Optional[Dict[str, Any]] = None
        self._validator_trust_history: Dict[int, List[Dict[str, Any]]] = {
            i: [] for i in range(self._public_table.n_validators)
        }
        self._latest_window_metrics: Dict[str, Any] = {}

        self._worker_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._pause_event = threading.Event()  # set => running; cleared => paused

        self.lab_mode: Optional[str] = lab_mode
        self._payments: dict[int, ExogenousRequest] = {}
        self._payment_keys: dict[str, int] = {}
        self._run_target: Optional[tuple[str, int]] = None
        self._init_engines()

    def _load_scorer(self) -> None:
        try:
            self.scorer = OfflineTrustScorer.load(config=self.config)
            self.model_error = None
        except Exception as exc:
            self.scorer = None
            self.model_error = f"Trained model unavailable ({type(exc).__name__})."
            logger.warning("%s Check the configured model file and runtime dependencies.", self.model_error)

    def reload_scorer_if_missing(self) -> None:
        if self.scorer is None:
            self._load_scorer()

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def authorize(self, token: str, *, touch: bool = True) -> bool:
        with self._lock:
            valid = (
                self._owner_token is not None
                and time.monotonic() - self._owner_touched < 900
                and secrets.compare_digest(self._owner_token.encode(), token.encode())
            )
            if valid and touch:
                self._owner_touched = self._activity_touched = time.monotonic()
            return valid

    def idle_for(self) -> float:
        return time.monotonic() - self._activity_touched

    def touch_activity(self) -> None:
        self._activity_touched = time.monotonic()

    def has_customer_account(self, account_id: int) -> bool:
        return False

    def claim(self, token: str, *, preserve_session: bool = False) -> Optional[str]:
        with self._lock:
            if self.authorize(token):
                return self._owner_token
            if self._owner_token is not None:
                if time.monotonic() - self._owner_touched < 900:
                    return None
                self._clients.clear()
                self._pending_updates.clear()
                if not preserve_session:
                    self.lab_mode = None
                    self.reset(scenario="baseline", seed=2026)
            self._owner_token = secrets.token_urlsafe(32)
            self._owner_touched = self._activity_touched = time.monotonic()
            return self._owner_token

    def dispose(self) -> None:
        with self._lock:
            self._stop_worker()
            self._owner_token = None
            self._clients.clear()
            self._pending_updates.clear()
            self._trad_sim = self._tc_sim = None
            self._active_reg = None
            self._slot_history.clear()
            self._latest_bundle_payload = None
            self._validator_trust_history.clear()
            self._latest_window_metrics.clear()
            self._payments.clear()
            self._payment_keys.clear()
            self._payment_trust.clear()

    def revoke_admin(self, token: str) -> None:
        with self._lock:
            if self.authorize(token, touch=False):
                self._owner_token = None
                self._clients.clear()
                self._pending_updates.clear()

    def register_ws(self, queue: asyncio.Queue, token: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            if not self.authorize(token) or len(self._clients) >= 4:
                return None
            self._clients.add(queue)
            return self.get_snapshot()

    def unregister_ws(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._clients.discard(queue)

    def _broadcast(self, event_type: str, payload: Dict[str, Any], session_id: str) -> None:
        with self._lock:
            if session_id != self.session_id:
                return
            self.seq += 1
            if not self._clients or self._loop is None or self._loop.is_closed():
                return
            msg = {
                "type": event_type,
                "schema_version": self.config.schema_version,
                "session_id": session_id,
                "seq": self.seq,
                **payload,
            }
            raw = json.dumps(msg, allow_nan=False)
            self._pending_updates.append((tuple(self._clients), raw))
            if not self._delivery_scheduled:
                self._delivery_scheduled = True
                self._loop.call_soon_threadsafe(self._deliver_updates)

    def _deliver_updates(self) -> None:
        with self._lock:
            pending = tuple(self._pending_updates)
            self._pending_updates.clear()
            self._delivery_scheduled = False
        for clients, raw in pending:
            for queue in clients:
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(raw)

    def _init_engines(self) -> None:
        self.reload_scorer_if_missing()
        active_cfg = (
            replace(self.config, arrival_rate_per_sec=8.0)
            if self.scenario == "overload_8rps"
            else self.config
        )
        reg = apply_scenario_overrides(self._base_registry, scenario=self.scenario)
        pub = reg.to_public()
        self._active_reg = reg
        self._public_table = pub
        reqs = ExogenousDemandGenerator(
            seed=self.seed,
            bank_config=self.bank_config,
            sim_config=active_cfg,
        ).generate_requests(self.n_requests)

        sel_mode: SelectionMode = "argmax" if self.scenario == "argmax_vs_draw" else "weighted_draw"
        self._trad_sim = SlotSimulatorV2(
            registry=reg,
            public_table=pub,
            requests=reqs,
            policy="traditional",
            selection_mode="weighted_draw",
            seed=self.seed,
            scorer=None,
            scorer_mode="stake_only",
            config=active_cfg,
            bank_config=self.bank_config,
            capture_live_detail=True,
            interactive=self.lab_mode is not None,
            retain_research_history=False,
        )
        tc_mode = "offline_ml" if self.scorer is not None else "no_ml"
        self._tc_sim = SlotSimulatorV2(
            registry=reg,
            public_table=pub,
            requests=reqs,
            policy="trustchain",
            selection_mode=sel_mode,
            seed=self.seed,
            scorer=self.scorer,
            scorer_mode=tc_mode,
            config=active_cfg,
            bank_config=self.bank_config,
            capture_live_detail=True,
            interactive=self.lab_mode is not None,
            retain_research_history=False,
        )
        if self.adaptive_payments and self.lab_mode is not None and self.scorer is not None:
            self._tc_sim.enable_payment_adaptive()
        self._slot_history.clear()
        self._latest_bundle_payload = None
        self._validator_trust_history = {i: [] for i in range(pub.n_validators)}
        self._latest_window_metrics = {}
        self._previous_trust = self._tc_sim.trust_engine.current_snapshot()
        self._payments.clear()
        self._manual_accounts: list[int] = []
        self._manual_account_keys: dict[str, int] = {}
        self._payment_keys.clear()
        self._run_target = None
        self._prepared_at_slot: Optional[int] = None
        self._payment_trust: dict[int, dict[str, Any]] = {}
        self._adaptive_history_ids = deque(maxlen=12)
        self.error_message = None if self.scorer is not None else self.model_error

    def _stop_worker(self) -> None:
        with self._lock:
            stop = self._stop_event
            stop.set()
            self._pause_event.set()
            self._worker_thread = None
            self._stop_event = threading.Event()
            self._pause_event = threading.Event()

    def _format_side_bundle(self, bundle: LiveSlotBundle, sim: SlotSimulatorV2) -> Dict[str, Any]:
        sr = bundle.slot_record
        snap = bundle.trust_snapshot
        sel = bundle.selection
        s_count, bad_slots, total_tx, total_inv = sim.slot_totals

        # Public-only proposer & summary metrics (zero hidden labels)
        return {
            "policy": sim.policy,
            "slot_idx": sr.slot_idx,
            "slot_start_ms": sr.slot_start_ms,
            "broadcast_offset_ms": round(sr.broadcast_offset_ms, 2),
            "proposer_id": sr.proposer_id,
            "proposer_region": int(sim.public_table.region[sr.proposer_id]),
            "proposer_raw_stake": round(sr.proposer_raw_stake, 2),
            "proposer_effective_trust": round(sr.proposer_effective_trust, 4),
            "proposer_weight": round(sr.proposer_weight, 2),
            "proposer_probability": 1.0 if sim.selection_mode == "argmax" else round(sr.proposer_prob, 6),
            "proposer_status": sr.proposer_status,
            "is_warmup": sr.is_warmup,
            "trust_version": sr.trust_version,
            "completed_obs_window": snap.completed_obs_window,
            "block_tx_count": sr.block_tx_count,
            "block_invalid_count": sr.block_invalid_count,
            "accepted_count": sr.accepted_count,
            "rejected_count": sr.rejected_count,
            "undecided_count": sr.undecided_count,
            "committed_count": sr.committed_count,
            "mempool_size": sr.mempool_size_after,
            "online_active_count": sr.online_active_count,
            "on_time_count": sr.on_time_count,
            "online_stake_share": round(sr.online_stake_share, 4),
            "on_time_stake_share": round(sr.on_time_stake_share, 4),
            "mean_decision_ms": round(sr.mean_decision_ms, 2) if not np.isnan(sr.mean_decision_ms) else None,
            "tx_attempts_cumulative": sr.tx_attempts_cumulative,
            "wrongly_accepted_invalid": sim._wrongly_accepted_invalid,
            "wrongly_rejected_valid": sim._wrongly_rejected_valid,
            "cumulative_missed_or_empty_rate": round(bad_slots / max(1, s_count), 4),
            "cumulative_wasted_space_rate": round(total_inv / max(1, total_tx), 4),
            "block_txs": bundle.block_txs[:40],  # cap payload size while retaining full explorer API
            "featured_timeline": bundle.featured_timeline,
            "validator_states": bundle.validator_states,
            "ledger_summary": bundle.ledger_summary,
        }

    def _record_closed_window_public_history(self, sim: SlotSimulatorV2) -> None:
        completed = sim.observer.completed_windows
        side = sim.policy
        for rec in completed:
            df = rec.df.sort_values("validator_id")
            snap = sim.trust_engine.current_snapshot()
            w_idx = rec.window_idx
            self._latest_window_metrics[side] = {
                "window": w_idx,
                "uptime": df["uptime"].to_numpy(),
                "latency_rel_mean": df["latency_rel_mean"].to_numpy(),
                "latency_rel_p95": df["latency_rel_p95"].to_numpy(),
                "approve_rate": df["approve_rate"].to_numpy(),
                "agree_accept": df["agree_accept"].to_numpy(),
                "agree_reject": df["agree_reject"].to_numpy(),
                "disagree_rate": df["disagree_rate"].to_numpy(),
                "bias_score_max": df["bias_score_max"].to_numpy(),
                "bias_n_flagged": df["bias_n_flagged"].to_numpy(),
                "peer_bias_max": rec.peer_bias_max,
                "hist_bias_max": rec.hist_bias_max,
            }
            if side == "traditional":
                continue
            previous = self._previous_trust
            weights, probabilities = self._selection_numbers(sim, snap)
            prior_weights, prior_probabilities = self._selection_numbers(sim, previous)
            inference = snap.trust_version > previous.trust_version
            learned = inference and sim.scorer_mode == "offline_ml"
            base = 1.0 - sim.config.warmup_prior_p_bad if not previous.trust_version else previous.smoothed_trust
            engine = sim.trust_engine
            alpha = engine.alpha if engine.use_recency else 1.0
            initialization = base - previous.effective_trust
            convergence = alpha * (previous.raw_trust - base)
            prediction = alpha * (snap.raw_trust - previous.raw_trust)
            residual = snap.effective_trust - previous.effective_trust - initialization - convergence - prediction
            self._previous_trust = snap
            for i in range(sim.public_table.n_validators):
                self._validator_trust_history[i].append(
                    {
                        "window": w_idx,
                        "trust_version": snap.trust_version,
                        "applied_from_slot": sim._slot_idx,
                        "previous_effective_trust": float(previous.effective_trust[i]),
                        "previous_p_bad": float(previous.p_bad[i]),
                        "previous_raw_trust": float(previous.raw_trust[i]),
                        "raw_trust": float(snap.raw_trust[i]),
                        "previous_smoothed_trust": float(previous.smoothed_trust[i]),
                        "smoothed_trust": float(snap.smoothed_trust[i]),
                        "inference": "model" if learned else "heuristic" if inference else "none",
                        "initialization_delta": float(initialization[i]) if inference else None,
                        "smoothing_delta": float(convergence[i]) if inference else None,
                        "prediction_delta": float(prediction[i]) if inference else None,
                        "floor_or_pinning_delta": float(residual[i]) if inference else None,
                        "previous_proposer_weight": float(prior_weights[i]),
                        "previous_selection_probability": float(prior_probabilities[i]),
                        "proposer_weight": float(weights[i]),
                        "selection_probability": float(probabilities[i]),
                        "p_bad": float(snap.p_bad[i]),
                        "effective_trust": float(snap.effective_trust[i]),
                        "is_prior": bool(snap.is_prior[i]),
                        "uptime": round(float(df["uptime"].iloc[i]), 4),
                        "bias_score_max": round(float(df["bias_score_max"].iloc[i]), 3),
                    }
                )
                if len(self._validator_trust_history[i]) > 60:
                    self._validator_trust_history[i].pop(0)
        completed.clear()

    @staticmethod
    def _adaptive_validator_state(sim, validator_id):
        if sim.payment_adaptive is None or sim.payment_adaptive.status is None:
            return None
        modes, observations = sim.payment_adaptive.status
        return {"source": str(modes[validator_id]), "on_time_attempts": int(observations[validator_id])}

    def _record_adaptive_history(self, event, payment_id):
        sim = self._tc_sim
        snap = sim.live_trust_snapshot()
        previous = self._previous_trust
        weights, probabilities = self._selection_numbers(sim, snap)
        prior_weights, prior_probabilities = self._selection_numbers(sim, previous)
        dropped = self._adaptive_history_ids[0] if len(self._adaptive_history_ids) == self._adaptive_history_ids.maxlen else None
        self._adaptive_history_ids.append(payment_id)
        for i, history in self._validator_trust_history.items():
            if dropped is not None:
                history[:] = [item for item in history if item.get("payment_id") != dropped]
            evidence = self._adaptive_validator_state(sim, i)
            history.append({
                "window": snap.completed_obs_window,
                "window_end_attempt": event["window_end_attempt"],
                "payment_id": payment_id,
                "trust_version": snap.trust_version,
                "applied_from_slot": event["applied_from_slot"],
                "previous_effective_trust": float(previous.effective_trust[i]),
                "previous_p_bad": float(previous.p_bad[i]),
                "previous_raw_trust": float(previous.raw_trust[i]),
                "raw_trust": float(snap.raw_trust[i]),
                "previous_smoothed_trust": float(previous.smoothed_trust[i]),
                "smoothed_trust": float(snap.smoothed_trust[i]),
                "inference": "model" if evidence["source"] == "model" else "none",
                "payment_inference": evidence,
                "initialization_delta": None,
                "smoothing_delta": None,
                "prediction_delta": None,
                "floor_or_pinning_delta": None,
                "previous_proposer_weight": float(prior_weights[i]),
                "previous_selection_probability": float(prior_probabilities[i]),
                "proposer_weight": float(weights[i]),
                "selection_probability": float(probabilities[i]),
                "p_bad": float(snap.p_bad[i]),
                "effective_trust": float(snap.effective_trust[i]),
                "is_prior": bool(snap.is_prior[i]),
                "uptime": None,
                "bias_score_max": None,
            })
            if len(history) > 60:
                history.pop(0)
        self._previous_trust = snap

    def _execute_one_paired_slot(self, capture_detail: bool = True) -> Optional[Dict[str, Any]]:
        with self._lock:
            if self._trad_sim is None or self._tc_sim is None:
                return None
            if self._trad_sim.is_finished() and self._tc_sim.is_finished():
                return None

            advancing = self._run_target is not None and self._run_target[0] in {"prepare", "trust"}
            automatic = self.lab_mode == "continuous" or advancing
            trad_b = self._trad_sim.step_slot(capture_detail=capture_detail, automatic=automatic)
            tc_b = self._tc_sim.step_slot(capture_detail=capture_detail, automatic=automatic)
            self._record_closed_window_public_history(self._trad_sim)
            self._record_closed_window_public_history(self._tc_sim)
            for payment_id, versions in self._payment_trust.items():
                if "resolved" not in versions and all(
                    self._payment_resolved(sim, payment_id) for sim in (self._trad_sim, self._tc_sim)
                ):
                    if self.lab_mode == "individual":
                        event = self._tc_sim.apply_payment_trust(payment_id)
                        if event is not None:
                            versions["inference"] = event
                            if "trust_version" in event:
                                self._record_adaptive_history(event, payment_id)
                    versions["resolved"] = self._tc_sim.trust_engine.trust_version
                    versions["attempts_at_resolution"] = self._tc_sim._total_attempts

            if not capture_detail:
                slot_num = max(self._trad_sim._slot_idx, self._tc_sim._slot_idx) - 1
                return {
                    "slot_idx": max(0, slot_num),
                    "is_warmup": self._tc_sim.trust_engine.current_snapshot().is_warmup,
                    "attempts": self._tc_sim._total_attempts,
                    "warmup_target": self.config.warmup_windows * self.config.window_size,
                    "trad_committed": self._trad_sim.ledger.committed_count,
                    "tc_committed": self._tc_sim.ledger.committed_count,
                }

            if trad_b is None and tc_b is None:
                return None

            previous = self._latest_bundle_payload or {}
            payload = {
                "traditional_finished": self._trad_sim.is_finished(),
                "trustchain_finished": self._tc_sim.is_finished(),
                "slot_idx": (tc_b or trad_b).slot_record.slot_idx,
                "simulated_time_ms": (tc_b or trad_b).slot_record.slot_start_ms,
                "is_warmup": self._tc_sim.trust_engine.current_snapshot().is_warmup,
                "traditional": self._format_side_bundle(trad_b, self._trad_sim) if trad_b else previous.get("traditional"),
                "trustchain": self._format_side_bundle(tc_b, self._tc_sim) if tc_b else previous.get("trustchain"),
            }
            self._latest_bundle_payload = payload
            self._slot_history.append(
                {
                    "slot_idx": payload["slot_idx"],
                    "simulated_time_ms": payload["simulated_time_ms"],
                    "trad_mempool": trad_b.slot_record.mempool_size_after if trad_b else 0,
                    "tc_mempool": tc_b.slot_record.mempool_size_after if tc_b else 0,
                    "trad_committed": self._trad_sim.ledger.committed_count,
                    "tc_committed": self._tc_sim.ledger.committed_count,
                    "trad_block_txs": trad_b.slot_record.block_tx_count if trad_b else 0,
                    "tc_block_txs": tc_b.slot_record.block_tx_count if tc_b else 0,
                    "trad_invalid": trad_b.slot_record.block_invalid_count if trad_b else 0,
                    "tc_invalid": tc_b.slot_record.block_invalid_count if tc_b else 0,
                    "tc_trust_version": tc_b.slot_record.trust_version if tc_b else 0,
                }
            )
            return payload

    def _worker_loop(self, my_session_id: str, stop: threading.Event, running: threading.Event) -> None:
        try:
            while not stop.is_set():
                running.wait()
                began = time.perf_counter()
                with self._lock:
                    if stop.is_set() or my_session_id != self.session_id:
                        return
                    if not running.is_set():
                        continue
                    auto_idle = self.lab_mode == "individual" or self._tc_sim._arrived_count >= self._tc_sim.total_requests
                    if self.lab_mode is not None and auto_idle and self._run_target is None and all(
                        sim.mempool.size() == 0 and not sim._manual_queue for sim in (self._trad_sim, self._tc_sim)
                    ):
                        self.pause()
                        continue
                    warmup = self._tc_sim.trust_engine.current_snapshot().is_warmup
                    self.status = "warmup" if warmup else "running"
                    # Sample real renderer frames during warm-up without capturing every fast slot.
                    capture_detail = not warmup or self._current_slot() % 5 == 0
                    payload = self._execute_one_paired_slot(capture_detail=capture_detail)
                    if payload is None:
                        self.status = "completed"
                        self._broadcast("simulation_completed", {"slot_idx": self._current_slot()}, my_session_id)
                        return
                    if capture_detail:
                        self._broadcast("slot_completed", payload, my_session_id)
                    elif not payload["is_warmup"]:
                        self._broadcast("warmup_progress", payload, my_session_id)
                    fast = self._run_target is not None
                    if fast and self._lab_target_reached():
                        kind, initial_version = self._run_target
                        if kind == "prepare":
                            if self._tc_sim.trust_engine.trust_version > initial_version:
                                self._prepared_at_slot = self._current_slot()
                            else:
                                self.error_message = "Scheduled traffic ended before the first learned trust update."
                        self.pause()
                    delay = 0 if warmup or fast else 0.85 / self.speed
                stop.wait(max(0, delay - (time.perf_counter() - began)))
        except Exception as exc:
            with self._lock:
                if not stop.is_set() and my_session_id == self.session_id:
                    self.status = "error"
                    self.error_message = "Simulation failed."
                    logger.error("Simulation failed (%s).", type(exc).__name__)
                    self._broadcast("error", {"message": self.error_message}, my_session_id)

    def start(self, scenario: Optional[str] = None, seed: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            if scenario is not None and scenario not in VALID_SCENARIO_IDS:
                raise ValueError(f"Unknown scenario: {scenario}")
            if scenario is not None or seed is not None:
                self._stop_worker()
                if scenario is not None:
                    self.scenario = scenario
                if seed is not None:
                    self.seed = int(seed)
                self.session_id = str(uuid.uuid4())
                self.seq = 0
                self._init_engines()
            elif self.status == "completed":
                if self.lab_mode is not None:
                    return self.control_state("This lab has reached its slot limit.")
                self._stop_worker()
                self.session_id = str(uuid.uuid4())
                self.seq = 0
                self._init_engines()

            if self._worker_thread is not None and self._worker_thread.is_alive():
                self._pause_event.set()
                self.status = "warmup" if (self._tc_sim and self._tc_sim.trust_engine.current_snapshot().is_warmup) else "running"
                self._broadcast("simulation_resumed", {"slot_idx": self._current_slot()}, self.session_id)
                return self.control_state("Simulation resumed")

            self.status = "starting"
            self._stop_event.clear()
            self._pause_event.set()
            my_id = self.session_id
            self._broadcast("session_initialized", {"scenario": self.scenario, "seed": self.seed}, my_id)
            t = threading.Thread(target=self._worker_loop, args=(my_id, self._stop_event, self._pause_event), daemon=True, name="trustchain-sim-worker")
            self._worker_thread = t
            t.start()
            return self.control_state("Simulation started")

    def pause(self) -> Dict[str, Any]:
        with self._lock:
            self._pause_event.clear()
            self._run_target = None
            if self.status in ("running", "warmup", "starting"):
                self.status = "paused"
            my_id = self.session_id
        self._broadcast("simulation_paused", {"slot_idx": self._current_slot()}, my_id)
        return self.control_state("Simulation paused")

    def resume(self) -> Dict[str, Any]:
        with self._lock:
            if self._worker_thread is None or not self._worker_thread.is_alive():
                return self.start()
            self._pause_event.set()
            self.status = "warmup" if (self._tc_sim and self._tc_sim.trust_engine.current_snapshot().is_warmup) else "running"
            my_id = self.session_id
        self._broadcast("simulation_resumed", {"slot_idx": self._current_slot()}, my_id)
        return self.control_state("Simulation resumed")

    def step_forward(self) -> Dict[str, Any]:
        with self._lock:
            self._pause_event.clear()
            self._run_target = None
            self.status = "stepping"
            my_id = self.session_id

            payload = self._execute_one_paired_slot(capture_detail=True)
            if payload is None:
                self.status = "completed"
                self._broadcast("simulation_completed", {"slot_idx": self._current_slot()}, my_id)
                return self.control_state("Simulation already completed")
            self.status = "paused"
            self._broadcast("slot_completed", payload, my_id)
            return self.control_state(f"Stepped slot {payload['slot_idx']}")

    def reset(self, scenario: Optional[str] = None, seed: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            if scenario is not None and scenario not in VALID_SCENARIO_IDS:
                raise ValueError(f"Unknown scenario: {scenario}")
            self._stop_worker()
            if scenario is not None:
                self.scenario = scenario
            if seed is not None:
                self.seed = int(seed)
            self.session_id = str(uuid.uuid4())
            self.seq = 0
            self.status = "ready"
            self._init_engines()
            my_id = self.session_id
        self._broadcast("simulation_reset", {"scenario": self.scenario, "seed": self.seed}, my_id)
        return self.control_state("Session reset")

    def set_speed(self, speed: float) -> Dict[str, Any]:
        with self._lock:
            self.speed = float(speed)
        return self.control_state(f"Speed set to {self.speed}x")

    def set_scenario(self, scenario: str, seed: Optional[int] = None) -> Dict[str, Any]:
        return self.reset(scenario=scenario, seed=seed)

    def _current_slot(self) -> int:
        return max((sim._slot_idx for sim in (self._trad_sim, self._tc_sim) if sim is not None), default=0)

    def control_state(self, message: str = "") -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "status": self.status,
            "scenario": self.scenario,
            "seed": self.seed,
            "speed": self.speed,
            "current_slot": self._current_slot(),
            "message": message,
        }

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "session_id": self.session_id,
                "seq": self.seq,
                "status": self.status,
                "scenario": self.scenario,
                "seed": self.seed,
                "speed": self.speed,
                "current_slot": self._current_slot(),
                "error_message": self.error_message,
                "model_available": self.scorer is not None,
                "latest_slot": self._latest_bundle_payload,
                "lab_mode": self.lab_mode,
                "slot_history": list(self._slot_history),
                "warmup_progress": {
                    "attempts": self._tc_sim._total_attempts if self._tc_sim else 0,
                    "target": self.config.warmup_windows * self.config.window_size,
                    "is_warmup": self._tc_sim.trust_engine.current_snapshot().is_warmup if self._tc_sim else True,
                    "trad_committed": self._trad_sim.ledger.committed_count if self._trad_sim else 0,
                    "tc_committed": self._tc_sim.ledger.committed_count if self._tc_sim else 0,
                },
            }

    def set_lab_mode(self, mode: str) -> Dict[str, Any]:
        with self._lock:
            if self.lab_mode is None:
                self.lab_mode = mode
                self.reset()
            else:
                if self.lab_mode != mode:
                    if any(
                        (payment.sender in self._manual_accounts or payment.receiver in self._manual_accounts)
                        and "resolved" not in self._payment_trust[payment_id]
                        for payment_id, payment in self._payments.items()
                    ):
                        raise ValueError("Resolve the pending manual-account payment before switching modes.")
                    self.pause()
                    if mode == "continuous":
                        self._tc_sim.use_canonical_trust()
                        self._previous_trust = self._tc_sim.live_trust_snapshot()
                self.lab_mode = mode
            return self.get_lab_state()

    def end_lab(self, session_id: str) -> Dict[str, Any]:
        with self._lock:
            if self.lab_mode is None or session_id != self.session_id:
                raise ValueError("The payment lab session changed.")
            self.lab_mode = None
            self.reset()
            return self.get_lab_state()

    def create_manual_account(self, session_id: str, key: str) -> int:
        with self._lock:
            if self.lab_mode != "individual" or session_id != self.session_id:
                raise ValueError("Start Individual Mode before creating a manual account.")
            if key in self._manual_account_keys:
                return self._manual_account_keys[key]
            if len(self._manual_accounts) >= MAX_MANUAL_ACCOUNTS:
                raise ValueError("This session has reached its manual-account limit.")
            if self.status in {"starting", "warmup", "running"}:
                raise ValueError("Pause the session before creating an account.")
            account_id = self.bank_config.n_companies + len(self._manual_accounts)
            for sim in (self._trad_sim, self._tc_sim):
                if sim.observer.c <= account_id:
                    sim.observer.reserve_account_columns(self.config.n_companies + MAX_MANUAL_ACCOUNTS)
            for sim in (self._trad_sim, self._tc_sim):
                sim.ledger.add_manual_account(account_id)
            self._manual_accounts.append(account_id)
            self._manual_account_keys[key] = account_id
            return account_id

    def submit_payment(self, session_id: str, key: str, sender: int, receiver: int, amount: int) -> int:
        with self._lock:
            if self.lab_mode is None or session_id != self.session_id:
                raise ValueError("Payment belongs to a different session.")
            existing = self._payment_keys.get(key)
            if existing is not None:
                request = self._payments[existing]
                if (request.sender, request.receiver, request.intended_amount_minor) != (sender, receiver, amount):
                    raise ValueError("This submission key already belongs to a different payment.")
                return existing
            if sender not in self._trad_sim.ledger.accounts or receiver not in self._trad_sim.ledger.accounts:
                raise ValueError("Select accounts in the current session.")
            if self.lab_mode != "individual" and (sender in self._manual_accounts or receiver in self._manual_accounts):
                raise ValueError("Manual-only accounts can send and receive in Individual Mode.")
            if sender == receiver:
                raise ValueError("Sender and receiver must differ.")
            if self.lab_mode == "individual" and any(
                not self._payment_resolved(sim, pending)
                for pending in self._payments
                for sim in (self._trad_sim, self._tc_sim)
            ):
                raise ValueError("Resolve the pending individual payment first.")
            if self._run_target is not None and self._run_target[0] in {"prepare", "trust"}:
                raise ValueError("Wait for the network advancement to finish before submitting a payment.")
            if len(self._payments) >= self.payment_limit:
                raise ValueError("This session has reached its 96-payment limit.")
            slot = self._current_slot()
            if self._tc_sim.max_slots is not None and slot + self.config.max_tx_age_slots + 1 >= self._tc_sim.max_slots:
                raise ValueError("This session is too close to its slot limit to admit a payment.")
            payment_id = self.next_payment_id()
            request = ExogenousRequest(
                req_id=payment_id, arrival_ms=slot * self.config.slot_duration_ms,
                request_day=0, sender=sender, receiver=receiver, intended_amount_minor=amount,
                fee_minor=self.bank_config.transfer_fee_minor, weight=self.bank_config.base_weight,
                fault_kind=CheckFailureReason.NONE,
            )
            self._trad_sim.queue_payment(request)
            self._tc_sim.queue_payment(request)
            self._payments[payment_id] = request
            self._payment_keys[key] = payment_id
            self._payment_trust[payment_id] = {
                "admitted": self._tc_sim.trust_engine.trust_version,
                "attempts_at_admission": self._tc_sim._total_attempts,
            }
            return payment_id

    payment_limit = 96

    def next_payment_id(self):
        return self.n_requests + len(self._payments)

    def payment_known(self, key):
        return key in self._payment_keys

    def payment_submission_id(self, key):
        return self._payment_keys.get(key)

    def payment_pending(self, payment_id):
        return payment_id in self._payments and not all(
            self._payment_resolved(sim, payment_id) for sim in (self._trad_sim, self._tc_sim)
        )

    def customer_payment_receipt(self, payment_id):
        return self.get_payment(payment_id, self.session_id)

    @staticmethod
    def _payment_resolved(sim, payment_id: int) -> bool:
        tx = sim.all_txs.get(payment_id)
        return tx is not None and tx.status in {
            TxStatus.COMMITTED, TxStatus.ACCEPTED, TxStatus.REJECTED, TxStatus.EXPIRED
        }

    def _lab_target_reached(self) -> bool:
        kind, value = self._run_target
        if kind in {"prepare", "trust"}:
            return (self._tc_sim.trust_engine.trust_version > value
                    or all(sim._arrived_count >= sim.total_requests and not sim.mempool.size()
                           and not sim._manual_queue for sim in (self._trad_sim, self._tc_sim)))
        return all(self._payment_resolved(sim, value) for sim in (self._trad_sim, self._tc_sim))

    def run_lab(self, session_id: str, target: str, payment_id: Optional[int]) -> Dict[str, Any]:
        with self._lock:
            if self.lab_mode is None or session_id != self.session_id:
                raise ValueError("The payment lab session changed.")
            if self._tc_sim.is_finished():
                raise ValueError("This lab has reached its slot limit.")
            value = payment_id
            if self._run_target is not None:
                kind, current_value = self._run_target
                if kind == target and (kind != "payment" or current_value == payment_id):
                    return self.get_lab_state()
                raise ValueError("Another lab run is in progress.")
            if target == "prepare":
                if self.lab_mode != "individual":
                    raise ValueError("Learned trust preparation runs in Individual Mode.")
                if any("resolved" not in version for version in self._payment_trust.values()):
                    raise ValueError("Resolve the pending individual payment before preparing learned trust.")
                if self.scorer is None:
                    raise ValueError("The trained model is required to prepare a learned trust state.")
                if self._tc_sim.trust_engine.trust_version:
                    return self.get_lab_state()
            if target in {"prepare", "trust"}:
                if target == "trust" and self.lab_mode == "individual":
                    if not self._tc_sim.trust_engine.trust_version:
                        raise ValueError("Prepare Individual Mode or enable Continuous Mode to reach a trust update.")
                    if any("resolved" not in version for version in self._payment_trust.values()):
                        raise ValueError("Resolve the pending individual payment first.")
                value = self._tc_sim.trust_engine.trust_version
            if target == "payment" and value not in self._payments:
                raise ValueError("Select a payment from this session.")
            self._run_target = (target, value)
            if self._lab_target_reached():
                self._run_target = None
                return self.get_lab_state()
            self.start()
            return self.get_lab_state()

    def get_lab_state(self) -> Dict[str, Any]:
        with self._lock:
            attempts = self._tc_sim._total_attempts
            version = self._tc_sim.trust_engine.trust_version
            window = self.config.window_size
            return {
                "session_id": self.session_id, "mode": self.lab_mode, "status": self.status,
                "manual_accounts": list(self._manual_accounts),
                "inference_schedule": {
                    "kind": "payment_adaptive" if self.lab_mode == "individual" and
                        self._tc_sim.payment_adaptive is not None else "fixed_non_overlapping",
                    "attempts_per_window": window,
                    "ewma_alpha": self.config.trust_ewma_alpha,
                    "effective_from": "next_slot",
                    "scorer": self._tc_sim.scorer_mode,
                    "minimum_validator_votes": self.config.min_votes_window,
                },
                "slot": self._current_slot(), "payment_ids": list(self._payments),
                "scenario": self.scenario, "seed": self.seed,
                "run_target": self._run_target[0] if self._run_target else None,
                "pending_individual_payment": self.lab_mode == "individual" and any(
                    "resolved" not in versions for versions in self._payment_trust.values()
                ),
                "prepared_at_slot": self._prepared_at_slot,
                "automatic_admitted": self._tc_sim._arrived_count,
                "scheduled_pending": {
                    sim.policy: sim.mempool.size() - sum(
                        sim.mempool.waiting_request(payment_id) is not None
                        or (payment_id in sim.all_txs and sim.all_txs[payment_id].status == TxStatus.UNDECIDED)
                        for payment_id in self._payments
                    ) for sim in (self._trad_sim, self._tc_sim)
                },
                "error_message": self.error_message if self.status == "error" or
                    (self.error_message and version == 0 and self._tc_sim._arrived_count >= self.n_requests) else None,
                "trust_version": version, "attempts": attempts,
                "attempts_to_next_update": window - attempts % window if version else
                    max(0, self.config.warmup_windows * window - attempts),
                "model_available": self._tc_sim.scorer is not None,
                "transfer_fee_minor": self.bank_config.transfer_fee_minor,
                "auto_remaining": self._tc_sim.total_requests - self._tc_sim._arrived_count,
            }

    def get_payment(self, payment_id: int, session_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            if session_id is not None and session_id != self.session_id:
                raise KeyError(payment_id)
            req = self._payments[payment_id]
            sides = {}
            for sim in (self._trad_sim, self._tc_sim):
                tx = sim.all_txs.get(payment_id)
                row = _tx_to_public_dict(tx, self.bank_config.money_scale) if tx else None
                sides[sim.policy] = {
                    "transaction": row,
                    "status": row["status"] if row else "waiting",
                    "resolved": self._payment_resolved(sim, payment_id),
                    "expiration_reason": (
                        "attempt_limit" if tx.attempt_count >= sim.config.max_tx_attempts else "age_limit"
                    ) if tx is not None and tx.status == TxStatus.EXPIRED else None,
                    "current_accounts": sim.payment_accounts(req),
                    "attempts": [x.summary for x in sim.payment_attempts[payment_id]],
                    "inclusion_delay_ms": None if tx is None or tx.first_included_slot is None else
                        tx.first_included_slot * sim.config.slot_duration_ms - req.arrival_ms,
                    "finality_ms": None if tx is None or tx.commit_ms is None else tx.commit_ms - req.arrival_ms,
                }
            return {
                "id": payment_id, "sender": req.sender, "receiver": req.receiver,
                "amount_minor": req.intended_amount_minor, "fee_minor": req.fee_minor,
                "arrival_ms": req.arrival_ms, "sides": sides,
                "trust_version_at_admission": self._payment_trust[payment_id]["admitted"],
                "trust_version_at_resolution": self._payment_trust[payment_id].get("resolved"),
                "payment_inference": self._payment_trust[payment_id].get("inference"),
                "network_attempts_since_admission": (
                    self._payment_trust[payment_id].get("attempts_at_resolution", self._tc_sim._total_attempts)
                    - self._payment_trust[payment_id]["attempts_at_admission"]
                ),
            }

    def get_lab_account(self, session_id: str, account_id: int, before=None, *, include_history=True) -> Dict[str, Any]:
        with self._lock:
            if self.lab_mode is None or session_id != self.session_id:
                raise KeyError(account_id)
            balances = {}
            for sim in (self._trad_sim, self._tc_sim):
                current = sim.ledger.accounts[account_id]
                balances[sim.policy] = {
                    "balance_minor": current.balance_minor,
                    "nonce": current.nonce,
                    "daily_spent_minor": current.daily_spent_minor,
                }
            history = []
            for payment_id, req in reversed(self._payments.items()) if include_history else ():
                if before is not None and payment_id >= before:
                    continue
                if account_id not in (req.sender, req.receiver):
                    continue
                statuses = {}
                for sim in (self._trad_sim, self._tc_sim):
                    tx = sim.all_txs.get(payment_id)
                    statuses[sim.policy] = tx.status.value if tx else "waiting"
                history.append({
                    "id": payment_id, "sender": req.sender, "receiver": req.receiver,
                    "amount_minor": req.intended_amount_minor, "statuses": statuses,
                })
            return {"account_id": account_id, "balances": balances, "payments": history}

    def get_payment_votes(self, payment_id: int, system: str, attempt: int, offset: int,
                          session_id: Optional[str] = None) -> Dict[str, Any]:
        with self._lock:
            if session_id is not None and session_id != self.session_id:
                raise KeyError(payment_id)
            sim = self._tc_sim if system == "trustchain" else self._trad_sim
            attempts = sim.payment_attempts[payment_id]
            if attempt >= len(attempts):
                raise KeyError(attempt)
            return {"total": sim.public_table.n_validators,
                    "items": attempts[attempt].validator_page(sim.public_table, offset, 50)}

    def _selection_numbers(self, sim, snap):
        slot = sim._slot_idx
        window = slot * sim.config.txs_per_slot_equiv // sim.config.window_size
        active = sim.public_table.join_window <= window
        weights, probabilities = compute_proposer_weights(sim.public_table, snap.effective_trust, active, sim.policy)
        if sim.selection_mode == "argmax":
            probabilities.fill(0)
            probabilities[np.argmax(weights)] = 1.0
        return weights, probabilities

    def get_validators(
        self,
        system: str = "trustchain",
        search: str = "",
        region: Optional[int] = None,
        sort_by: str = "proposer_weight",
        descending: bool = True,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        with self._lock:
            sim = self._tc_sim if system == "trustchain" else self._trad_sim
            if sim is None:
                return {"total": 0, "items": []}
            pub = sim.public_table
            snap = sim.live_trust_snapshot()
            wm = self._latest_window_metrics.get(system, {})
            eff = np.ones(pub.n_validators) if system == "traditional" else snap.effective_trust
            weights, probs = self._selection_numbers(sim, snap)

            rows = []
            q = search.strip().lower()
            for i in range(pub.n_validators):
                vid = int(pub.validator_id[i])
                reg_id = int(pub.region[i])
                if region is not None and reg_id != region:
                    continue
                label = f"Validator {vid:03d}"
                if q and (q not in str(vid) and q not in label.lower()):
                    continue
                rows.append(
                    {
                        "validator_id": vid,
                        "label": label,
                        "region": reg_id,
                        "join_window": int(pub.join_window[i]),
                        "raw_stake": round(float(pub.stake[i]), 2),
                        "p_bad": round(float(snap.p_bad[i]), 4) if system == "trustchain" else None,
                        "effective_trust": round(float(eff[i]), 4),
                        "proposer_weight": round(float(weights[i]), 2),
                        "selection_probability": float(probs[i]),
                        "is_prior": True if system == "traditional" else bool(snap.is_prior[i]),
                        "observed_uptime": round(float(wm["uptime"][i]), 4) if "uptime" in wm else None,
                        "observed_latency_rel": round(float(wm["latency_rel_mean"][i]), 3) if "latency_rel_mean" in wm else None,
                        "observed_disagree_rate": round(float(wm["disagree_rate"][i]), 4) if "disagree_rate" in wm else None,
                        "observed_bias_score_max": round(float(wm["bias_score_max"][i]), 2) if "bias_score_max" in wm else None,
                        "observed_bias_n_flagged": int(wm["bias_n_flagged"][i]) if "bias_n_flagged" in wm else 0,
                    }
                )

            reverse = descending
            if rows and sort_by in rows[0]:
                rows.sort(key=lambda r: (r[sort_by] is None, r[sort_by] or 0), reverse=reverse)
            total = len(rows)
            start = max(0, (page - 1) * page_size)
            return {
                "system": system,
                "total": total,
                "page": page,
                "page_size": page_size,
                "observation_window": wm.get("window"),
                "trust_version": snap.trust_version,
                "items": rows[start : start + page_size],
            }

    def get_validator_detail(self, validator_id: int, system: str = "trustchain") -> Dict[str, Any]:
        with self._lock:
            sim = self._tc_sim if system == "trustchain" else self._trad_sim
            if sim is None or not (0 <= validator_id < sim.public_table.n_validators):
                raise KeyError(f"Validator {validator_id} not found")
            i = validator_id
            pub = sim.public_table
            snap = sim.live_trust_snapshot()
            eff = 1.0 if system == "traditional" else float(snap.effective_trust[i])
            weights, probs = self._selection_numbers(sim, snap)
            prob = float(probs[i])
            wm = self._latest_window_metrics.get(system, {})
            factors = {}
            for k in (
                "uptime",
                "latency_rel_mean",
                "latency_rel_p95",
                "approve_rate",
                "agree_accept",
                "agree_reject",
                "disagree_rate",
                "bias_score_max",
                "bias_n_flagged",
                "peer_bias_max",
                "hist_bias_max",
            ):
                if k in wm:
                    val = wm[k][i]
                    factors[k] = int(val) if k == "bias_n_flagged" else round(float(val), 4)
            return {
                "validator_id": validator_id,
                "label": f"Validator {validator_id:03d}",
                "system": system,
                "region": int(pub.region[i]),
                "join_window": int(pub.join_window[i]),
                "raw_stake": round(float(pub.stake[i]), 2),
                "p_bad": float(snap.p_bad[i]) if system == "trustchain" else None,
                "raw_trust": float(snap.raw_trust[i]) if system == "trustchain" else 1.0,
                "smoothed_trust": float(snap.smoothed_trust[i]) if system == "trustchain" else 1.0,
                "effective_trust": eff,
                "proposer_weight": float(weights[i]),
                "selection_probability": prob,
                "is_prior": True if system == "traditional" else bool(snap.is_prior[i]),
                "latest_factors": factors,
                "observation_window": wm.get("window"),
                "trust_version": snap.trust_version,
                "payment_inference": self._adaptive_validator_state(sim, i),
                "trust_history": self._validator_trust_history.get(validator_id, [])[-60:] if system == "trustchain" else [],
            }

    def get_transactions(
        self,
        system: str = "trustchain",
        status_filter: str = "all",
        search: str = "",
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        with self._lock:
            sim = self._tc_sim if system == "trustchain" else self._trad_sim
            if sim is None:
                return {"total": 0, "items": [], "ledger_summary": {}}
            q = search.strip()
            overlay = sim.ledger.create_overlay() if status_filter in ("all", "waiting") else None

            matched: List[Any] = []
            # Unmaterialized waiting requests (newest first)
            if status_filter in ("all", "waiting"):
                for req in reversed(list(sim.mempool._waiting_requests.values())):
                    if q and (q not in str(req.req_id) and q not in f"{req.sender:03d}" and q not in f"{req.receiver:03d}"):
                        continue
                    matched.append(("req", req))

            # Included / committed / rejected / undecided / expired transactions (newest first)
            if status_filter != "waiting":
                for tx in reversed(list(sim.all_txs.values())):
                    if status_filter != "all" and tx.status.value != status_filter:
                        continue
                    if q and (q not in str(tx.tx_id) and q not in f"{tx.sender:03d}" and q not in f"{tx.receiver:03d}"):
                        continue
                    matched.append(("tx", tx))

            total = len(matched)
            start = max(0, (page - 1) * page_size)
            page_slice = matched[start : start + page_size]
            items: List[Dict[str, Any]] = []
            for kind, obj in page_slice:
                if kind == "tx":
                    items.append(_tx_to_public_dict(obj, self.bank_config.money_scale))
                else:
                    wtx = sim.mempool.preview_candidate(obj, overlay, sim.ledger)
                    wtx.status = TxStatus.WAITING
                    wtx.consensus_outcome = None
                    items.append(_tx_to_public_dict(wtx, self.bank_config.money_scale))

            cons_ok, _ = sim.ledger.verify_conservation()
            return {
                "system": system,
                "total": total,
                "page": page,
                "page_size": page_size,
                "items": items,
                "ledger_summary": {
                    "current_day": sim.ledger.current_day,
                    "committed_count": sim.ledger.committed_count,
                    "rejected_count": sim.mempool.rejected_count,
                    "expired_count": sim.mempool.expired_count,
                    "mempool_size": sim.mempool.size(),
                    "fees_collected": round(sim.ledger.total_fees_collected_minor / self.bank_config.money_scale, 2),
                    "income_issued": round(sim.ledger.total_income_issued_minor / self.bank_config.money_scale, 2),
                    "conservation_ok": cons_ok,
                },
            }

    def get_transaction_detail(self, tx_id: int, system: str = "trustchain") -> Dict[str, Any]:
        with self._lock:
            sim = self._tc_sim if system == "trustchain" else self._trad_sim
            if sim is None:
                raise KeyError(f"Transaction {tx_id} not found")
            tx = sim.all_txs.get(tx_id)
            if tx is None:
                tx = sim.mempool.preview_waiting_request(tx_id, sim.ledger)
            if tx is None:
                raise KeyError(f"Transaction {tx_id} not found")
            d = _tx_to_public_dict(tx, self.bank_config.money_scale)
            sender_acc = sim.ledger.accounts[tx.sender]
            recv_acc = sim.ledger.accounts[tx.receiver]
            d["sender_current_balance"] = round(sender_acc.balance_minor / self.bank_config.money_scale, 2)
            d["sender_current_nonce"] = sender_acc.nonce
            d["receiver_current_balance"] = round(recv_acc.balance_minor / self.bank_config.money_scale, 2)
            return d
