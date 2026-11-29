"""FastAPI REST & WebSocket Application for TrustChain V2."""

from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import json
import os
from typing import Optional
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from trustchain.config import BankConfig, PathConfig, V2Config
from trustchain.exports import sanitize_for_json
from backend.schemas import (
    ConfigResponse,
    HealthResponse,
    ScenarioUpdateRequest,
    SessionControlResponse,
    SpeedUpdateRequest,
    StartSessionRequest,
)
from backend.session_manager import SCENARIO_DEFINITIONS, SimulationSessionManager

_MANAGER: Optional[SimulationSessionManager] = None


def get_manager() -> SimulationSessionManager:
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = SimulationSessionManager(n_requests=40_000)
    return _MANAGER


@asynccontextmanager
async def lifespan(app: FastAPI):
    mgr = get_manager()
    mgr.set_event_loop(asyncio.get_running_loop())
    yield
    mgr._stop_worker()


app = FastAPI(
    title="TrustChain V2 Simulation & Research API",
    version="2.0.0",
    lifespan=lifespan,
)

def configure_cors(target_app: FastAPI) -> tuple[list[str], Optional[str]]:
    cors_raw = os.environ.get(
        "TRUSTCHAIN_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173,http://localhost:8000,http://127.0.0.1:8000,https://trust-chain-drab.vercel.app",
    )
    cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]
    cors_origin_regex = os.environ.get("TRUSTCHAIN_CORS_ORIGIN_REGEX", "").strip() or None
    target_app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_origin_regex=cors_origin_regex,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    return cors_origins, cors_origin_regex


configure_cors(app)


from pathlib import Path


def _resolve_analytics_file(filename: str) -> Path:
    paths = PathConfig()
    primary = paths.experiments_dir / filename
    if primary.exists():
        return primary
    return Path(__file__).resolve().parents[1] / "data" / "public" / "analytics" / filename


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    mgr = get_manager()
    mgr.reload_scorer_if_missing()
    analytics_file = _resolve_analytics_file("analytics_bundle.json")
    analytics_available = False
    analytics_status = None
    if analytics_file.exists():
        try:
            data = json.loads(analytics_file.read_text(encoding="utf-8"))
            analytics_available = True
            analytics_status = data.get("completion_status")
        except Exception:
            analytics_available = False
    return HealthResponse(
        status="ok",
        schema_version=V2Config().schema_version,
        model_available=mgr.scorer is not None,
        model_version=mgr.scorer.bundle.model_version if mgr.scorer else None,
        model_error=mgr.model_error,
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


@app.get("/api/session")
def get_session_snapshot():
    return get_manager().get_snapshot()


@app.post("/api/session/start", response_model=SessionControlResponse)
def start_session(req: Optional[StartSessionRequest] = None) -> SessionControlResponse:
    mgr = get_manager()
    try:
        res = mgr.start(
            scenario=req.scenario if req else None,
            seed=req.seed if req else None,
        )
        return SessionControlResponse(**res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/session/pause", response_model=SessionControlResponse)
def pause_session() -> SessionControlResponse:
    return SessionControlResponse(**get_manager().pause())


@app.post("/api/session/resume", response_model=SessionControlResponse)
def resume_session() -> SessionControlResponse:
    return SessionControlResponse(**get_manager().resume())


@app.post("/api/session/step", response_model=SessionControlResponse)
def step_session() -> SessionControlResponse:
    return SessionControlResponse(**get_manager().step_forward())


@app.post("/api/session/reset", response_model=SessionControlResponse)
def reset_session(req: Optional[StartSessionRequest] = None) -> SessionControlResponse:
    try:
        res = get_manager().reset(
            scenario=req.scenario if req else None,
            seed=req.seed if req else None,
        )
        return SessionControlResponse(**res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/session/speed", response_model=SessionControlResponse)
def update_speed(req: SpeedUpdateRequest) -> SessionControlResponse:
    return SessionControlResponse(**get_manager().set_speed(req.speed))


@app.post("/api/session/scenario", response_model=SessionControlResponse)
def update_scenario(req: ScenarioUpdateRequest) -> SessionControlResponse:
    try:
        res = get_manager().set_scenario(req.scenario, seed=req.seed)
        return SessionControlResponse(**res)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/validators")
def list_validators(
    system: str = Query("trustchain", pattern="^(traditional|trustchain)$"),
    search: str = "",
    region: Optional[int] = Query(default=None, ge=0, le=9),
    sort_by: str = "proposer_weight",
    descending: bool = True,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=250),
):
    return get_manager().get_validators(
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
    validator_id: int,
    system: str = Query("trustchain", pattern="^(traditional|trustchain)$"),
):
    try:
        return get_manager().get_validator_detail(validator_id=validator_id, system=system)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/transactions")
def list_transactions(
    system: str = Query("trustchain", pattern="^(traditional|trustchain)$"),
    status: str = "all",
    search: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=250),
):
    return get_manager().get_transactions(
        system=system,
        status_filter=status,
        search=search,
        page=page,
        page_size=page_size,
    )


@app.get("/api/transactions/{tx_id}")
def transaction_detail(
    tx_id: int,
    system: str = Query("trustchain", pattern="^(traditional|trustchain)$"),
):
    try:
        return get_manager().get_transaction_detail(tx_id=tx_id, system=system)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@app.get("/api/analytics")
def get_analytics():
    bundle_path = _resolve_analytics_file("analytics_bundle.json")
    if not bundle_path.exists():
        return {
            "available": False,
            "message": "Verified experiment outputs have not been generated yet. Run python scripts/run_experiments.py.",
        }
    data = json.loads(bundle_path.read_text(encoding="utf-8"))
    data["available"] = True
    scale_path = _resolve_analytics_file("scale_check_1m.json")
    if scale_path.exists():
        scale = json.loads(scale_path.read_text(encoding="utf-8"))
        data["scale_check"] = {
            "n_requests": scale.get("n_requests"),
            "elapsed_seconds": scale.get("elapsed_seconds"),
            "elapsed_minutes": scale.get("elapsed_minutes"),
            "peak_traced_gb": scale.get("peak_traced_gb"),
            "meets_time_target_under_60min": scale.get("meets_time_target_under_60min"),
            "meets_memory_target_under_4gb": scale.get("meets_memory_target_under_4gb"),
        }
    return sanitize_for_json(data)


@app.websocket("/ws/simulation")
async def simulation_websocket(websocket: WebSocket):
    await websocket.accept()
    mgr = get_manager()
    mgr.set_event_loop(asyncio.get_running_loop())
    mgr.register_ws(websocket)
    try:
        # Send authoritative snapshot immediately upon connect / reconnect
        await websocket.send_text(
            json.dumps(
                {
                    "type": "session_snapshot",
                    "schema_version": V2Config().schema_version,
                    **mgr.get_snapshot(),
                }
            )
        )
        while True:
            raw = await websocket.receive_text()
            try:
                cmd = json.loads(raw)
                action = cmd.get("action")
                if action == "ping":
                    await websocket.send_text(json.dumps({"type": "pong", "session_id": mgr.session_id}))
                elif action == "start":
                    mgr.start(scenario=cmd.get("scenario"), seed=cmd.get("seed"))
                elif action == "pause":
                    mgr.pause()
                elif action == "resume":
                    mgr.resume()
                elif action == "step":
                    mgr.step_forward()
                elif action == "reset":
                    mgr.reset(scenario=cmd.get("scenario"), seed=cmd.get("seed"))
                elif action == "speed" and "speed" in cmd:
                    mgr.set_speed(float(cmd["speed"]))
            except Exception as exc:
                await websocket.send_text(json.dumps({"type": "error", "message": str(exc)}))
    except WebSocketDisconnect:
        pass
    finally:
        mgr.unregister_ws(websocket)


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
