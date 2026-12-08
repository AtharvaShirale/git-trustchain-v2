"""Recover a protected network by replaying only validated engine commands."""
import hashlib
import json
import logging
import secrets
from time import monotonic

import joblib
import numpy as np
import sklearn

from backend import banking_checkpoint
from backend.banking_store import BankingUnavailable, RejectedOperation
from backend.demo_bank import _customer_receipt
from backend.session_manager import SimulationSessionManager, _tx_to_public_dict


CHECKPOINT_INTERVAL = 48
logger = logging.getLogger(__name__)


class DurableBanking(SimulationSessionManager):
    def __init__(self, journal, assets, *, n_requests=40_000, progress=None):
        self.journal = journal
        self.usable = False
        self.restoring = True
        self.owners = {}
        self.customer_sessions = {}
        self._checkpoint_revision = None
        report = progress or (lambda _message: None)
        stage = "loading the engine"
        try:
            if assets[1] is None:
                raise BankingUnavailable("The approved trained model is required for protected Banking.")
            super().__init__(n_requests, adaptive_payments=True, assets=assets, lab_mode="individual")
            fingerprint = joblib.hash((1, self.config, self.bank_config, self.n_requests, self._base_registry,
                                       self.scorer.bundle if self.scorer else None, sklearn.__version__))
            stage = "reading the database journal"
            report("Reading the saved Banking journal.")
            self.session_id, self.revision, rows, *saved = journal.load(fingerprint)
            checkpoint = saved[0] if saved else None
            if checkpoint is not None:
                stage = "restoring the checkpoint"
                report("Restoring the saved Banking checkpoint.")
                revision, version, payload, checksum, expected = checkpoint
                if version != banking_checkpoint.VERSION or hashlib.sha256(payload).hexdigest() != checksum:
                    raise BankingUnavailable("The Banking checkpoint failed its format or checksum validation.")
                self._enable_continuation(revision)
                banking_checkpoint.restore(self, payload)
                if self.digest() != expected:
                    raise BankingUnavailable("The Banking checkpoint did not restore its recorded state.")
            stage = "replaying the journal"
            for i, (command, expected) in enumerate(rows):
                if i % 10 == 0:
                    report(f"Replaying Banking records ({i} of {len(rows)} verified).")
                self.replay(command)
                if self.digest() != expected:
                    raise BankingUnavailable("Saved engine history did not reproduce its recorded state.")
            self.status = "paused" if self.revision else "ready"
            self.last_finance = self.finance()
            if saved and checkpoint is None:
                stage = "publishing the first checkpoint"
                report("Saving the first Banking checkpoint.")
                self._enable_continuation(self.revision)
                self._save_checkpoint(migrate=True)
            elif checkpoint and self.revision - self._checkpoint_revision >= CHECKPOINT_INTERVAL:
                stage = "publishing the recovered checkpoint"
                self._save_checkpoint()
            self.usable = True
        except Exception as exc:
            logger.warning("Banking recovery stopped while %s (%s, SQLSTATE %s).",
                           stage, type(exc).__name__, getattr(exc, "sqlstate", None))
            journal.close()
            raise BankingUnavailable("The saved Banking network could not be opened safely.") from None
        finally:
            self.restoring = False

    def _enable_continuation(self, revision):
        self._checkpoint_revision = revision
        self._next_payment_id = super().next_payment_id()
        for sim in (self._trad_sim, self._tc_sim):
            sim.max_slots = None
            sim.keep_slot_records = False
            sim.slot_records.clear()

    def next_payment_id(self):
        return super().next_payment_id() if self._checkpoint_revision is None else self._next_payment_id

    def _save_checkpoint(self, *, migrate=False):
        def key_row(key, payment_id):
            req = self._payments[payment_id]
            return key, payment_id, req.sender, req.receiver, req.intended_amount_minor

        keys = [key_row(key, pid) for key, pid in self._payment_keys.items()] if migrate else []
        finalized = {pid for pid, meta in self._payment_trust.items() if "resolved" in meta}
        receipts = []
        for pid in finalized:
            detail = super().get_payment(pid, self.session_id)
            votes = banking_checkpoint.encode_votes({
                sim.policy: sim.payment_attempts[pid] for sim in (self._trad_sim, self._tc_sim)
            })
            receipts.append((pid, detail, votes))
        self._payment_keys = {key: pid for key, pid in self._payment_keys.items() if pid not in finalized}
        for pid in finalized:
            del self._payments[pid]
            del self._payment_trust[pid]
        transactions = {}
        for sim in (self._trad_sim, self._tc_sim):
            journaled = [tx_id for tx_id in sim.all_txs if tx_id not in sim.mempool._unsettled and tx_id not in self._payments]
            archived = [sim.all_txs.pop(tx_id) for tx_id in journaled]
            transactions[sim.policy] = map(self._archive_transaction, archived)
            sim.ledger.committed_tx_ids.difference_update(journaled)
            for pid in finalized:
                del sim.payment_attempts[pid]
        payload = banking_checkpoint.encode(self)
        self.journal.save_checkpoint(self.session_id, self.revision, banking_checkpoint.VERSION, payload,
                                     self.digest(), keys, receipts, transactions)
        self._checkpoint_revision = self.revision

    def _archive_transaction(self, tx):
        return _tx_to_public_dict(tx, self.bank_config.money_scale)

    def finance(self):
        return {sim.policy: {
            "totals": [sim.ledger.initial_supply_minor, sim.ledger.total_fees_collected_minor,
                       sim.ledger.total_income_issued_minor, sim.ledger.total_committed_volume_minor,
                       sim.ledger.committed_count],
            "accounts": [[i, a.balance_minor, a.nonce, a.daily_spent_minor] for i, a in sim.ledger.accounts.items()],
        } for sim in (self._trad_sim, self._tc_sim)}

    def digest(self, finance=None):
        data = [
            self.lab_mode, finance if finance is not None else self.finance(),
            [[sim._slot_idx, sim._total_attempts, sim._arrived_count] for sim in (self._trad_sim, self._tc_sim)],
            self._payment_keys, self._payment_trust, self._manual_account_keys, self.owners,
        ]
        tc = self._tc_sim
        snap = tc.live_trust_snapshot()
        result = hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode())
        result.update(str(snap.trust_version).encode())
        for values in (snap.p_bad, snap.smoothed_trust, snap.effective_trust):
            result.update(np.round(values, 12).astype("<f8").tobytes())
        for sim in (self._trad_sim, tc):
            result.update(json.dumps([
                [key, sim.all_txs[key].status.value if key in sim.all_txs else "queued",
                 [attempt.summary for attempt in sim.payment_attempts[key]]]
                for key in self._payments
            ], sort_keys=True, allow_nan=False).encode())
        return result.hexdigest()

    def replay(self, entry):
        name, *args, observed = entry
        if name == "create":
            super().create_manual_account(self.session_id, *args)
        elif name == "payment":
            super().submit_payment(self.session_id, *args)
        elif name == "payment_v2":
            key, sender, receiver, amount, saved_id = args
            payment_id = super().submit_payment(self.session_id, key, sender, receiver, amount)
            if payment_id != saved_id:
                raise BankingUnavailable("The saved payment ID does not match the allocator.")
            self._next_payment_id = payment_id + 1
        elif name == "owner":
            account_id, record = args
            self.owners[account_id] = record
        elif name == "mode":
            super().set_lab_mode(*args)
        elif name == "slot":
            advancing, detail = args
            self._run_target = ("trust", 0) if advancing else None
            prior_trust = self._tc_sim.trust_engine.trust_version
            base = self._tc_sim.apply_payment_trust
            failures = set(observed["failures"])
            if failures:
                self._tc_sim.apply_payment_trust = lambda pid: (
                    {"status": "unavailable"} if pid in failures else base(pid)
                )
            try:
                super()._execute_one_paired_slot(capture_detail=detail)
            finally:
                self._tc_sim.apply_payment_trust = base
                self._run_target = None
            if "prepared_at_slot" in observed:
                self._prepared_at_slot = observed["prepared_at_slot"]
            elif advancing and self.lab_mode == "individual" and not prior_trust and self._tc_sim.trust_engine.trust_version:
                self._prepared_at_slot = self._current_slot()
        else:
            raise BankingUnavailable("Saved engine command is unsupported.")

    def durable(self, command, action, observed=lambda: None):
        with self._lock:
            if not self.usable:
                raise BankingUnavailable("Reopen the saved Banking network before continuing.")
            finance = None
            def record():
                nonlocal finance
                try:
                    result = action()
                except ValueError as exc:
                    raise RejectedOperation(str(exc)) from None
                finance = self.finance()
                return result, self.digest(finance), observed(), finance if finance != self.last_finance or self.revision == 0 else None
            try:
                result = self.journal.commit(self.session_id, self.revision, command, record)
            except BankingUnavailable:
                self.usable = False
                self._stop_worker()
                raise
            self.revision += 1
            self.last_finance = finance
            if self._checkpoint_revision is not None and self.revision - self._checkpoint_revision >= CHECKPOINT_INTERVAL:
                try:
                    self._save_checkpoint()
                except Exception:
                    self.usable = False
                    self._stop_worker()
                    raise BankingUnavailable("A Banking checkpoint could not be confirmed. Reopen the saved network.") from None
            return result

    def attest(self):
        with self._lock:
            if not self.usable:
                raise BankingUnavailable("Reopen the saved Banking network before continuing.")
            try:
                current = self.journal.current(self.session_id, self.revision)
            except Exception:
                raise BankingUnavailable("Banking database is temporarily unavailable.") from None
            if not current:
                self.usable = False
                self._stop_worker()
                raise BankingUnavailable("The protected network changed. Sign in to restore it.")

    def dispose(self):
        super().dispose()
        self.customer_sessions.clear()
        self.journal.close()

    def reset(self, *args, **kwargs):
        if not self.restoring:
            raise ValueError("Protected Banking cannot be reset from Simulation. Suspend it to release resources.")
        return super().reset(*args, **kwargs)

    def end_lab(self, session_id):
        raise ValueError("Suspend the protected Banking network from Banking.")

    def start(self, scenario=None, seed=None):
        if scenario is not None or seed is not None:
            raise ValueError("The protected Banking network keeps its original scenario and seed.")
        if not self.usable:
            raise BankingUnavailable("Reopen the saved Banking network before continuing.")
        return super().start()

    def set_lab_mode(self, mode):
        with self._lock:
            if self.lab_mode == mode:
                return self.get_lab_state()
            return self.durable(["mode", mode], lambda: super(DurableBanking, self).set_lab_mode(mode))

    def create_manual_account(self, session_id, key):
        with self._lock:
            action = lambda: super(DurableBanking, self).create_manual_account(session_id, key)
            if key in self._manual_account_keys:
                return action()
            return self.durable(["create", key], action)

    def submit_payment(self, session_id, key, sender, receiver, amount):
        with self._lock:
            if not self.usable:
                raise BankingUnavailable("Reopen the saved Banking network before continuing.")
            if self.lab_mode is None or session_id != self.session_id:
                raise ValueError("Payment belongs to a different session.")
            continuing = self._checkpoint_revision is not None
            if key in self._payment_keys:
                return super().submit_payment(session_id, key, sender, receiver, amount)
            if continuing:
                match = self._lookup_key(key)
                if match is not None:
                    payment_id, saved_sender, saved_receiver, saved_amount = match
                    if (saved_sender, saved_receiver, saved_amount) != (sender, receiver, amount):
                        raise ValueError("This submission key already belongs to a different payment.")
                    return payment_id

            def submit():
                payment_id = super(DurableBanking, self).submit_payment(session_id, key, sender, receiver, amount)
                if continuing:
                    self._next_payment_id = payment_id + 1
                return payment_id

            command = ["payment", key, sender, receiver, amount]
            if continuing:
                command = ["payment_v2", key, sender, receiver, amount, self._next_payment_id]
            return self.durable(command, submit)

    def _lookup_key(self, key):
        try:
            return self.journal.payment_key(self.session_id, key)
        except Exception:
            raise BankingUnavailable("The saved payment key could not be checked.") from None

    def payment_known(self, key):
        return self.payment_submission_id(key) is not None

    def payment_submission_id(self, key):
        pending = super().payment_submission_id(key)
        if pending is not None or self._checkpoint_revision is None:
            return pending
        row = self._lookup_key(key)
        return row[0] if row else None

    def _archived_receipt(self, payment_id, field):
        if self._checkpoint_revision is None:
            raise KeyError(payment_id)
        try:
            data = self.journal.receipt(self.session_id, payment_id, field)
        except Exception:
            raise BankingUnavailable("The saved Banking receipt is unavailable.") from None
        if data is None:
            raise KeyError(payment_id)
        return data

    def get_payment(self, payment_id, session_id=None):
        with self._lock:
            if session_id is not None and session_id != self.session_id:
                raise KeyError(payment_id)
            if payment_id in self._payments:
                return super().get_payment(payment_id, session_id)
            return self._archived_receipt(payment_id, "detail")

    def customer_payment_receipt(self, payment_id):
        if payment_id in self._payments:
            return _customer_receipt(super().customer_payment_receipt(payment_id))
        return self._archived_receipt(payment_id, "receipt")

    def get_payment_votes(self, payment_id, system, attempt, offset, session_id=None):
        with self._lock:
            if session_id is not None and session_id != self.session_id:
                raise KeyError(payment_id)
            if payment_id in self._payments:
                return super().get_payment_votes(payment_id, system, attempt, offset, session_id)
            attempts = banking_checkpoint.decode_votes(self._archived_receipt(payment_id, "votes"))[system]
            if not 0 <= attempt < len(attempts):
                raise KeyError(attempt)
            return {"total": self._public_table.n_validators,
                    "items": attempts[attempt].validator_page(self._public_table, offset, 50)}

    def get_lab_account(self, session_id, account_id, before=None, *, include_history=True):
        with self._lock:
            data = super().get_lab_account(session_id, account_id, before=before, include_history=include_history)
            if self._checkpoint_revision is None or not include_history:
                return data
            before = self._next_payment_id if before is None else min(before, self._next_payment_id)
            existing = {row["id"]: row for row in data["payments"] if row["id"] < before}
            try:
                receipts = self.journal.account_history(self.session_id, account_id, before, 31)
            except Exception:
                raise BankingUnavailable("The saved Banking history is unavailable.") from None
            for receipt, in receipts:
                pid = receipt["id"]
                if pid not in existing:
                    existing[pid] = {**{key: receipt[key] for key in ("id", "sender", "receiver", "amount_minor")},
                                     "statuses": {side: info["status"] for side, info in receipt["sides"].items()}}
            data["payments"] = [existing[pid] for pid in sorted(existing, reverse=True)[:30]]
            data["next_payment_before"] = data["payments"][-1]["id"] if len(existing) > 30 else None
            return data

    def get_lab_state(self):
        with self._lock:
            data = super().get_lab_state()
            if self._checkpoint_revision is not None:
                start = max(self.n_requests, self._next_payment_id - 30)
                data["payment_ids"] = sorted(set(range(start, self._next_payment_id)) | self._payments.keys())
                data["payment_count"] = self._next_payment_id - self.n_requests
            return data

    def run_lab(self, session_id, target, payment_id):
        with self._lock:
            if target == "payment" and session_id == self.session_id and payment_id not in self._payments:
                try:
                    self._archived_receipt(payment_id, "receipt")
                except KeyError:
                    pass
                else:
                    return self.get_lab_state()
            return super().run_lab(session_id, target, payment_id)

    def get_transactions(self, system="trustchain", status_filter="all", search="", page=1, page_size=50):
        with self._lock:
            data = super().get_transactions(system, status_filter, search, page, page_size)
            if self._checkpoint_revision is not None and status_filter != "waiting":
                offset = max((page - 1) * page_size - data["total"], 0)
                count, rows = self.journal.transactions(self.session_id, system, status_filter, search.strip(), offset,
                                                       page_size - len(data["items"]))
                data["items"].extend(rows)
                data["total"] += count
            return data

    def get_transaction_detail(self, tx_id, system="trustchain"):
        with self._lock:
            try:
                return super().get_transaction_detail(tx_id, system)
            except KeyError:
                if self._checkpoint_revision is None:
                    raise
            data = self.journal.transactions(self.session_id, system, "all", "", 0, 0, tx_id=tx_id)
            if data is None:
                raise KeyError(tx_id)
            sim = self._tc_sim if system == "trustchain" else self._trad_sim
            sender, receiver = (sim.ledger.accounts[data[party]] for party in ("sender", "receiver"))
            scale = self.bank_config.money_scale
            return {**data, "sender_current_nonce": sender.nonce,
                    "sender_current_balance": round(sender.balance_minor / scale, 2),
                    "receiver_current_balance": round(receiver.balance_minor / scale, 2)}

    def _execute_one_paired_slot(self, capture_detail=True):
        with self._lock:
            if self._trad_sim.is_finished() and self._tc_sim.is_finished():
                return None
            advancing = self._run_target is not None and self._run_target[0] in {"prepare", "trust"}
            pending = [pid for pid, meta in self._payment_trust.items() if "resolved" not in meta]
            def step():
                try:
                    result = super(DurableBanking, self)._execute_one_paired_slot(capture_detail=capture_detail)
                    if self._run_target and self._run_target[0] == "prepare" and self._tc_sim.trust_engine.trust_version > self._run_target[1]:
                        self._prepared_at_slot = self._current_slot()
                    return result
                except Exception:
                    raise BankingUnavailable("The protected engine could not safely complete a slot.") from None
            def failures():
                return {
                    "failures": [pid for pid in pending if self._payment_trust[pid].get("inference", {}).get("status") == "unavailable"],
                    "receipts": [_customer_receipt(self.get_payment(pid, self.session_id))
                                 for pid in pending if "resolved" in self._payment_trust[pid]],
                    "prepared_at_slot": self._prepared_at_slot,
                }
            return self.durable(["slot", advancing, capture_detail], step, failures)

    def has_customer_account(self, account_id):
        return account_id in self.owners

    def change_owner(self, account_id, record):
        with self._lock:
            self.durable(["owner", account_id, record], lambda: self.owners.__setitem__(account_id, record))
            self.customer_sessions = {
                token: data for token, data in self.customer_sessions.items() if data[0] != account_id
            }

    def login_customer(self, account_id, digest):
        with self._lock:
            record = self.owners.get(account_id)
            verifier = record.get("verifier") if record else None
            valid = secrets.compare_digest(digest, verifier or "0" * 64)
            if not verifier or not valid:
                return None
            now = monotonic()
            self.customer_sessions = {
                token: data for token, data in self.customer_sessions.items() if data[1] > now
            }
            if len(self.customer_sessions) >= 128:
                raise BankingUnavailable("Customer sign-in capacity is temporarily full.")
            token = secrets.token_urlsafe(32)
            self.customer_sessions[hashlib.sha256(token.encode()).hexdigest()] = (account_id, now + 1200)
            return token

    def resume_pending_payment(self):
        with self._lock:
            if self._run_target is not None or self.lab_mode != "individual":
                return
            pending = next((pid for pid, item in self._payment_trust.items() if "resolved" not in item), None)
            if pending is not None and self.status in {"ready", "paused"}:
                self.run_lab(self.session_id, "payment", pending)
