"""FastAPI REST & WebSocket Application for TrustChain V2."""

from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import secrets
from threading import Lock
from urllib.parse import urlsplit
from typing import Annotated, Optional
from fastapi import Path as PathParam
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from trustchain.config import BankConfig, V2Config
from trustchain.exports import sanitize_for_json
from backend.schemas import (
    ConfigResponse,
    DEMO_ACCOUNT_LIMIT,
    HealthResponse,
    LabModeRequest,
    LabPaymentRequest,
    LabRunRequest,
    LabSessionRequest,
    ScenarioUpdateRequest,
    SessionControlResponse,
    SpeedUpdateRequest,
    StartSessionRequest,
)
from backend.demo_bank import admin_secret, bank_enabled, bank_router, limit_login, require_bank_transport
from backend.banking_store import BankingUnavailable, configured_hosted_journal, configured_journal
from backend.durable_banking import DurableBanking
from backend.hosted_bank_policy import (
    HostedConcurrencyLimit, authenticate_hosted_operator, hosted_configured, hosted_origin, hosted_requested,
)
from backend.session_manager import SCENARIO_DEFINITIONS, SimulationSessionManager
from backend.research_sessions import ResearchSessions
from trustchain.ml.scorer import OfflineTrustScorer
from trustchain.validators import load_world_registry

_MANAGER: Optional[SimulationSessionManager] = None
_LOOP = None
_ASSET_LOAD = Lock()


@lru_cache(maxsize=1)
def _load_runtime_assets():
    cfg = V2Config()
    try:
        scorer = OfflineTrustScorer.load(config=cfg)
        error = None
    except Exception as exc:
        scorer = None
        error = f"Trained model unavailable ({type(exc).__name__})."
    return load_world_registry(config=cfg), scorer, error


def runtime_assets():
    with _ASSET_LOAD:
        return _load_runtime_assets()


def new_manager():
    manager = SimulationSessionManager(adaptive_payments=True, assets=runtime_assets())
    if _LOOP is not None:
        manager.set_event_loop(_LOOP)
    return manager


def new_bank():
    try:
        _SESSIONS.report_bank_progress("Connecting to the Banking database.")
        assets = runtime_assets()
        journal = configured_hosted_journal() if hosted_requested() else configured_journal()
        manager = DurableBanking(journal, assets, progress=_SESSIONS.report_bank_progress)
    except Exception:
        raise BankingUnavailable("The saved Banking network could not be opened safely.") from None
    if _LOOP is not None:
        manager.set_event_loop(_LOOP)
    return manager


def verify_render_database():
    try:
        journal = configured_hosted_journal() if hosted_requested() else configured_journal(migrate=False)
        try:
            return journal.probe()
        finally:
            journal.close()
    except Exception:
        # Do not expose provider errors, connection parameters or identifiers.
        return "unavailable"


_SESSIONS = ResearchSessions(
    new_manager, capacity=2 if os.getenv("TRUSTCHAIN_LOCAL_SECOND_SLOT") == "1" and not hosted_requested() else 1,
    bank_factory=new_bank,
)


def get_manager() -> SimulationSessionManager:
    manager = _MANAGER or _SESSIONS.protected_manager()
    if manager is None:
        raise HTTPException(401, "Open the protected Banking session first.")
    if isinstance(manager, DurableBanking):
        manager.attest()
    return manager


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _LOOP
    _LOOP = asyncio.get_running_loop()
    _SESSIONS.resume()
    app.state.banking_database = None
    jobs = []
    if os.environ.get("RENDER", "").lower() == "true":
        app.state.banking_database = "not_configured"
        if os.environ.get("TRUSTCHAIN_DATABASE_URL", "").strip():
            app.state.banking_database = "checking"

            async def check_database():
                app.state.banking_database = await asyncio.to_thread(verify_render_database)

            jobs.append(asyncio.create_task(check_database()))
    async def reap_idle():
        while True:
            await asyncio.sleep(15)
            await asyncio.to_thread(_SESSIONS.reap)
    jobs.append(asyncio.create_task(reap_idle()))
    try:
        yield
    finally:
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await asyncio.to_thread(_SESSIONS.clear)
        _LOOP = None


app = FastAPI(
    title="TrustChain V2 Simulation & Research API",
    version="2.0.0",
    lifespan=lifespan,
)

@app.exception_handler(BankingUnavailable)
async def banking_unavailable(_request: Request, exc: BankingUnavailable):
    return JSONResponse({"detail": str(exc)}, status_code=503, headers={"Cache-Control": "no-store"})


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    errors = [{key: error[key] for key in ("loc", "msg", "type")} for error in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422, headers={"Cache-Control": "no-store"})


def configure_cors(target_app: FastAPI) -> tuple[list[str], Optional[str]]:
    cors_raw = os.environ.get(
        "TRUSTCHAIN_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173,http://localhost:8000,http://127.0.0.1:8000,https://trust-chain-drab.vercel.app",
    )
    cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]
    cors_origin_regex = os.environ.get("TRUSTCHAIN_CORS_ORIGIN_REGEX", "").strip() or None
    if os.environ.get("RENDER", "").lower() == "true":
        cors_origins = [origin for origin in cors_origins if origin.startswith("https://")]
        cors_origin_regex = None
    if hosted_requested():
        if hosted_configured():
            cors_origins = [hosted_origin()]
        cors_origin_regex = None
        target_app.add_middleware(HostedConcurrencyLimit)
    target_app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_origin_regex=cors_origin_regex,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )
    return cors_origins, cors_origin_regex


ws_origins, ws_origin_regex = configure_cors(app)


def _resolve_analytics_file(filename: str) -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "public" / "analytics" / filename


def _corrected_analytics_dir() -> Path:
    return _resolve_analytics_file("v2.1")


@lru_cache(maxsize=4)
def _read_published_json(path: Path, modified_ns: int):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("An Analytics artifact must be a JSON object.")
    return data


def _published_json(path: Path):
    return _read_published_json(path, path.stat().st_mtime_ns)


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    _, scorer, model_error = runtime_assets()
    analytics_file = _corrected_analytics_dir() / "analytics_bundle.json"
    analytics_available = False
    analytics_status = None
    if analytics_file.exists():
        try:
            data = _published_json(analytics_file)
            analytics_available = True
            analytics_status = data.get("completion_status")
        except Exception:
            analytics_available = False
    return HealthResponse(
        status="ok",
        banking_database=getattr(app.state, "banking_database", None),
        release_commit=release if re.fullmatch(r"[0-9a-f]{40}", release := os.getenv("RENDER_GIT_COMMIT", "")) else None,
        local_banking=bank_enabled() and not hosted_requested(),
        hosted_banking=hosted_configured() and (
            os.environ.get("RENDER", "").lower() != "true"
            or getattr(app.state, "banking_database", None) == "checkpoint_present"
        ),
        schema_version=V2Config().schema_version,
        model_available=scorer is not None,
        model_version=scorer.bundle.model_version if scorer else None,
        model_error=model_error,
        analytics_available=analytics_available,
        analytics_status=analytics_status,
    )


@app.get("/api/config", response_model=ConfigResponse)
def public_config() -> ConfigResponse:
    cfg = V2Config()
    return ConfigResponse(
        schema_version=cfg.schema_version,
        slot_duration_ms=cfg.slot_duration_ms,
        max_block_size=cfg.max_block_size,
        arrival_rate_per_sec=cfg.arrival_rate_per_sec,
        voting_deadline_ms=cfg.voting_deadline_ms,
        warmup_windows=cfg.warmup_windows,
        warmup_attempts_target=cfg.warmup_windows * cfg.window_size,
        trust_ewma_alpha=cfg.trust_ewma_alpha,
        trust_floor=cfg.trust_floor,
        scenarios=SCENARIO_DEFINITIONS,
        speed_options=[0.5, 1.0, 2.0, 5.0, 10.0],
    )


def authorize_bank(request: Request, response: Response, authorization: str):
    if bank_enabled() or hosted_requested():
        require_bank_transport(request)
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Administrator access is required." if bank_enabled() else "Claim the live session to continue.")
    manager = get_manager()
    if not manager.authorize(authorization[7:]):
        raise HTTPException(status_code=401, detail="Administrator access is required.")
    response.headers["Cache-Control"] = "no-store"
    return manager


def session_owner(request: Request, response: Response, authorization: str = Header(default="", max_length=128)):
    manager = authorize_bank(request, response, authorization)
    managed = manager is not _MANAGER
    if managed:
        _SESSIONS.pin_bank(manager)
    try:
        yield manager
    finally:
        if managed:
            _SESSIONS.unpin_bank()


def bearer(authorization: str) -> str:
    return authorization[7:] if authorization.startswith("Bearer ") else ""


def require_research_origin(request: Request):
    if request.headers.get("origin") and not allowed_websocket_origin(request):
        raise HTTPException(403, "Use an approved TrustChain website.")


@app.post("/api/research/claim")
def claim_research(request: Request, response: Response, authorization: str = Header(default="", max_length=128)):
    require_research_origin(request)
    response.headers["Cache-Control"] = "no-store"
    return {"token": _SESSIONS.claim(bearer(authorization))}


@app.delete("/api/research/session", status_code=204)
def release_research(request: Request, authorization: str = Header(default="", max_length=128)):
    require_research_origin(request)
    _SESSIONS.release(bearer(authorization))


def live_manager(request: Request, response: Response, authorization: str = Header(default="", max_length=128)):
    token = bearer(authorization)
    response.headers["Cache-Control"] = "no-store"
    manager = _SESSIONS.lookup(token, pin=True)
    if manager is None:
        if request.headers.get("x-trustchain-network") == "research":
            raise HTTPException(401, "This research session expired.")
        yield from session_owner(request, response, authorization)
        return
    try:
        require_research_origin(request)
        yield manager
    finally:
        _SESSIONS.unpin(token)


LiveManager = Annotated[SimulationSessionManager, Depends(live_manager)]


@app.post("/api/session/claim")
def claim_session(request: Request, response: Response, authorization: str = Header(default="", max_length=128),
                  x_trustchain_admin: str = Header(default="", max_length=256), defer: bool = False):
    prior = bearer(authorization)
    manager = _MANAGER or _SESSIONS.protected_manager()
    if hosted_requested():
        require_bank_transport(request)
        if manager is None or not manager.authorize(prior):
            authenticate_hosted_operator(x_trustchain_admin)
    elif bank_enabled():
        require_bank_transport(request)
        if (manager is None or not manager.authorize(prior)) and not secrets.compare_digest(
            x_trustchain_admin.encode("utf-8"), admin_secret().encode("utf-8")
        ):
            raise HTTPException(401, "Enter the local administrator code.")
    elif _MANAGER is None:
        return claim_research(request, response, authorization)
    if isinstance(manager, DurableBanking) and not manager.usable:
        _SESSIONS.release_bank(manager)
        manager = None
    manager = manager or _SESSIONS.protected_manager(create=True, defer=defer)
    token = manager.claim(prior, preserve_session=True)
    if token is None:
        raise HTTPException(status_code=409, detail="The live simulator is in use by another browser.")
    if isinstance(manager, DurableBanking):
        manager.resume_pending_payment()
    response.headers["Cache-Control"] = "no-store"
    return {"token": token}


def open_customer(account, digest, *, defer=False):
    manager = _SESSIONS.protected_manager()
    if manager is not None and manager.usable:
        manager.attest()
        return manager
    try:
        if hosted_requested():
            journal = configured_hosted_journal()
        else:
            journal = configured_journal(migrate=not defer)
        try:
            stored = journal.verifier(account)
        finally:
            journal.close()
    except Exception:
        raise BankingUnavailable("Banking sign-in is temporarily unavailable.") from None
    if not secrets.compare_digest(stored or "0" * 64, digest) or stored is None:
        raise HTTPException(401, "The account number or private code is invalid.")
    if manager is not None:
        _SESSIONS.release_bank(manager)
    return _SESSIONS.protected_manager(create=True, defer=defer)


app.include_router(bank_router(get_manager, session_owner, open_customer))


@app.post("/api/bank/admin/logout", status_code=204)
def logout_banking_admin(request: Request, response: Response, authorization: str = Header(default="", max_length=128)):
    manager = authorize_bank(request, response, authorization)
    manager.revoke_admin(bearer(authorization))


@app.delete("/api/bank/admin/session", status_code=204)
def end_banking_session(request: Request, response: Response,
                        authorization: str = Header(default="", max_length=128)):
    _SESSIONS.release_bank(authorize_bank(request, response, authorization))


@app.get("/api/session")
def get_session_snapshot(manager: LiveManager):
    return manager.get_snapshot()


@app.post("/api/session/start", response_model=SessionControlResponse)
def start_session(manager: LiveManager, req: Optional[StartSessionRequest] = None) -> SessionControlResponse:
    mgr = manager
    try:
        res = mgr.start(
            scenario=req.scenario if req else None,
            seed=req.seed if req else None,
        )
        return SessionControlResponse(**res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/session/pause", response_model=SessionControlResponse)
def pause_session(manager: LiveManager) -> SessionControlResponse:
    return SessionControlResponse(**manager.pause())


@app.post("/api/session/resume", response_model=SessionControlResponse)
def resume_session(manager: LiveManager) -> SessionControlResponse:
    return SessionControlResponse(**manager.resume())


@app.post("/api/session/step", response_model=SessionControlResponse)
def step_session(manager: LiveManager) -> SessionControlResponse:
    return SessionControlResponse(**manager.step_forward())


@app.post("/api/session/reset", response_model=SessionControlResponse)
def reset_session(manager: LiveManager, req: Optional[StartSessionRequest] = None) -> SessionControlResponse:
    try:
        res = manager.reset(
            scenario=req.scenario if req else None,
            seed=req.seed if req else None,
        )
        return SessionControlResponse(**res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/session/speed", response_model=SessionControlResponse)
def update_speed(manager: LiveManager, req: SpeedUpdateRequest) -> SessionControlResponse:
    return SessionControlResponse(**manager.set_speed(req.speed))


@app.post("/api/session/scenario", response_model=SessionControlResponse)
def update_scenario(manager: LiveManager, req: ScenarioUpdateRequest) -> SessionControlResponse:
    try:
        res = manager.set_scenario(req.scenario, seed=req.seed)
        return SessionControlResponse(**res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/validators")
def list_validators(
    manager: LiveManager,
    system: str = Query("trustchain", pattern="^(traditional|trustchain)$"),
    search: str = "",
    region: Optional[int] = Query(default=None, ge=0, le=9),
    sort_by: str = "proposer_weight",
    descending: bool = True,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=250),
):
    return manager.get_validators(
        system=system,
        search=search,
        region=region,
        sort_by=sort_by,
        descending=descending,
        page=page,
        page_size=page_size,
    )


@app.get("/api/validators/{validator_id}")
def validator_detail(
    manager: LiveManager,
    validator_id: int,
    system: str = Query("trustchain", pattern="^(traditional|trustchain)$"),
):
    try:
        return manager.get_validator_detail(validator_id=validator_id, system=system)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/transactions")
def list_transactions(
    manager: LiveManager,
    system: str = Query("trustchain", pattern="^(traditional|trustchain)$"),
    status: str = "all",
    search: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=250),
):
    return manager.get_transactions(
        system=system,
        status_filter=status,
        search=search,
        page=page,
        page_size=page_size,
    )


@app.get("/api/transactions/{tx_id}")
def transaction_detail(
    manager: LiveManager,
    tx_id: int,
    system: str = Query("trustchain", pattern="^(traditional|trustchain)$"),
):
    try:
        return manager.get_transaction_detail(tx_id=tx_id, system=system)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/lab")
def lab_state(manager: LiveManager):
    return manager.get_lab_state()


@app.post("/api/lab/mode")
def lab_mode(manager: LiveManager, req: LabModeRequest):
    try:
        return manager.set_lab_mode(req.mode)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/lab/end")
def lab_end(manager: LiveManager, req: LabSessionRequest):
    try:
        return manager.end_lab(req.session_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/lab/payments", status_code=202)
def lab_payment(manager: LiveManager, req: LabPaymentRequest):
    try:
        with manager._lock:
            if manager.has_customer_account(req.sender):
                raise HTTPException(403, "Use the customer payment portal for a customer-controlled sender.")
            payment_id = manager.submit_payment(req.session_id, req.key, req.sender, req.receiver, req.amount_minor)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"id": payment_id}


@app.get("/api/lab/payment-submission")
def payment_submission(manager: LiveManager, session_id: str = Query(min_length=36, max_length=36),
                       key: str = Query(min_length=8, max_length=100)):
    with manager._lock:
        if session_id != manager.session_id:
            raise HTTPException(409, "The payment belongs to a previous session.")
        payment_id = manager.payment_submission_id(key)
        return {"id": payment_id}


@app.post("/api/lab/run")
def lab_run(manager: LiveManager, req: LabRunRequest):
    try:
        return manager.run_lab(req.session_id, req.target, req.payment_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/lab/accounts/{account_id}")
def lab_account(
    manager: LiveManager,
    account_id: Annotated[int, PathParam(ge=0, lt=DEMO_ACCOUNT_LIMIT)],
    session_id: str = Query(min_length=36, max_length=36),
):
    try:
        return manager.get_lab_account(session_id, account_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Account unavailable in this payment lab.") from None


@app.get("/api/lab/payments/{payment_id}")
def lab_receipt(manager: LiveManager, payment_id: int, session_id: str = Query(min_length=36, max_length=36)):
    try:
        return manager.get_payment(payment_id, session_id=session_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Payment not found.") from None


@app.get("/api/lab/payments/{payment_id}/validators")
def lab_votes(
    manager: LiveManager,
    payment_id: int,
    session_id: str = Query(min_length=36, max_length=36),
    system: str = Query(pattern="^(traditional|trustchain)$"),
    attempt: int = Query(ge=0, le=5),
    offset: int = Query(default=0, ge=0, lt=1000),
):
    try:
        return manager.get_payment_votes(payment_id, system, attempt, offset, session_id=session_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Payment attempt not found.") from None


@app.get("/api/analytics")
def get_analytics(version: Annotated[Optional[str], Query(pattern=r"^2\.[01]$")] = None):
    if version != "2.0":
        engine_version = "2.1"
        corrected = _corrected_analytics_dir()
        bundle_path = corrected / "analytics_bundle.json"
        scale_path = corrected / "scale_check_1m.json"
    else:
        engine_version = "2.0"
        bundle_path = _resolve_analytics_file("analytics_bundle.json")
        scale_path = _resolve_analytics_file("scale_check_1m.json")
    if not bundle_path.exists():
        return {
            "available": False,
            "engine_version": engine_version,
            "message": "The published experiment bundle is unavailable.",
        }
    try:
        data = _published_json(bundle_path).copy()
    except (OSError, ValueError):
        return {"available": False, "engine_version": engine_version,
                "message": f"The published V{engine_version} experiment bundle could not be read."}
    data["available"] = True
    data["engine_version"] = engine_version
    try:
        scale = _published_json(scale_path)
    except (OSError, ValueError):
        data.pop("scale_check", None)
        data["scale_check_status"] = f"The published V{engine_version} scale summary is unavailable."
    else:
        data["scale_check"] = {
            "n_requests": scale.get("n_requests"),
            "elapsed_seconds": scale.get("elapsed_seconds"),
            "elapsed_minutes": scale.get("elapsed_minutes"),
            "peak_traced_gb": scale.get("peak_traced_gb"),
            "meets_time_target_under_60min": scale.get("meets_time_target_under_60min"),
            "meets_memory_target_under_4gb": scale.get("meets_memory_target_under_4gb"),
        }
    return sanitize_for_json(data)


def allowed_websocket_origin(websocket: WebSocket) -> bool:
    origin = websocket.headers.get("origin")
    if not origin:
        return False
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return False
    if parsed.scheme in {"http", "https"} and parsed.netloc == websocket.headers.get("host"):
        return True
    return origin in ws_origins or bool(ws_origin_regex and re.fullmatch(ws_origin_regex, origin))


@app.websocket("/ws/simulation")
async def simulation_websocket(websocket: WebSocket):
    protocols = websocket.scope.get("subprotocols", [])
    if not allowed_websocket_origin(websocket) or len(protocols) != 2 or protocols[0] != "trustchain" or len(protocols[1]) != 43:
        await websocket.close(code=1008)
        return
    token = protocols[1]
    mgr = await asyncio.to_thread(_SESSIONS.lookup, token)
    research = mgr is not None
    if not research:
        try:
            if bank_enabled() or hosted_requested():
                require_bank_transport(websocket)
            mgr = await asyncio.to_thread(get_manager)
        except (HTTPException, BankingUnavailable):
            await websocket.close(code=1008)
            return
    mgr.set_event_loop(asyncio.get_running_loop())
    queue = asyncio.Queue(maxsize=4)
    snapshot = await asyncio.to_thread(mgr.register_ws, queue, token)
    if snapshot is None:
        await websocket.close(code=1008)
        return
    await websocket.accept(subprotocol="trustchain")

    async def authorized():
        if research and await asyncio.to_thread(_SESSIONS.lookup, token) is not mgr:
            return False
        return await asyncio.to_thread(mgr.authorize, token, touch=False)

    async def send_updates():
        while True:
            raw = await queue.get()
            if not await authorized():
                await websocket.close(code=1008)
                return
            await asyncio.wait_for(websocket.send_text(raw), timeout=5)

    try:
        await websocket.send_json({"type": "session_snapshot", **snapshot})
        sender = asyncio.create_task(send_updates())
        async def receive():
            while True:
                try:
                    raw = await asyncio.wait_for(websocket.receive_text(), timeout=30)
                except TimeoutError:
                    if not await authorized():
                        await websocket.close(code=1008)
                        return
                    continue
                try:
                    ping = len(raw) <= 64 and json.loads(raw) == {"action": "ping"}
                except (ValueError, RecursionError):
                    ping = False
                if not ping or not await authorized():
                    await websocket.close(code=1008)
                    return
                if research:
                    await asyncio.to_thread(_SESSIONS.lookup, token, activity=True)
                if not queue.full():
                    queue.put_nowait(json.dumps({"type": "pong", "session_id": mgr.session_id}))
        receiver = asyncio.create_task(receive())
        done, tasks = await asyncio.wait((sender, receiver), return_when=asyncio.FIRST_COMPLETED)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for task in done:
            task.result()
    except (WebSocketDisconnect, TimeoutError, RuntimeError):
        pass
    finally:
        await asyncio.to_thread(mgr.unregister_ws, queue)


_DIST_DIR = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if os.environ.get("TRUSTCHAIN_SERVE_FRONTEND", "").strip() == "1" and _DIST_DIR.exists():
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    _ASSETS_DIR = _DIST_DIR / "assets"
    if _ASSETS_DIR.exists():
        app.mount("/assets", StaticFiles(directory=str(_ASSETS_DIR)), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path == "api" or full_path.startswith("ws/"):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (_DIST_DIR / full_path).resolve()
        dist_root = _DIST_DIR.resolve()
        if full_path and candidate.is_file() and str(candidate).startswith(str(dist_root)):
            return FileResponse(str(candidate))
        return FileResponse(str(dist_root / "index.html"))
else:
    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def root_status():
        return {"service": "TrustChain V2 API", "status": "ok", "health": "/api/health"}
