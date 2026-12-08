"""Local capability boundaries, capacity and idle cleanup."""
from fastapi.testclient import TestClient

from backend import main
from backend.research_sessions import ResearchSessions
from backend.session_manager import SimulationSessionManager


def test_research_and_banking_are_isolated_and_capacity_is_bounded(monkeypatch):
    secret = "isolated-test-admin-" * 3
    monkeypatch.setenv("TRUSTCHAIN_LOCAL_BANK_ADMIN", secret)
    monkeypatch.delenv("TRUSTCHAIN_BANK_MODE", raising=False)
    monkeypatch.setattr(main, "_MANAGER", None)
    now = [10]
    sessions = ResearchSessions(lambda: SimulationSessionManager(n_requests=80), capacity=2,
                                idle_seconds=5, clock=lambda: now[0])
    monkeypatch.setattr(main, "_SESSIONS", sessions)

    with TestClient(main.app, client=("127.0.0.1", 50000)) as client:
        assert client.post("/api/research/claim", headers={"Origin": "https://invalid.example"}).status_code == 403
        first = client.post("/api/research/claim")
        assert first.status_code == 200
        first_auth = {"Authorization": "Bearer " + first.json()["token"]}
        other = client.post("/api/research/claim")
        assert other.status_code == 200
        other_auth = {"Authorization": "Bearer " + other.json()["token"]}
        assert client.post("/api/research/claim").status_code == 503

        live = client.post("/api/lab/mode", json={"mode": "individual"}, headers=first_auth).json()
        other_session = client.get("/api/session", headers=other_auth).json()
        body = {"session_id": live["session_id"], "key": "protected-payment-key", "sender": 0,
                "receiver": 1, "amount_minor": 10000}
        assert client.post("/api/lab/payments", json=body, headers=first_auth).status_code == 202
        assert client.get("/api/lab/payment-submission", headers=first_auth,
                          params={"session_id": live["session_id"], "key": body["key"]}).json()["id"] == 80
        assert client.post("/api/lab/payments", json=body, headers=other_auth).status_code == 409
        assert client.get("/api/session", headers=other_auth).json()["session_id"] == other_session["session_id"]
        assert client.get("/api/bank/admin/accounts", headers=first_auth).status_code == 401
        assert client.post("/api/session/claim", headers={"X-TrustChain-Admin": secret}).status_code == 503

        assert client.delete("/api/research/session", headers=other_auth).status_code == 204
        assert client.get("/api/session", headers=other_auth).status_code == 401
        manager = next(iter(sessions.research.values())).manager
        now[0] += 6
        sessions.reap()
        assert manager._trad_sim is None and manager._tc_sim is None
        assert client.get("/api/session", headers=first_auth).status_code == 401
        assert client.post("/api/lab/payments", json=body, headers=first_auth).status_code == 401
        reopened = client.post("/api/research/claim").json()["token"]
        reopened_auth = {"Authorization": "Bearer " + reopened}
        assert client.get("/api/lab/payment-submission", headers=reopened_auth,
                          params={"session_id": live["session_id"], "key": body["key"]}).status_code == 409
