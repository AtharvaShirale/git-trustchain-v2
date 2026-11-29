"""Configuration parameters for TrustChain Validator Module.
All constants, default thresholds, paths, and hyperparameters are centralized here.
"""

from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class Config:
    # Run & Window settings
    run_length: int = 1_000_000
    window_size: int = 1000
    seed: int = 42

    # Network & Population settings
    n_validators: int = 1000
    n_companies: int = 300
    target_company_id: int = 7  # XYZ
    stake_scale: int = 1000     # Integer arithmetic: round(stake * 1000)

    # Consensus quorum settings: 2/3 of total active stake
    quorum_numerator: int = 2
    quorum_denominator: int = 3

    # Latency parameters
    latency_noise_sigma: float = 0.20  # LogNormal(0, 0.20)
    heaviness_ref: float = 6.0
    heaviness_min: float = 1.0
    heaviness_max: float = 3.0

    # Regional outage parameters
    n_regions: int = 10
    p_regional_outage: float = 0.00002
    outage_len_min: int = 100
    outage_len_max: int = 1000

    # Bad day parameters
    p_bad_day: float = 0.0002
    bad_day_len_min: int = 50
    bad_day_len_max: int = 300
    bad_day_error_mult: float = 3.0
    bad_day_error_cap: float = 0.20
    bad_day_latency_mult: float = 2.0

    # Congestion parameters
    p_congestion: float = 0.0001
    congestion_len_min: int = 100
    congestion_len_max: int = 500
    congestion_mult_min: float = 1.5
    congestion_mult_max: float = 3.0

    # Metrics Recorder & Bias Score parameters
    min_votes_window: int = 20
    min_company_votes: int = 20
    company_decay: float = 0.9
    peer_floor: float = 0.01
    bias_flag_threshold: float = 4.0
    p_val_clip_min: float = 1e-50
    p_val_clip_max: float = 1.0
    d_clip_min: float = 1e-9

    # Trust system parameters
    trust_floor: float = 0.05
    trust_cold_start_percentile: float = 25.0
    trust_smoothing_alpha: float = 0.3

    # Stand-in Bank parameters (development only)
    fake_bank_p_invalid_general: float = 0.05
    fake_bank_p_invalid_company7: float = 0.15
    fake_bank_simple_weight: int = 6
    fake_bank_p_batch: float = 0.10
    fake_bank_batch_extra_weight: int = 2
    fake_bank_p_large: float = 0.05
    fake_bank_large_extra_weight: int = 1

    # Standard feature column order (9 factors)
    feature_names: Tuple[str, ...] = (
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

    # Public validator columns
    public_columns: Tuple[str, ...] = (
        "validator_id",
        "stake",
        "join_window",
        "region",
    )

    # File paths
    excel_path: str = "data/validator_properties.xlsx"
    sealed_dir: str = "sealed"
    output_dir: str = "outputs"
