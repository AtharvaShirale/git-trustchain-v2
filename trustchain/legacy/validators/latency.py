"""Latency module for TrustChain.
Computes simulated response times (in ms) for all validators on a transaction,
incorporating transaction heaviness, network congestion, log-normal jitter,
individual speed multipliers, and bad day slowdowns.
"""

from typing import Optional
import numpy as np

from .config import Config
from .registry import ValidatorRegistry


def compute_latencies(
    registry: ValidatorRegistry,
    weight: int,
    congestion_mult: float,
    bad_day: np.ndarray,
    rng: np.random.Generator,
    config: Optional[Config] = None,
) -> np.ndarray:
    """Compute response times (ms) for all validators.
    
    Formula:
      heaviness = clip(weight / 6, 1, 3)
      noise ~ LogNormal(0, 0.20)
      latency = base_latency_ms * congestion_mult * noise * latency_multiplier
                * (2.0 if bad_day else 1.0) * heaviness
    """
    cfg = config or registry.config
    n = registry.n_validators

    # Heaviness factor
    heaviness = float(np.clip(weight / cfg.heaviness_ref, cfg.heaviness_min, cfg.heaviness_max))

    # Log-normal noise: LogNormal(0, sigma)
    noise = rng.lognormal(mean=0.0, sigma=cfg.latency_noise_sigma, size=n)

    # Bad day slowdown multiplier (x2.0)
    bad_day_mult = np.where(bad_day, cfg.bad_day_latency_mult, 1.0)

    # Overall latency
    latencies = (
        registry.base_latency_ms
        * congestion_mult
        * noise
        * registry.latency_multiplier
        * bad_day_mult
        * heaviness
    )

    return latencies
