"""ASGI HTTP + WebSocket Integration Tests (runs against live TestClient ASGI portal)."""

from __future__ import annotations

import json
import pytest
from starlette.websockets import WebSocketDisconnect
from fastapi.testclient import TestClient

from backend.main import app


def test_te2_asgi_http_and_websocket_roundtrip():
    with TestClient(app) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/config").status_code == 200

        assert client.post("/api/session/step").status_code == 401
        owner = client.post("/api/session/claim").json()["token"]
        assert client.post("/api/research/claim").status_code == 503
        client.headers["Authorization"] = f"Bearer {owner}"
        r_reset = client.post("/api/session/reset", json={"scenario": "baseline", "seed": 2026})
        assert r_reset.status_code == 200
        assert r_reset.json()["status"] == "ready"

        r_step = client.post("/api/session/step")
        assert r_step.status_code == 200
        assert r_step.json()["current_slot"] == 1

        for token, origin in [(owner, "https://example.org"), ("x" * 43, "http://localhost:5173")]:
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/ws/simulation", subprotocols=["trustchain", token], headers={"Origin": origin}):
                    pass

        with client.websocket_connect("/ws/simulation", subprotocols=["trustchain", owner], headers={"Origin": "http://localhost:5173"}) as ws:
            snap = json.loads(ws.receive_text())
            assert snap["type"] == "session_snapshot"
            ws.send_text(json.dumps({"action": "ping"}, separators=(",", ":")))
            pong = json.loads(ws.receive_text())
            assert pong["type"] == "pong"
            ws.send_json({"action": "reset"})
            with pytest.raises(WebSocketDisconnect):
                ws.receive_text()

        client.post("/api/session/pause")
