"""ASGI HTTP + WebSocket Integration Tests (runs against live TestClient ASGI portal)."""

from __future__ import annotations

import json
from fastapi.testclient import TestClient

from backend.main import app


def test_te2_asgi_http_and_websocket_roundtrip():
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/config").status_code == 200

        r_reset = client.post("/api/session/reset", json={"scenario": "baseline", "seed": 2026})
        assert r_reset.status_code == 200
        assert r_reset.json()["status"] == "ready"

        r_step = client.post("/api/session/step")
        assert r_step.status_code == 200
        assert r_step.json()["current_slot"] == 1

        with client.websocket_connect("/ws/simulation") as ws:
            snap = json.loads(ws.receive_text())
            assert snap["type"] == "session_snapshot"
            ws.send_text(json.dumps({"action": "ping"}))
            pong = json.loads(ws.receive_text())
            assert pong["type"] == "pong"

        client.post("/api/session/pause")
