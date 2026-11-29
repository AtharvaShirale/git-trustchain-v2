"""Pydantic API and WebSocket schemas for TrustChain V2 backend."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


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


class HealthResponse(BaseModel):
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
