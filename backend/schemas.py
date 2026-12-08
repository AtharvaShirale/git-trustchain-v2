"""Pydantic API and WebSocket schemas for TrustChain V2 backend."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

from trustchain.config.settings import BankConfig, MAX_MANUAL_ACCOUNTS

DEMO_ACCOUNT_LIMIT = BankConfig().n_companies + MAX_MANUAL_ACCOUNTS


SystemSide = Literal["traditional", "trustchain"]
SessionStatus = Literal[
    "ready",
    "starting",
    "warmup",
    "running",
    "paused",
    "stepping",
    "completed",
    "reset",
    "error",
]


class StartSessionRequest(BaseModel):
    scenario: Optional[str] = None
    seed: Optional[int] = Field(default=None, ge=1, le=999999)


class SpeedUpdateRequest(BaseModel):
    speed: float = Field(ge=0.25, le=20.0)


class ScenarioUpdateRequest(BaseModel):
    scenario: str
    seed: Optional[int] = Field(default=None, ge=1, le=999999)


class LabModeRequest(BaseModel):
    mode: Literal["individual", "continuous"]


class LabSessionRequest(BaseModel):
    session_id: str = Field(min_length=36, max_length=36)


class LabPaymentRequest(LabSessionRequest):
    key: str = Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    sender: int = Field(strict=True, ge=0, lt=DEMO_ACCOUNT_LIMIT)
    receiver: int = Field(strict=True, ge=0, lt=DEMO_ACCOUNT_LIMIT)
    amount_minor: int = Field(strict=True, ge=10_000, le=2_000_000)


class LabRunRequest(LabSessionRequest):
    target: Literal["payment", "trust", "prepare"]
    payment_id: Optional[int] = Field(default=None, ge=0)


class HealthResponse(BaseModel):
    release_commit: Optional[str] = None
    banking_database: Optional[Literal["not_configured", "checking", "unavailable", "connected", "checkpoint_present"]] = None
    local_banking: bool = False
    hosted_banking: bool = False
    status: str
    schema_version: str
    model_available: bool
    model_version: Optional[str] = None
    model_error: Optional[str] = None
    analytics_available: bool
    analytics_status: Optional[str] = None


class ConfigResponse(BaseModel):
    schema_version: str
    slot_duration_ms: float
    max_block_size: int
    arrival_rate_per_sec: float
    voting_deadline_ms: float
    warmup_windows: int
    warmup_attempts_target: int
    trust_ewma_alpha: float
    trust_floor: float
    scenarios: List[Dict[str, str]]
    speed_options: List[float]


class SessionControlResponse(BaseModel):
    session_id: str
    status: SessionStatus
    scenario: str
    seed: int
    speed: float
    current_slot: int
    message: str
