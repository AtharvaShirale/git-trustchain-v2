"""Protected Administrator and Customer Banking interfaces."""

from collections import deque
from threading import Lock
import hashlib
import os
import secrets
from urllib.parse import urlsplit
from time import monotonic

from backend.hosted_bank_policy import hosted_requested, require_hosted_transport
from backend.schemas import DEMO_ACCOUNT_LIMIT

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field


def admin_secret() -> str:
    return os.environ.get("TRUSTCHAIN_LOCAL_BANK_ADMIN", "").strip()


def bank_enabled() -> bool:
    return os.environ.get("RENDER", "").lower() != "true" and len(admin_secret()) >= 32


def require_bank_transport(connection) -> None:
    if hosted_requested():
        require_hosted_transport(connection)
    else:
        require_loopback(connection)


def require_loopback(request: Request) -> None:
    local = {"localhost", "127.0.0.1", "::1"}
    try:
        origin = request.headers.get("origin")
        origin_ok = not origin or urlsplit(origin).hostname in local
    except ValueError:
        origin_ok = False
    if not request.client or request.client.host not in local or not origin_ok:
        raise HTTPException(403, "The banking demonstration is restricted to localhost.")


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_login_attempts = deque()
_login_lock = Lock()


def limit_login():
    with _login_lock:
        now = monotonic()
        while _login_attempts and now - _login_attempts[0] >= 60:
            _login_attempts.popleft()
        if len(_login_attempts) >= 20:
            raise HTTPException(429, "Too many sign-in attempts. Try again in a minute.", headers={"Retry-After": "60"})
        _login_attempts.append(now)


class CustomerLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: int = Field(strict=True, ge=0, lt=DEMO_ACCOUNT_LIMIT)
    code: str = Field(min_length=20, max_length=128)


class Assignment(BaseModel):
    account_id: int = Field(strict=True, ge=0, lt=DEMO_ACCOUNT_LIMIT)
    name: str = Field(min_length=1, max_length=60)


class CreateAccount(BaseModel):
    key: str = Field(min_length=16, max_length=48, pattern=r"^[A-Za-z0-9_-]+$")
    session_id: str = Field(min_length=36, max_length=36)


class CustomerPayment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    receiver: int = Field(strict=True, ge=0, lt=DEMO_ACCOUNT_LIMIT)
    amount_minor: int = Field(strict=True, ge=10_000, le=2_000_000)
    key: str = Field(min_length=16, max_length=48, pattern=r"^[A-Za-z0-9_-]+$")
    session_id: str = Field(min_length=36, max_length=36)



class FundingPayment(CustomerPayment):
    sender: int = Field(strict=True, ge=0, lt=DEMO_ACCOUNT_LIMIT)

def _customer_receipt(receipt):
    sides = {}
    for policy, side in receipt["sides"].items():
        attempt = side["attempts"][-1] if side["attempts"] else None
        transaction = side["transaction"]
        failure = transaction["failure_reason"] if transaction else None
        sides[policy] = {
            "status": side["status"], "resolved": side["resolved"],
            "expiration_reason": side["expiration_reason"], "finality_ms": side["finality_ms"],
            "attempt_count": len(side["attempts"]),
            "failure_reason": failure if side["resolved"] and failure != "none" else None,
            "sender_debit_minor": (
                attempt["before"]["sender"]["balance_minor"] - attempt["after"]["sender"]["balance_minor"]
                if attempt and side["status"] == "committed" else 0 if side["resolved"] else None
            ),
            "receiver_credit_minor": (
                attempt["after"]["receiver"]["balance_minor"] - attempt["before"]["receiver"]["balance_minor"]
                if attempt and side["status"] == "committed" else 0 if side["resolved"] else None
            ),
        }
    return {**{key: receipt[key] for key in ("id", "sender", "receiver", "amount_minor", "fee_minor")},
            "sides": sides, "payment_inference": receipt.get("payment_inference")}


def bank_router(get_manager, session_owner, open_customer):
    def local_demo(request: Request, response: Response):
        if not bank_enabled() and not hosted_requested():
            raise HTTPException(404, "Banking is disabled.")
        require_bank_transport(request)
        response.headers["Cache-Control"] = "no-store"

    router = APIRouter(prefix="/api/bank", dependencies=[Depends(local_demo)])

    def customer(manager, authorization):
        if not manager.usable:
            raise HTTPException(503, "Reopen the saved Banking network before continuing.")
        scheme, _, token = authorization.partition(" ")
        session = manager.customer_sessions.get(token_digest(token)) if scheme == "Bearer" else None
        if session is None or monotonic() >= session[1]:
            raise HTTPException(401, "Sign in with your account number and private code.")
        manager.touch_activity()
        return session[0]

    @router.post("/login")
    def login(req: CustomerLogin, defer: bool = False):
        limit_login()
        digest = token_digest(req.code)
        manager = open_customer(req.account_id, digest, defer=True) if defer else open_customer(req.account_id, digest)
        token = manager.login_customer(req.account_id, digest)
        if not token:
            raise HTTPException(401, "The account number or private code is invalid.")
        manager.resume_pending_payment()
        return {"token": token}

    @router.post("/logout", status_code=204)
    def logout(authorization: str = Header(default="", max_length=128)):
        manager = get_manager()
        with manager._lock:
            customer(manager, authorization)
            manager.customer_sessions.pop(token_digest(authorization.removeprefix("Bearer ")), None)

    @router.get("/admin/profiles", dependencies=[Depends(session_owner)])
    def profiles():
        manager = get_manager()
        with manager._lock:
            return [{"account_id": account, "name": record["name"], "revoked": record["verifier"] is None}
                    for account, record in manager.owners.items()]

    @router.get("/admin/accounts", dependencies=[Depends(session_owner)])
    def manual_accounts():
        manager = get_manager()
        with manager._lock:
            return {
                "session_id": manager.session_id, "mode": manager.lab_mode,
                "fee_minor": manager.bank_config.transfer_fee_minor, "original_count": manager.bank_config.n_companies,
                "accounts": [
                    {"account_id": account_id, "balances": manager.get_lab_account(manager.session_id, account_id, include_history=False)["balances"]}
                    for account_id in manager._manual_accounts
                ],
            }

    @router.post("/admin/accounts", dependencies=[Depends(session_owner)], status_code=201)
    def create_account(req: CreateAccount):
        try:
            return {"account_id": get_manager().create_manual_account(req.session_id, req.key)}
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    def submit_and_run(manager, req, sender, key):
        if manager.lab_mode != "individual" or req.session_id != manager.session_id:
            raise HTTPException(409, "This payment is not in the active Individual Mode session.")
        if manager.status in {"starting", "running", "warmup"} and not manager.payment_known(key):
            raise HTTPException(409, "Wait for the current network activity to finish.")
        try:
            payment_id = manager.submit_payment(req.session_id, key, sender, req.receiver, req.amount_minor)
            if manager.payment_pending(payment_id):
                manager.run_lab(req.session_id, "payment", payment_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        return {"id": payment_id}

    @router.post("/admin/funding", dependencies=[Depends(session_owner)], status_code=202)
    def fund_account(req: FundingPayment):
        manager = get_manager()
        with manager._lock:
            if req.sender >= manager.bank_config.n_companies or req.receiver not in manager._manual_accounts:
                raise HTTPException(422, "Funding requires an existing synthetic sender and a manual-only receiver.")
            if manager.has_customer_account(req.sender):
                raise HTTPException(403, "Funding cannot debit a customer-owned account.")
            return submit_and_run(manager, req, req.sender, f"fund-{req.sender}-{req.key}")

    def issue(manager, account_id, name):
        token = secrets.token_urlsafe(32)
        manager.change_owner(account_id, {"name": name, "verifier": token_digest(token)})
        return {"code": token, "account_id": account_id, "name": name}

    @router.post("/admin/profiles", dependencies=[Depends(session_owner)], status_code=201)
    def assign(req: Assignment):
        manager = get_manager()
        with manager._lock:
            if req.account_id not in manager._manual_accounts:
                raise HTTPException(422, "Create a manual Banking account before assigning its owner.")
            if not req.name.strip():
                raise HTTPException(422, "Enter a profile name.")
            if manager.has_customer_account(req.account_id):
                raise HTTPException(409, "This account already has an owner. Rotate its access code instead.")
            if any(payment.sender == req.account_id and "resolved" not in manager._payment_trust[payment_id]
                   for payment_id, payment in manager._payments.items()):
                raise HTTPException(409, "Resolve the account's outgoing payment before assigning its owner.")
            return issue(manager, req.account_id, req.name.strip())

    @router.post("/admin/profiles/{account_id}/rotate", dependencies=[Depends(session_owner)])
    def rotate(account_id: int):
        manager = get_manager()
        with manager._lock:
            if account_id not in manager.owners:
                raise HTTPException(404, "Account owner not found.")
            return issue(manager, account_id, manager.owners[account_id]["name"])

    @router.delete("/admin/profiles/{account_id}", dependencies=[Depends(session_owner)], status_code=204)
    def revoke(account_id: int):
        manager = get_manager()
        with manager._lock:
            if account_id not in manager.owners:
                raise HTTPException(404, "Account owner not found.")
            record = manager.owners[account_id]
            manager.change_owner(account_id, {**record, "verifier": None})

    @router.get("/account")
    def account(authorization: str = Header(default="", max_length=128), before: int | None = None):
        manager = get_manager()
        with manager._lock:
            account_id = customer(manager, authorization)
            account_data = manager.get_lab_account(manager.session_id, account_id, before=before)
            state = manager.get_lab_state()
            return {**account_data, "name": manager.owners[account_id]["name"], "session_id": manager.session_id,
                    "scheduled_pending": state["scheduled_pending"],
                    "account_ids": list(manager._trad_sim.ledger.accounts),
                    "fee_minor": manager.bank_config.transfer_fee_minor, "accepting_payments": manager.lab_mode == "individual",
                    "network_busy": manager.status in {"starting", "running", "warmup"},
                    "pending_payment": state["pending_individual_payment"]}

    @router.post("/payments", status_code=202)
    def send(req: CustomerPayment, authorization: str = Header(default="", max_length=128)):
        manager = get_manager()
        with manager._lock:
            account_id = customer(manager, authorization)
            return submit_and_run(manager, req, account_id, f"bank-{account_id}-{req.key}")

    @router.get("/payments/{payment_id}")
    def get_payment(payment_id: int, authorization: str = Header(default="", max_length=128)):
        manager = get_manager()
        with manager._lock:
            account_id = customer(manager, authorization)
            try:
                payment = manager.customer_payment_receipt(payment_id)
            except KeyError:
                raise HTTPException(404, "Payment not found.") from None
            if account_id not in (payment["sender"], payment["receiver"]):
                raise HTTPException(404, "Payment not found.")
            return payment if "attempt_count" in payment["sides"]["traditional"] else _customer_receipt(payment)

    return router
