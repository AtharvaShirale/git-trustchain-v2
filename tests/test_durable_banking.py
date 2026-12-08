"""Durability and authorization through the real paired engine and Banking API."""
from contextlib import contextmanager
from copy import deepcopy
import os
import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.banking_store import BankingUnavailable, configured_journal
from backend.durable_banking import DurableBanking
from backend.research_sessions import ResearchSessions


class TestJournal:
    __test__ = False

    def __init__(self):
        self.generation = str(uuid4())
        self.rows = []
        self.fail_next = False

    def load(self, fingerprint):
        return self.generation, len(self.rows), deepcopy(self.rows)

    def current(self, generation, revision):
        return generation == self.generation and revision == len(self.rows)

    def commit(self, generation, revision, command, advance):
        if not self.current(generation, revision):
            raise BankingUnavailable("Stale test writer.")
        result, digest, evidence, _finance = advance()
        if self.fail_next:
            self.fail_next = False
            raise BankingUnavailable("Injected rollback after the engine advances.")
        self.rows.append((deepcopy([*command, evidence]), digest))
        return result

    def close(self):
        pass


def headers(token):
    return {"Authorization": "Bearer " + token}


@pytest.mark.parametrize("real_database", [False, True], ids=["fault-harness", "postgres"])
def test_saved_banking_credentials_ledgers_and_recovery(monkeypatch, real_database):
    if real_database and not (os.getenv("TRUSTCHAIN_DATABASE_URL") and
                              os.getenv("TRUSTCHAIN_DATABASE_SCHEMA", "").startswith("tc_verify_")):
        pytest.skip("An explicit isolated PostgreSQL test schema is required.")
    journal = TestJournal()
    factory = configured_journal if real_database else lambda: journal
    secret = "local-test-administrator-secret-" * 2
    monkeypatch.setenv("TRUSTCHAIN_LOCAL_BANK_ADMIN", secret)
    monkeypatch.delenv("TRUSTCHAIN_BANK_MODE", raising=False)
    monkeypatch.setattr(main, "_MANAGER", None)
    if not real_database:
        class LoginView:
            def verifier(self, account):
                rows = [c[2]["verifier"] for c, _ in journal.rows if c[0] == "owner" and c[1] == account]
                return rows[-1] if rows else None
            def close(self):
                pass
        monkeypatch.setattr(main, "configured_journal", LoginView)

    def saved_bank():
        manager = DurableBanking(factory(), main.runtime_assets(), n_requests=100)
        if main._LOOP:
            manager.set_event_loop(main._LOOP)
        return manager

    sessions = ResearchSessions(main.new_manager, capacity=2, bank_factory=saved_bank)
    monkeypatch.setattr(main, "_SESSIONS", sessions)
    client_args = {"client": ("127.0.0.1", 54622), "raise_server_exceptions": False}
    with TestClient(main.app, **client_args) as client:
        research = headers(client.post("/api/research/claim").json()["token"])
        owner_response = client.post("/api/session/claim", headers={"X-TrustChain-Admin": secret})
        assert owner_response.status_code == 200, owner_response.text
        owner = headers(owner_response.json()["token"])
        assert client.get("/api/bank/admin/accounts", headers=research).status_code == 401
        sid = client.get("/api/lab", headers=owner).json()["session_id"]

        def create(key):
            response = client.post("/api/bank/admin/accounts", headers=owner, json={"session_id": sid, "key": key})
            assert response.status_code == 201, response.text
            return response.json()["account_id"]

        account = create("funded-manual-account")
        other = create("second-manual-account")
        if real_database:
            manager = sessions.bank
            original_connection = manager.journal.connection
            failure = [True]
            @contextmanager
            def disconnect_after_commit():
                with original_connection() as conn:
                    yield conn
                if failure[0]:
                    failure[0] = False
                    raise OSError("Simulated lost acknowledgement after commit")
            manager.journal.connection = disconnect_after_commit
            assert manager.create_manual_account(sid, "lost-commit-confirmation") == 302
            assert manager.create_manual_account(sid, "lost-commit-confirmation") == 302
            manager.journal.connection = original_connection

        def assign(account_id):
            response = client.post("/api/bank/admin/profiles", headers=owner,
                                   json={"name": "Synthetic test owner", "account_id": account_id})
            assert response.status_code == 201, response.text
            return response.json()["code"]

        code, other_code = assign(account), assign(other)

        def login(account_id, private_code):
            return client.post("/api/bank/login", json={"account_id": account_id, "code": private_code})

        assert login(other, code).status_code == 401
        customer = headers(login(account, code).json()["token"])
        backup_customer = headers(login(account, code).json()["token"])
        unrelated = headers(login(other, other_code).json()["token"])
        assert client.get("/api/bank/account", headers=headers(code)).status_code == 401
        assert client.get("/api/bank/admin/accounts", headers=customer).status_code == 401
        assert client.get("/api/bank/observer", headers=customer).status_code == 404
        assert client.get("/api/bank/account", headers=customer).json()["balances"]["traditional"]["balance_minor"] == 0

        body = {"session_id": sid, "receiver": account, "amount_minor": 40000, "key": "authorized-funding"}
        funding = client.post("/api/bank/admin/funding", headers=owner, json={**body, "sender": 0})
        assert funding.status_code == 202, funding.text
        payment = funding.json()["id"]
        assert client.get(f"/api/bank/payments/{payment}", headers=unrelated).status_code == 404

        def receipt(payment_id, authorization):
            for _ in range(100):
                response = client.get(f"/api/bank/payments/{payment_id}", headers=authorization)
                assert response.status_code == 200, response.text
                record = response.json()
                if all(v["resolved"] for v in record["sides"].values()):
                    return record
                time.sleep(.1)
            pytest.fail("The authorized payment did not settle.")

        funded = receipt(payment, customer)
        assert all(v["status"] == "committed" for v in funded["sides"].values())
        outgoing = {**body, "key": "customer-owned-payment", "receiver": other, "amount_minor": 10000}
        assert client.post("/api/bank/payments", headers=customer, json={**outgoing, "sender": 0}).status_code == 422
        paid = client.post("/api/bank/payments", headers=customer, json=outgoing)
        assert paid.status_code == 202, paid.text
        paid_id = paid.json()["id"]
        assert all(v["status"] == "committed" for v in receipt(paid_id, unrelated)["sides"].values())
        assert client.post("/api/bank/payments", headers=customer, json=outgoing).json()["id"] == paid_id
        assert client.post("/api/bank/logout", headers=customer).status_code == 204
        assert client.get("/api/bank/account", headers=customer).status_code == 401

        assert client.post("/api/bank/admin/logout", headers=owner).status_code == 204
        assert client.get("/api/lab", headers=owner).status_code == 401
        assert client.get("/api/bank/account", headers=backup_customer).status_code == 200
        owner = headers(client.post("/api/session/claim", headers={"X-TrustChain-Admin": secret}).json()["token"])
        assert client.post("/api/session/reset", headers=owner).status_code == 400
        assert client.delete(f"/api/bank/admin/profiles/{account}", headers=owner).status_code == 204
        assert login(account, code).status_code == 401
        assert client.get("/api/bank/account", headers=backup_customer).status_code == 401
        generic = {**outgoing, "key": "forbidden-owned-debit", "sender": account}
        assert client.post("/api/lab/payments", headers=owner, json=generic).status_code == 403
        replacement = client.post(f"/api/bank/admin/profiles/{account}/rotate", headers=owner).json()["code"]
        assert login(account, code).status_code == 401
        customer = headers(login(account, replacement).json()["token"])
        saved = client.get("/api/bank/account", headers=customer).json()
        digest = sessions.bank.digest()
        stale = saved_bank()
        sessions.bank.create_manual_account(sid, "becomes-newer-generation")
        with pytest.raises(BankingUnavailable):
            stale.create_manual_account(sid, "blocked-stale-writer")
        stale.dispose()
        assert sessions.bank.digest() != digest
        confirmed = sessions.bank.digest()

        if real_database:
            manager = sessions.bank
            journal = manager.journal
            checkpoint_before = journal.checkpoints
            from psycopg import sql
            with journal.connection() as conn:
                previous_revision = conn.execute(sql.SQL("SELECT revision FROM {}").format(checkpoint_before)).fetchone()[0]
            original_connection = journal.connection

            @contextmanager
            def interrupt_checkpoint():
                with original_connection() as conn:
                    yield conn
                    raise OSError("Simulated shutdown before the checkpoint transaction commits")

            journal.connection = interrupt_checkpoint
            with pytest.raises(OSError, match="checkpoint transaction"):
                manager._save_checkpoint()
            journal.connection = original_connection
            with journal.connection() as conn:
                assert conn.execute(sql.SQL("SELECT revision FROM {}").format(checkpoint_before)).fetchone()[0] == previous_revision
                assert conn.execute(sql.SQL("SELECT detail IS NULL FROM {} WHERE payment_id=%s").format(journal.receipts),
                                    (paid_id,)).fetchone() == (True,)
            manager.usable = False
            reopened = saved_bank()
            assert reopened.digest() == confirmed
            receipt_before = reopened.get_payment(paid_id)
            votes_before = reopened.get_payment_votes(paid_id, "trustchain", 0, 0)
            reopened._save_checkpoint()
            assert reopened.get_payment(paid_id) == receipt_before
            assert reopened.get_payment_votes(paid_id, "trustchain", 0, 0) == votes_before
            assert reopened.payment_submission_id(f"bank-{account}-customer-owned-payment") == paid_id
            assert reopened.get_transaction_detail(paid_id)["tx_id"] == paid_id
            assert any(row["tx_id"] == paid_id for row in reopened.get_transactions(search=str(paid_id))["items"])
            confirmed = reopened.digest()
            reopened.dispose()

        if not real_database:
            journal.fail_next = True
            with pytest.raises(BankingUnavailable):
                sessions.bank.step_forward()
            assert not sessions.bank.usable
            assert client.get("/api/bank/account", headers=customer).status_code == 503

    # New backend lifecycle, same durable journal, fresh authentication.
    with TestClient(main.app, **client_args) as client:
        customer = headers(client.post("/api/bank/login", json={"account_id": account, "code": replacement}).json()["token"])
        recovered = client.get("/api/bank/account", headers=customer).json()
        assert recovered["session_id"] == sid and recovered["balances"] == saved["balances"]
        assert recovered["payments"] == saved["payments"]
        assert receipt(paid_id, customer)["id"] == paid_id
        assert confirmed == sessions.bank.digest()
        for sim in (sessions.bank._trad_sim, sessions.bank._tc_sim):
            assert sim.ledger.verify_conservation() == (True, 0)
