"""Verify protected continuation with the real engine and checkpoint codec."""

from copy import deepcopy
import hashlib

import pytest

from backend.banking_store import BankingUnavailable
from backend.durable_banking import CHECKPOINT_INTERVAL, DurableBanking
from backend.main import runtime_assets


class CheckpointJournal:
    def __init__(self):
        self.session_id = "00000000-0000-4000-8000-000000000001"
        self.rows = []
        self.checkpoint = None
        self.keys = {}
        self.receipts = {}
        self.reject_checkpoint = False

    def load(self, fingerprint):
        base = self.checkpoint[0] if self.checkpoint else 0
        return self.session_id, len(self.rows), deepcopy(self.rows[base:]), self.checkpoint

    def commit(self, generation, revision, command, advance):
        assert generation == self.session_id and revision == len(self.rows)
        result, digest, observed, _finance = advance()
        if command[0] == "payment_v2":
            _, key, sender, receiver, amount, payment_id = command
            assert result == payment_id and key not in self.keys
            self.keys[key] = (payment_id, sender, receiver, amount)
        for receipt in (observed or {}).get("receipts", ()):
            assert receipt["id"] not in self.receipts
            self.receipts[receipt["id"]] = {"receipt": deepcopy(receipt)}
        self.rows.append((deepcopy([*command, observed]), digest))
        return result

    def save_checkpoint(self, generation, revision, version, payload, digest, keys, receipts, transactions):
        assert generation == self.session_id and revision == len(self.rows)
        if self.reject_checkpoint:
            raise OSError("checkpoint transaction interrupted")
        self.checkpoint = (revision, version, payload, hashlib.sha256(payload).hexdigest(), digest)
        for key, *row in keys:
            self.keys[key] = tuple(row)
        for pid, detail, votes in receipts:
            self.receipts[pid].update(detail=deepcopy(detail), votes=votes)

    def payment_key(self, generation, key):
        return self.keys.get(key)

    def receipt(self, generation, payment_id, field):
        return self.receipts.get(payment_id, {}).get(field)

    def account_history(self, generation, account, before, limit):
        return [(entry["receipt"],) for pid, entry in reversed(self.receipts.items())
                if pid < before and account in (entry["receipt"]["sender"], entry["receipt"]["receiver"])][:limit]

    def close(self):
        pass


def test_continuation_checkpoint_interruption_and_pending_id():
    assets = runtime_assets()
    if assets[1] is None:
        pytest.skip("Runtime model is required for protected Banking.")
    journal = CheckpointJournal()

    def open_bank():
        return DurableBanking(journal, assets, n_requests=10)

    bank = open_bank()
    session = bank.session_id
    account = bank.create_manual_account(session, "synthetic-account")
    bank.change_owner(account, {"name": "Synthetic continuation customer", "verifier": "f" * 64})
    first = None
    initial_votes = None
    for i in range(100):
        pid = bank.submit_payment(session, f"funding-{i:04}", 0, account, 10000)
        assert pid == 10 + i
        while bank.payment_pending(pid):
            bank._execute_one_paired_slot(False)
        if first is None:
            first = bank.customer_payment_receipt(pid)
            initial_votes = bank.get_payment_votes(pid, "trustchain", 0, 50, session)
    while bank._current_slot() < 1201:
        bank._execute_one_paired_slot(False)
    assert len(bank._payments) < CHECKPOINT_INTERVAL and bank.get_lab_state()["payment_count"] == 100
    assert bank.customer_payment_receipt(10) == first
    assert bank.get_payment_votes(10, "trustchain", 0, 50, session) == initial_votes
    assert bank.submit_payment(session, "funding-0000", 0, account, 10000) == 10
    with pytest.raises(ValueError, match="different payment"):
        bank.submit_payment(session, "funding-0000", 0, account, 10100)
    page = bank.get_lab_account(session, account)
    assert len(page["payments"]) == 30
    older = bank.get_lab_account(session, account, page["next_payment_before"])
    assert max(row["id"] for row in older["payments"]) < page["next_payment_before"]

    # Keep the next operation one revision before checkpointing. Admission is durable even
    # when publishing the next checkpoint fails after that database operation commits.
    while bank.revision - bank._checkpoint_revision < CHECKPOINT_INTERVAL - 1:
        bank._execute_one_paired_slot(False)
    assert bank._tc_sim.ledger.current_day > 0
    page = bank.get_lab_account(session, account)
    previous = journal.checkpoint
    journal.reject_checkpoint = True
    with pytest.raises(BankingUnavailable, match="checkpoint"):
        bank.submit_payment(session, "pending-after-limit", account, 1, 10000)
    assert not bank.usable and journal.checkpoint is previous
    journal.reject_checkpoint = False
    restored = open_bank()
    assert restored._checkpoint_revision == restored.revision and restored._current_slot() > 1200
    assert restored.login_customer(account, "f" * 64)
    assert restored.get_lab_account(session, account)["balances"] == page["balances"]
    pending = restored.submit_payment(session, "pending-after-limit", account, 1, 10000)
    assert pending == 110 and restored.payment_pending(pending)

    # Fork the saved boundary and compare the next real draw and its votes.
    other = open_bank()
    assert restored.digest() == other.digest()
    draw = other._execute_one_paired_slot(False)
    second_open = open_bank()
    assert second_open.digest() == other.digest()
    assert draw["slot_idx"] >= 1201
    for side in ("traditional", "trustchain"):
        attempts = other.get_payment(pending)["sides"][side]["attempts"]
        if attempts:
            assert second_open.get_payment_votes(pending, side, 0, 0) == other.get_payment_votes(pending, side, 0, 0)
    while second_open.payment_pending(pending):
        second_open._execute_one_paired_slot(False)
    assert len([key for key, row in journal.keys.items() if row[0] == pending]) == 1
    assert all(side["resolved"] for side in second_open.customer_payment_receipt(pending)["sides"].values())
    for sim in (second_open._trad_sim, second_open._tc_sim):
        assert sim.ledger.verify_conservation() == (True, 0)
