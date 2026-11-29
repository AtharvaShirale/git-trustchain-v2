"""Thread-safe paired simulation session manager for FastAPI + WebSocket streaming."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import asdict, replace
import json
import logging
import threading
import time
import uuid
from typing import Any, Deque, Dict, List, Optional, Set
import numpy as np

from trustchain.config import BankConfig, V2Config
from trustchain.bank import ExogenousDemandGenerator, V2Transaction
from trustchain.bank.models import TxStatus
from trustchain.ml import OfflineTrustScorer
from trustchain.simulation import LiveSlotBundle, SlotSimulatorV2
from trustchain.trust import SelectionMode
from trustchain.validators import (
    PublicValidatorTable,
    ValidatorWorldRegistry,
    apply_scenario_overrides,
    load_public_validators,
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

    def __init__(self, n_requests: int = 40_000):
        self.config = V2Config()
        self.bank_config = BankConfig()
        self.n_requests = int(n_requests)

        self._lock = threading.RLock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._clients: Set[Any] = set()

        # Load immutable base assets once
        self._base_registry: ValidatorWorldRegistry = load_world_registry(config=self.config)
        self._public_table: PublicValidatorTable = load_public_validators(config=self.config)
        self.scorer: Optional[OfflineTrustScorer] = None
        self.model_error: Optional[str] = None
        self._load_scorer()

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
        self._step_lock = threading.Lock()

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

    def register_ws(self, ws: Any) -> None:
        with self._lock:
            self._clients.add(ws)

    def unregister_ws(self, ws: Any) -> None:
        with self._lock:
            self._clients.discard(ws)

    def _broadcast(self, event_type: str, payload: Dict[str, Any], session_id: str) -> None:
        with self._lock:
            if session_id != self.session_id:
                return
            self.seq += 1
            msg = {
                "type": event_type,
                "schema_version": self.config.schema_version,
                "session_id": session_id,
                "seq": self.seq,
                **payload,
            }
            clients = list(self._clients)
            loop = self._loop

        if not clients or loop is None or loop.is_closed():
            return

        raw = json.dumps(msg)

        async def _send_all() -> None:
            stale = []
            for client in clients:
                try:
                    await client.send_text(raw)
                except Exception:
                    stale.append(client)
            if stale:
                with self._lock:
                    for c in stale:
                        self._clients.discard(c)

        asyncio.run_coroutine_threadsafe(_send_all(), loop)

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
        )
        self._slot_history.clear()
        self._latest_bundle_payload = None
        self._validator_trust_history = {i: [] for i in range(pub.n_validators)}
        self._latest_window_metrics = {}
        self._recorded_window_count = 0
        self.error_message = None if self.scorer is not None else self.model_error

    def _stop_worker(self) -> None:
        self._stop_event.set()
        self._pause_event.set()
        t = self._worker_thread
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.5)
        self._worker_thread = None

    def _format_side_bundle(self, bundle: LiveSlotBundle, sim: SlotSimulatorV2) -> Dict[str, Any]:
        sr = bundle.slot_record
        snap = bundle.trust_snapshot
        sel = bundle.selection
        s_count = len(sim.slot_records)
        bad_slots = sum(1 for r in sim.slot_records if r.proposer_status in ("missed_offline", "empty_always_no"))
        total_tx = sum(r.block_tx_count for r in sim.slot_records)
        total_inv = sum(r.block_invalid_count for r in sim.slot_records)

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
            "proposer_probability": round(sr.proposer_prob, 6),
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
        if sim.policy != "trustchain":
            return
        completed = sim.observer.completed_windows
        while self._recorded_window_count < len(completed):
            rec = completed[self._recorded_window_count]
            self._recorded_window_count += 1
            df = rec.df.sort_values("validator_id")
            snap = sim.trust_engine.current_snapshot()
            w_idx = rec.window_idx
            self._latest_window_metrics = {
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
            for i in range(sim.public_table.n_validators):
                self._validator_trust_history[i].append(
                    {
                        "window": w_idx,
                        "p_bad": round(float(snap.p_bad[i]), 4),
                        "effective_trust": round(float(snap.effective_trust[i]), 4),
                        "is_prior": bool(snap.is_prior[i]),
                        "uptime": round(float(df["uptime"].iloc[i]), 4),
                        "bias_score_max": round(float(df["bias_score_max"].iloc[i]), 3),
                    }
                )

    def _execute_one_paired_slot(self, capture_detail: bool = True) -> Optional[Dict[str, Any]]:
        with self._step_lock:
            if self._trad_sim is None or self._tc_sim is None:
                return None
            if self._trad_sim.is_finished() and self._tc_sim.is_finished():
                return None

            trad_b = self._trad_sim.step_slot(capture_detail=capture_detail)
            tc_b = self._tc_sim.step_slot(capture_detail=capture_detail)
            self._record_closed_window_public_history(self._tc_sim)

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

            payload = {
                "slot_idx": (tc_b or trad_b).slot_record.slot_idx,
                "simulated_time_ms": (tc_b or trad_b).slot_record.slot_start_ms,
                "is_warmup": self._tc_sim.trust_engine.current_snapshot().is_warmup,
                "traditional": self._format_side_bundle(trad_b, self._trad_sim) if trad_b else None,
                "trustchain": self._format_side_bundle(tc_b, self._tc_sim) if tc_b else None,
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

    def _worker_loop(self, my_session_id: str) -> None:
        try:
            # Phase 1: Genuine accelerated warm-up through windows 0..11
            while not self._stop_event.is_set():
                self._pause_event.wait()
                if self._stop_event.is_set():
                    break
                with self._lock:
                    if my_session_id != self.session_id or self._tc_sim is None:
                        return
                    is_wu = self._tc_sim.trust_engine.current_snapshot().is_warmup

                if not is_wu:
                    break

                with self._lock:
                    self.status = "warmup"
                # Run warm-up slot genuinely without generating heavy per-tx visualization payloads every slot
                prog = self._execute_one_paired_slot(capture_detail=False)
                if prog is None:
                    break
                if prog["slot_idx"] % 5 == 0 or not prog["is_warmup"]:
                    self._broadcast("warmup_progress", prog, my_session_id)

            if self._stop_event.is_set():
                return

            # Transition cleanly into post-warmup paired execution
            with self._lock:
                if my_session_id != self.session_id:
                    return
                self.status = "running"

            while not self._stop_event.is_set():
                self._pause_event.wait()
                if self._stop_event.is_set():
                    break

                t_slot_start = time.perf_counter()
                payload = self._execute_one_paired_slot(capture_detail=True)
                if payload is None:
                    with self._lock:
                        if my_session_id == self.session_id:
                            self.status = "completed"
                    self._broadcast(
                        "simulation_completed",
                        {"slot_idx": self._tc_sim._slot_idx if self._tc_sim else 0},
                        my_session_id,
                    )
                    return

                self._broadcast("slot_completed", payload, my_session_id)

                # Presentation pacing (never alters simulation timestamps or RNG)
                with self._lock:
                    spd = max(0.25, self.speed)
                target_delay = 0.85 / spd
                elapsed = time.perf_counter() - t_slot_start
                remain = target_delay - elapsed
                if remain > 0:
                    # Wait interruptibly so pause/reset responds immediately
                    self._stop_event.wait(timeout=remain)

        except Exception as exc:
            with self._lock:
                if my_session_id == self.session_id:
                    self.status = "error"
                    self.error_message = str(exc)
            self._broadcast("error", {"message": str(exc)}, my_session_id)

    def start(self, scenario: Optional[str] = None, seed: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            if scenario is not None or seed is not None:
                self._stop_worker()
                if scenario is not None:
                    if scenario not in VALID_SCENARIO_IDS:
                        raise ValueError(f"Unknown scenario: {scenario}")
                    self.scenario = scenario
                if seed is not None:
                    self.seed = int(seed)
                self.session_id = str(uuid.uuid4())
                self.seq = 0
                self._init_engines()
            elif self.status == "completed":
                self._stop_worker()
                self.session_id = str(uuid.uuid4())
                self.seq = 0
                self._init_engines()

            if self._worker_thread is not None and self._worker_thread.is_alive():
                self._pause_event.set()
                self.status = "warmup" if (self._tc_sim and self._tc_sim.trust_engine.current_snapshot().is_warmup) else "running"
                return self.control_state("Simulation resumed")

            self.status = "starting"
            self._stop_event.clear()
            self._pause_event.set()
            my_id = self.session_id
            self._broadcast("session_initialized", {"scenario": self.scenario, "seed": self.seed}, my_id)
            t = threading.Thread(target=self._worker_loop, args=(my_id,), daemon=True, name="trustchain-sim-worker")
            self._worker_thread = t
            t.start()
            return self.control_state("Simulation started")

    def pause(self) -> Dict[str, Any]:
        with self._lock:
            self._pause_event.clear()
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
            self.status = "stepping"
            my_id = self.session_id

        payload = self._execute_one_paired_slot(capture_detail=True)
        with self._lock:
            if payload is None:
                self.status = "completed"
                self._broadcast("simulation_completed", {"slot_idx": self._current_slot()}, my_id)
                return self.control_state("Simulation already completed")
            self.status = "paused"

        self._broadcast("slot_completed", payload, my_id)
        return self.control_state(f"Stepped slot {payload['slot_idx']}")

    def reset(self, scenario: Optional[str] = None, seed: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            self._stop_worker()
            if scenario is not None:
                if scenario not in VALID_SCENARIO_IDS:
                    raise ValueError(f"Unknown scenario: {scenario}")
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
        return self._tc_sim._slot_idx if self._tc_sim is not None else 0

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
                "slot_history": list(self._slot_history),
                "warmup_progress": {
                    "attempts": self._tc_sim._total_attempts if self._tc_sim else 0,
                    "target": self.config.warmup_windows * self.config.window_size,
                    "is_warmup": self._tc_sim.trust_engine.current_snapshot().is_warmup if self._tc_sim else True,
                },
            }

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
            snap = sim.trust_engine.current_snapshot()
            wm = self._latest_window_metrics
            eff = np.ones(pub.n_validators) if system == "traditional" else snap.effective_trust
            weights = pub.stake * eff
            probs = weights / float(np.sum(weights))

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
                        "selection_probability": round(float(probs[i]), 6),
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
                "items": rows[start : start + page_size],
            }

    def get_validator_detail(self, validator_id: int, system: str = "trustchain") -> Dict[str, Any]:
        with self._lock:
            sim = self._tc_sim if system == "trustchain" else self._trad_sim
            if sim is None or not (0 <= validator_id < sim.public_table.n_validators):
                raise KeyError(f"Validator {validator_id} not found")
            i = validator_id
            pub = sim.public_table
            snap = sim.trust_engine.current_snapshot()
            eff = 1.0 if system == "traditional" else float(snap.effective_trust[i])
            weights = pub.stake * (np.ones(pub.n_validators) if system == "traditional" else snap.effective_trust)
            prob = float(weights[i] / np.sum(weights))
            wm = self._latest_window_metrics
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
                "p_bad": round(float(snap.p_bad[i]), 4) if system == "trustchain" else None,
                "raw_trust": round(float(snap.raw_trust[i]), 4) if system == "trustchain" else 1.0,
                "smoothed_trust": round(float(snap.smoothed_trust[i]), 4) if system == "trustchain" else 1.0,
                "effective_trust": round(eff, 4),
                "proposer_weight": round(float(pub.stake[i] * eff), 2),
                "selection_probability": round(prob, 6),
                "is_prior": True if system == "traditional" else bool(snap.is_prior[i]),
                "latest_factors": factors,
                "trust_history": self._validator_trust_history.get(validator_id, [])[-60:],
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
