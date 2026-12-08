"""Deployment hygiene, analytics fallback, CORS regex, and secret env override tests."""

from __future__ import annotations

import base64
import os
from pathlib import Path
import time
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import main as backend_main
from trustchain.config import PathConfig
from trustchain.ml.scorer import OfflineTrustScorer
from trustchain.validators.registry import load_world_registry


def test_render_database_status_is_read_only_and_does_not_enable_banking(monkeypatch):
    monkeypatch.setenv("RENDER", "true")
    monkeypatch.setenv("TRUSTCHAIN_DATABASE_URL", "unused-test-setting")
    monkeypatch.delenv("TRUSTCHAIN_HOSTED_BANK_APPROVED", raising=False)
    calls = []

    class Journal:
        def probe(self):
            calls.append("probe")
            return "checkpoint_present"

        def close(self):
            calls.append("close")

    def open_journal(*, migrate):
        assert migrate is False
        return Journal()

    monkeypatch.setattr(backend_main, "configured_journal", open_journal)
    monkeypatch.setattr(backend_main, "runtime_assets", lambda: (None, None, None))
    with TestClient(backend_main.app) as client:
        for _ in range(20):
            data = client.get("/api/health").json()
            if data["banking_database"] == "checkpoint_present":
                break
            time.sleep(.02)
        assert data["banking_database"] == "checkpoint_present"
        assert not data["hosted_banking"] and not data["local_banking"]
        assert "unused-test-setting" not in str(data)
    assert calls == ["probe", "close"]


def test_render_hosted_transport_stays_closed_without_database_readiness(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    import pytest
    from backend import hosted_bank_policy

    monkeypatch.setattr(hosted_bank_policy, "hosted_configured", lambda: True)
    monkeypatch.setenv("RENDER", "true")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(banking_database="unavailable")))
    with pytest.raises(HTTPException) as blocked:
        hosted_bank_policy.require_hosted_transport(request)
    assert blocked.value.status_code == 503


def test_both_public_analytics_versions_use_packaged_artifacts():
    project_root = Path(__file__).resolve().parents[1]
    public_analytics = project_root / "data" / "public" / "analytics" / "analytics_bundle.json"
    assert public_analytics.exists()

    resolved = backend_main._resolve_analytics_file("analytics_bundle.json")
    assert resolved == public_analytics

    with TestClient(backend_main.app) as client:
        res = client.get("/api/analytics")
        assert res.status_code == 200
        body = res.json()
        assert body["available"] is True
        assert "paired_summary" in body
        assert "scale_check" in body
        assert body["engine_version"] == "2.1"
        assert client.get("/api/analytics?version=2.0").json()["engine_version"] == "2.0"


def test_env_model_and_excel_overrides(tmp_path: Path, monkeypatch):
    paths = PathConfig()

    # Path override (cross-platform including Windows 32KB env limit)
    copied_excel = tmp_path / "secret_mount.xlsx"
    copied_excel.write_bytes(paths.private_excel.read_bytes())
    monkeypatch.setenv("TRUSTCHAIN_PRIVATE_EXCEL_PATH", str(copied_excel))
    reg_from_path = load_world_registry(excel_path=None)
    assert reg_from_path.n_validators == 1000
    monkeypatch.delenv("TRUSTCHAIN_PRIVATE_EXCEL_PATH", raising=False)

    # In-memory base64 override (used in Linux containers/secrets without touching disk)
    b64 = base64.b64encode(paths.private_excel.read_bytes()).decode("ascii")
    monkeypatch.setattr(os, "environ", {**os.environ, "TRUSTCHAIN_PRIVATE_EXCEL_B64": b64})
    reg_from_b64 = load_world_registry(excel_path=None)
    assert reg_from_b64.n_validators == 1000

    monkeypatch.setenv("TRUSTCHAIN_MODEL_PATH", str(paths.default_model_path))
    scorer = OfflineTrustScorer.load(model_path=None)
    assert len(scorer.bundle.feature_names) == 27

    # Plaintext Base64 Secret Files (76-char MIME wrapped + BOM, Render /etc/secrets/*.b64 format)
    import hashlib
    import pytest
    import textwrap

    wrapped_excel_b64 = "\ufeff" + "\r\n".join(textwrap.wrap(b64, 76)) + "\r\n"
    excel_b64_file = tmp_path / "validator_properties.b64"
    excel_b64_file.write_text(wrapped_excel_b64, encoding="utf-8")
    monkeypatch.setenv("TRUSTCHAIN_PRIVATE_EXCEL_PATH", str(excel_b64_file))
    reg_b64_file = load_world_registry(excel_path=None)
    assert reg_b64_file.n_validators == 1000

    model_raw = paths.default_model_path.read_bytes()
    model_b64 = base64.b64encode(model_raw).decode("ascii")
    wrapped_model_b64 = "\n".join(textwrap.wrap(model_b64, 76)) + "\n"
    model_b64_file = tmp_path / "trustchain_histgb_v2.b64"
    model_b64_file.write_text(wrapped_model_b64, encoding="ascii")
    monkeypatch.setenv("TRUSTCHAIN_MODEL_PATH", str(model_b64_file))
    scorer_b64_file = OfflineTrustScorer.load(model_path=None)
    assert len(scorer_b64_file.bundle.feature_names) == 27
    assert hashlib.sha256(model_raw).hexdigest() == hashlib.sha256(
        base64.b64decode("".join(wrapped_model_b64.split()), validate=True)
    ).hexdigest()

    # Truncated Base64 must fail loudly rather than silently padding
    truncated_file = tmp_path / "truncated.b64"
    truncated_file.write_text(b64[:-3], encoding="ascii")
    monkeypatch.setenv("TRUSTCHAIN_PRIVATE_EXCEL_PATH", str(truncated_file))
    with pytest.raises(ValueError, match="truncated or corrupted"):
        load_world_registry(excel_path=None)


def test_backend_uses_model_secret_file_override(tmp_path: Path, monkeypatch):
    model_file = tmp_path / "trustchain_histgb_v2.b64"
    model_file.write_text("sample-private-fragment", encoding="ascii")
    monkeypatch.setenv("TRUSTCHAIN_MODEL_PATH", str(model_file))
    backend_main._load_runtime_assets.cache_clear()
    try:
        with TestClient(backend_main.app) as client:
            health = client.get("/api/health").json()
            assert health["model_available"] is False
            assert health["model_error"] == "Trained model unavailable (ValueError)."
            assert "sample-private-fragment" not in str(health)

        model_file.write_bytes(base64.b64encode(PathConfig().default_model_path.read_bytes()))
        backend_main._load_runtime_assets.cache_clear()
        with TestClient(backend_main.app) as client:
            health = client.get("/api/health").json()
            assert health["model_available"] is True
            assert health["model_version"] == "histgb_bad240_27f_v2.0"
            assert health["model_error"] is None
    finally:
        backend_main._load_runtime_assets.cache_clear()


def test_vercel_cors_headers_with_configured_regex(monkeypatch):
    monkeypatch.setenv("TRUSTCHAIN_CORS_ORIGIN_REGEX", r"^https://[a-z0-9-]+\.vercel\.app$")
    test_app = FastAPI()
    _, regex = backend_main.configure_cors(test_app)
    assert regex == r"^https://[a-z0-9-]+\.vercel\.app$"

    @test_app.get("/ping")
    def ping():
        return {"ok": True}

    with TestClient(test_app) as client:
        allowed = client.get(
            "/ping",
            headers={"Origin": "https://trustchain-v2-preview.vercel.app"},
        )
        assert allowed.status_code == 200
        assert allowed.headers.get("access-control-allow-origin") == "https://trustchain-v2-preview.vercel.app"

        blocked = client.get(
            "/ping",
            headers={"Origin": "https://untrusted-origin.example.com"},
        )
        assert blocked.status_code == 200
        assert "access-control-allow-origin" not in blocked.headers
