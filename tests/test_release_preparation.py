import asyncio
from collections import deque
import hashlib
from pathlib import Path
import secrets

import httpx
import numpy as np
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from backend import demo_bank, hosted_bank_policy, main
from backend.session_manager import SimulationSessionManager
from trustchain.config import V2Config
from trustchain.features.observation import ObservationTrackerV2


def test_new_account_columns_preserve_original_feature_values():
    control = ObservationTrackerV2(8)
    extended = ObservationTrackerV2(8)
    extended.reserve_account_columns(V2Config().n_companies + 16)
    votes = np.ones((8, 1000), dtype=bool)
    votes[0, :500] = False
    args = dict(slot_idx=0, votes_matrix=votes, bundle_reply_ms=np.arange(150., 158.),
                on_time_mask=np.ones(8, dtype=bool), active_mask=np.ones(8, dtype=bool),
                outcomes=np.ones(1000), senders=np.r_[np.full(500, 7), np.full(500, 9)],
                receivers=np.full(1000, 12), validator_ids=np.arange(8))
    old = control.record_block_attempts(**args)[0]
    new = extended.record_block_attempts(**args)[0]
    assert old.df.equals(new.df)
    np.testing.assert_array_equal(old.peer_bias_max, new.peer_bias_max)
    np.testing.assert_array_equal(old.hist_bias_max, new.hist_bias_max)
    extended.record_block_attempts(**{**args, "slot_idx": 1,
                                       "senders": np.full(1000, 300), "receivers": np.full(1000, 301)})
    assert extended.N_hist[0, 300] == extended.N_hist[0, 301] == 1000
    assert extended.D_hist[0, 300] == extended.D_hist[0, 301] == 500
    assert extended.N_hist[0, 7] == 500


def test_manual_account_creation_income_and_transfers():
    manager = SimulationSessionManager(n_requests=100)
    generation = manager.set_lab_mode("individual")["session_id"]
    first = manager.create_manual_account(generation, "same-creation")
    assert first == manager.create_manual_account(generation, "same-creation") == 300
    for sim in (manager._trad_sim, manager._tc_sim):
        assert sim.ledger.accounts[first].balance_minor == 0
        assert all(first not in (req.sender, req.receiver) for req in sim.requests)
        sim.ledger.advance_day_to(1)
        assert sim.ledger.accounts[first].balance_minor == 0
        assert sim.ledger.verify_conservation() == (True, 0)
    ids = []
    for sender, receiver in ((0, first), (first, 1)):
        payment = manager.submit_payment(generation, f"funding-{sender}", sender, receiver, 20000 if sender == 0 else 10000)
        ids.append(payment)
        for _ in range(62):
            manager.step_forward()
            if all(side["resolved"] for side in manager.get_payment(payment)["sides"].values()):
                break
        assert all(side["status"] == "committed" for side in manager.get_payment(payment)["sides"].values())
    for sim in (manager._trad_sim, manager._tc_sim):
        assert sim.ledger.accounts[first].balance_minor == 9000
        assert sim.ledger.accounts[first].nonce == 1
        assert sim.ledger.verify_conservation() == (True, 0)
        assert sim.observer._win_N[:, first].sum() > 0
    receipt = manager.get_payment(ids[1])
    assert all(side["attempts"][-1]["before"]["sender"]["nonce"] == 0 for side in receipt["sides"].values())
    manager.set_lab_mode("continuous")
    try:
        manager.submit_payment(generation, "continue-manual", first, 1, 10000)
    except ValueError as exc:
        assert "Individual Mode" in str(exc)
    else:
        raise AssertionError("Continuous Mode admitted a manual-only account transaction")
    manager.reset()
    assert first not in manager._trad_sim.ledger.accounts


def test_hosted_proxy_bootstrap_and_forwarded_scheme(monkeypatch):
    secret = secrets.token_urlsafe(32)
    frontend = "https://viewer.example.test"
    host = "backend.example.test"
    monkeypatch.setenv("TRUSTCHAIN_BANK_MODE", "hosted")
    monkeypatch.delenv("TRUSTCHAIN_HOSTED_BANK_APPROVED", raising=False)
    assert not hosted_bank_policy.hosted_configured()
    monkeypatch.setenv("TRUSTCHAIN_HOSTED_BANK_APPROVED", "1")
    monkeypatch.setenv("TRUSTCHAIN_HOSTED_BANK_ORIGIN", frontend)
    monkeypatch.setenv("TRUSTCHAIN_HOSTED_BACKEND_HOST", host)
    monkeypatch.setenv("TRUSTCHAIN_HOSTED_OPERATOR_SHA256", hashlib.sha256(secret.encode()).hexdigest())
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "127.0.0.1")
    monkeypatch.setattr(hosted_bank_policy, "_attempts", deque())
    monkeypatch.setattr(main, "_MANAGER", SimulationSessionManager(n_requests=50))
    monkeypatch.setattr(main, "ws_origins", [frontend])
    from fastapi import FastAPI
    cors_probe = FastAPI()
    main.configure_cors(cors_probe)
    app = ProxyHeadersMiddleware(hosted_bank_policy.HostedConcurrencyLimit(main.app), trusted_hosts="127.0.0.1")

    async def verify():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=cors_probe), base_url=f"https://{host}") as probe:
            redaction = {"Origin": frontend, "Access-Control-Request-Method": "DELETE",
                         "Access-Control-Request-Headers": "Authorization"}
            accepted = await probe.options("/api/bank/admin/profiles/300", headers=redaction)
            assert accepted.status_code == 200 and accepted.headers["Access-Control-Allow-Origin"] == frontend
            denied = await probe.options("/api/bank/admin/profiles/300", headers={**redaction, "Origin": "https://other.example"})
            assert denied.status_code == 400
        base = {"Origin": frontend, "X-Forwarded-Proto": "https"}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("198.51.100.45", 1000)),
                                     base_url=f"http://{host}") as direct:
            r = await direct.post("/api/session/claim", headers={**base, "X-TrustChain-Admin": secret})
            assert r.status_code == 403
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1000)),
                                     base_url=f"http://{host}") as proxy:
            r = await proxy.post("/api/session/claim", headers={**base, "Origin": "https://other.example", "X-TrustChain-Admin": secret})
            assert r.status_code == 403
            r = await proxy.post("/api/session/claim", headers=base)
            assert r.status_code == 401
            oversized = secret * 10
            r = await proxy.post("/api/session/claim", headers={**base, "X-TrustChain-Admin": oversized})
            assert r.status_code == 422 and secret not in r.text
            r = await proxy.post("/api/session/claim", headers={**base, "X-TrustChain-Admin": secret})
            assert r.status_code == 200
            owner = {**base, "Authorization": "Bearer " + r.json()["token"]}
            session = (await proxy.post("/api/lab/mode", headers=owner, json={"mode":"individual"})).json()["session_id"]
            creation = {"session_id": session, "key": "idempotent-account-key"}
            a = (await proxy.post("/api/bank/admin/accounts", headers=owner, json=creation)).json()
            b = (await proxy.post("/api/bank/admin/accounts", headers=owner, json=creation)).json()
            assert a == b == {"account_id": 300}
            customer = {**base, "Authorization": "Bearer " + secrets.token_urlsafe(32)}
            assert (await proxy.get("/api/session", headers=customer)).status_code == 401
            async def handshake(auth):
                incoming = asyncio.Queue()
                incoming.put_nowait({"type": "websocket.connect"})
                incoming.put_nowait({"type": "websocket.disconnect", "code": 1000})
                events = []
                async def transmit(event):
                    events.append(event)
                token = auth["Authorization"].removeprefix("Bearer ")
                await app({"type": "websocket", "scheme": "ws", "path": "/ws/simulation",
                           "headers": [(b"host", host.encode()), (b"origin", frontend.encode()),
                                       (b"x-forwarded-proto", b"https")],
                           "client": ("127.0.0.1", 1000), "subprotocols": ["trustchain", token],
                           "query_string": b"", "server": (host, 443)}, incoming.get, transmit)
                return events
            assert (await handshake(customer))[0]["type"] == "websocket.close"
            assert (await handshake(owner))[0]["type"] == "websocket.accept"
            assert (await proxy.get("/api/bank/observer", headers=customer)).status_code == 404
            for attempt in range(8):
                assert (await proxy.post("/api/session/claim", headers=base)).status_code == 401
            assert (await proxy.post("/api/session/claim", headers={**base, "X-TrustChain-Admin": secret})).status_code == 429
            monkeypatch.delenv("TRUSTCHAIN_HOSTED_OPERATOR_SHA256")
            assert (await proxy.post("/api/session/claim", headers=base)).status_code == 503
    asyncio.run(verify())


def test_corrected_release_artifacts_and_versions():
    base = Path(__file__).resolve().parents[1]
    packaged = base / "data/public/analytics/v2.1"
    files = dict(line.split("  ", 1) for line in (packaged / "SHA256SUMS").read_text().splitlines())
    for checksum, name in files.items():
        assert hashlib.sha256((packaged / name).read_bytes()).hexdigest() == checksum
        assert (packaged / name).read_bytes() == (base / "outputs/research_consensus_v2.1" / name).read_bytes()
    corrected = main.get_analytics()
    historical = main.get_analytics("2.0")
    assert corrected["engine_version"] == "2.1" and not corrected["heldout_model_diagnostics"]["available"]
    assert corrected["scale_check"]["elapsed_minutes"] == 126.08
    assert historical["engine_version"] == "2.0" and historical["heldout_model_diagnostics"]["available"]

def test_unfunded_manual_account_expires_without_spending_or_income():
    from dataclasses import replace

    manager = SimulationSessionManager(n_requests=100)
    manager.config = replace(manager.config, max_tx_age_slots=2)
    session = manager.set_lab_mode("individual")["session_id"]
    account = manager.create_manual_account(session, "empty-account")
    payment = manager.submit_payment(session, "unfunded-payment", account, 1, 10000)
    for _ in range(3):
        manager.step_forward()
    receipt = manager.get_payment(payment)
    assert all(side["status"] == "expired" and not side["attempts"] for side in receipt["sides"].values())
    for sim in (manager._trad_sim, manager._tc_sim):
        account_state = sim.ledger.accounts[account]
        assert account_state.balance_minor == account_state.nonce == 0
        assert sim.ledger.total_fees_collected_minor == 0
        assert sim.ledger.verify_conservation() == (True, 0)
