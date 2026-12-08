"""Transport and operator bootstrap for the opt-in hosted banking demo."""
from collections import deque
from ipaddress import ip_network
import hashlib
import hmac
import os
import re
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

from fastapi import HTTPException
from starlette.responses import JSONResponse

_attempts = deque()
_guard = Lock()
_in_flight = 0


def hosted_requested():
    return os.getenv("TRUSTCHAIN_BANK_MODE", "").strip().lower() == "hosted"


def hosted_origin():
    return os.getenv("TRUSTCHAIN_HOSTED_BANK_ORIGIN", "").strip()


def hosted_host():
    return os.getenv("TRUSTCHAIN_HOSTED_BACKEND_HOST", "").strip().lower()


def hosted_configured():
    if not hosted_requested() or os.getenv("TRUSTCHAIN_HOSTED_BANK_APPROVED") != "1":
        return False
    try:
        origin = urlsplit(hosted_origin())
        origins_valid = (origin.scheme == "https" and origin.hostname and not origin.username
                         and not origin.password and not origin.path and not origin.query and not origin.fragment
                         and origin.port in (None, 443))
        proxy = [ip_network(value.strip(), strict=False) for value in os.getenv("FORWARDED_ALLOW_IPS", "").split(",")
                 if value.strip()]
    except ValueError:
        return False
    return bool(origins_valid and proxy and all(network.prefixlen >= (24 if network.version == 4 else 64) for network in proxy)
                and re.fullmatch(r"[a-z0-9.-]+(?::[0-9]{1,5})?", hosted_host())
                and re.fullmatch(r"[0-9a-f]{64}", os.getenv("TRUSTCHAIN_HOSTED_OPERATOR_SHA256", "")))


def require_hosted_transport(connection):
    if not hosted_configured():
        raise HTTPException(503, "Hosted banking configuration is incomplete.")
    if (os.environ.get("RENDER", "").lower() == "true"
            and getattr(connection.app.state, "banking_database", None) != "checkpoint_present"):
        raise HTTPException(503, "Hosted Banking storage is not ready.")
    # Uvicorn sets this scheme using only peers in FORWARDED_ALLOW_IPS.
    if (connection.scope.get("scheme") not in {"https", "wss"}
            or connection.headers.get("host", "").lower() != hosted_host()
            or connection.headers.get("origin") != hosted_origin()):
        raise HTTPException(403, "Use the configured HTTPS banking website.")


def authenticate_hosted_operator(code):
    now = monotonic()
    digest = hashlib.sha256(code.encode("utf-8")).hexdigest()
    with _guard:
        while _attempts and now - _attempts[0] >= 60:
            _attempts.popleft()
        if len(_attempts) >= 8:
            raise HTTPException(429, "Too many operator sign-in attempts. Try again shortly.",
                                headers={"Retry-After": "60", "Cache-Control": "no-store"})
        if not hmac.compare_digest(digest, os.getenv("TRUSTCHAIN_HOSTED_OPERATOR_SHA256", "")):
            _attempts.append(now)
            raise HTTPException(401, "Enter the hosted operator access code.")
        _attempts.clear()


class HostedConcurrencyLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] != "http" or not hosted_requested()
                or not scope["path"].startswith(("/api/bank", "/api/session", "/api/lab",
                                                  "/api/validators", "/api/transactions"))):
            await self.app(scope, receive, send)
            return
        global _in_flight
        with _guard:
            admitted = _in_flight < 12
            if admitted:
                _in_flight += 1
        if not admitted:
            response = JSONResponse({"detail": "The hosted demo is busy. Try again shortly."}, status_code=503,
                                    headers={"Retry-After": "2", "Cache-Control": "no-store"})
            await response(scope, receive, send)
            return
        try:
            await self.app(scope, receive, send)
        finally:
            with _guard:
                _in_flight -= 1
