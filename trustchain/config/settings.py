"""Centralized configuration and path resolution for TrustChain V2.

All resource paths resolve relative to the package root (never terminal CWD).
Public data paths and private simulation/training/evaluation paths are strictly
separated so runtime inference, Trust Engine, Proposer Selection, and the
public API never access hidden validator ground truth.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

# Module root: trustchain_v2/
MAX_MANUAL_ACCOUNTS = 16

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class PathConfig:
    """Centralized filesystem paths relative to PROJECT_ROOT."""

    root: Path = PROJECT_ROOT
    public_validators: Path = PROJECT_ROOT / "data" / "public" / "validators_public.csv"
    private_excel: Path = PROJECT_ROOT / "data" / "private" / "validator_properties.xlsx"
    train_labels: Path = PROJECT_ROOT / "data" / "private" / "labels" / "train_labels.csv"
    test_validator_ids: Path = PROJECT_ROOT / "data" / "private" / "labels" / "test_validator_ids.csv"
    sealed_answer_sheet: Path = PROJECT_ROOT / "data" / "private" / "sealed" / "answer_sheet.csv"
    sealed_sha256: Path = PROJECT_ROOT / "data" / "private" / "sealed" / "answer_sheet.csv.sha256"
    reference_v1_windows: Path = PROJECT_ROOT / "data" / "reference_v1" / "windows.parquet"
    reference_v1_rounds: Path = PROJECT_ROOT / "data" / "reference_v1" / "rounds.parquet"
    models_dir: Path = PROJECT_ROOT / "models"
    default_model_path: Path = PROJECT_ROOT / "models" / "trustchain_histgb_v2.joblib"
    outputs_dir: Path = PROJECT_ROOT / "outputs"
    experiments_dir: Path = PROJECT_ROOT / "outputs" / "experiments"
    diagnostics_dir: Path = PROJECT_ROOT / "outputs" / "diagnostics"


@dataclass(frozen=True)
class BankConfig:
    """Configuration for the 300-account banking ledger and request generator.

    All monetary quantities are internally tracked in exact integer minor units
    (1 simulated unit = 100 minor units, ``money_scale = 100``) to prevent
    floating-point drift in conservation checks, while preserving exact float
    values compatible with the original V1 BankConfig.
    """

    n_companies: int = 300
    target_company_id: int = 7  # Account 007 (XYZ)
    money_scale: int = 100      # 1 unit = 100 minor units (exact integer math)

    initial_balance: float = 10_000_000.0
    daily_income: float = 5_000_000.0
    daily_transfer_limit: float = 5_000_000.0
    transfer_fee: float = 10.0
    min_amount: float = 100.0
    max_amount: float = 20_000.0
    txs_per_day: int = 1_000    # Day-clock advances every 1,000 external requests

    p_invalid_general: float = 0.05
    p_invalid_company7: float = 0.15

    # Weight distribution (6 regular, 7 large, 8 batch, 9 batch+large)
    base_weight: int = 6
    p_batch: float = 0.10
    batch_extra_weight: int = 2
    p_large: float = 0.05
    large_extra_weight: int = 1

    @property
    def initial_balance_minor(self) -> int:
        return round(self.initial_balance * self.money_scale)

    @property
    def daily_income_minor(self) -> int:
        return round(self.daily_income * self.money_scale)

    @property
    def daily_transfer_limit_minor(self) -> int:
        return round(self.daily_transfer_limit * self.money_scale)

    @property
    def transfer_fee_minor(self) -> int:
        return round(self.transfer_fee * self.money_scale)

    @property
    def min_amount_minor(self) -> int:
        return round(self.min_amount * self.money_scale)

    @property
    def max_amount_minor(self) -> int:
        return round(self.max_amount * self.money_scale)


@dataclass(frozen=True)
class V2Config:
    """Master configuration for TrustChain V2 simulator, ML scorer, and Trust Engine."""

    schema_version: str = "2.0.0"
    seed: int = 42

    # Population & consensus
    n_validators: int = 1000
    n_companies: int = 300
    target_company_id: int = 7
    stake_scale: int = 1000
    quorum_numerator: int = 2
    quorum_denominator: int = 3

    # V2 slot timing & mempool (arrival rate & TTL calibrated on dev runs)
    slot_duration_ms: float = 12_000.0        # 12 simulated seconds per slot
    max_block_size: int = 100                 # Max transactions per block
    arrival_rate_per_sec: float = 7.5         # Calibrated steady Poisson rate (~90 req/slot < 93 cap)
    voting_deadline_ms: float = 650.0         # Calibrated D (Honest ~0.13% miss, Slow ~31.6% miss)
    check_time_per_tx_ms: float = 1.0         # Base validation check time per tx (ms)
    normal_proposer_build_ms: float = 50.0    # Base block assembly/broadcast time (ms)
    slow_proposer_extra_build_ms: float = 50.0  # Slow proposer total ~250-335 ms (~5-6.7x normal)
    max_tx_attempts: int = 6                  # Max undecided consensus attempts before expiry
    max_tx_age_slots: int = 60                # Max slots waiting in mempool before expiry (12 min)

    # Latency & environmental processes
    latency_noise_sigma: float = 0.20         # Locked per-slot noise (0.25 already in base_latency_ms)
    heaviness_ref: float = 6.0
    heaviness_min: float = 1.0
    heaviness_max: float = 3.0

    # Round-equivalent scaling for environmental processes:
    # ~96 external requests arrive per 12 s slot at 8 req/s (10 slots ~ 1000 attempts).
    txs_per_slot_equiv: int = 96
    n_regions: int = 10
    p_regional_outage_per_tx: float = 0.00002
    outage_len_min_tx: int = 100
    outage_len_max_tx: int = 1000
    p_bad_day_per_tx: float = 0.0002
    bad_day_len_min_tx: int = 50
    bad_day_len_max_tx: int = 300
    bad_day_error_mult: float = 3.0
    bad_day_error_cap: float = 0.20
    bad_day_latency_mult: float = 2.0
    p_congestion_per_tx: float = 0.0001
    congestion_len_min_tx: int = 100
    congestion_len_max_tx: int = 500
    congestion_mult_min: float = 1.5
    congestion_mult_max: float = 3.0

    # Observation windows & two-step bias detector
    window_size: int = 1000                   # 1,000 transaction voting attempts
    min_votes_window: int = 20
    min_company_votes: int = 20
    company_decay: float = 0.9
    peer_floor: float = 0.01
    bias_flag_threshold: float = 4.0
    bias_score_cap: float = 50.0
    p_val_clip_min: float = 1e-50
    p_val_clip_max: float = 1.0
    d_clip_min: float = 1e-9
    min_history_company_votes: int = 20       # Step-2 historical baseline sufficiency
    hist_weight_in_bias: float = 0.50         # Bounded additive historical boost weight

    # ML & Trust Engine
    warmup_windows: int = 12                  # Windows 0..11 stake-only
    warmup_prior_p_bad: float = 0.24          # Explicit Bad-240 population prior
    trust_ewma_alpha: float = 0.30            # EWMA smoothing alpha
    trust_floor: float = 0.05                 # Mandatory non-banning minimum trust
    cold_start_percentile: float = 25.0       # Newcomer cold-start percentile
    cold_start_pin_windows: int = 1           # Pin duration for mid-run joiners
    late_turn_fraction: float = 0.30          # Exogenous 30% transition progress

    # Exact 9-factor feature order
    base_features: Tuple[str, ...] = (
        "uptime",
        "latency_rel_mean",
        "latency_rel_p95",
        "approve_rate",
        "agree_accept",
        "agree_reject",
        "disagree_rate",
        "bias_score_max",
        "bias_n_flagged",
    )
    history_span: int = 3

    @property
    def history_features(self) -> Tuple[str, ...]:
        roll = tuple(f"{f}_roll{self.history_span}" for f in self.base_features)
        exp = tuple(f"{f}_expmean" for f in self.base_features)
        return self.base_features + roll + exp
