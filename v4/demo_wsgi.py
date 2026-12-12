"""Render entry point for the public, synthetic V4 demonstration."""

import os

from flask import request

from server import _ensure_initialized, app

app.config["TRUSTED_HOSTS"] = [
    "trustchain-m4jk.onrender.com",
    "localhost",
    "127.0.0.1",
]
FRONTEND_ORIGIN = "https://trust-chain-drab.vercel.app"


@app.after_request
def demo_headers(response):
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.vary.add("Origin")
        if request.headers.get("Origin") == FRONTEND_ORIGIN:
            response.headers["Access-Control-Allow-Origin"] = FRONTEND_ORIGIN
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        if request.path == "/api/health" and request.method == "GET" and response.is_json:
            health = response.get_json()
            health["git_commit"] = os.environ.get("RENDER_GIT_COMMIT")
            response.set_data(app.json.dumps(health))
            if not health.get("model_verified"):
                response.status_code = 503
    return response


_ensure_initialized()
