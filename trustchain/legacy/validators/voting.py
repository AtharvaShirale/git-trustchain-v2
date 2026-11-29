"""Voting module for TrustChain.
Computes vectorized decisions for all 1000 validators per transaction,
incorporating honest mistakes, lazy behaviors, bad days, and company bias.
"""

from typing import Optional
import numpy as np

from .config import Config
from .registry import ValidatorRegistry


def compute_votes(
    registry: ValidatorRegistry,
    truth_valid: bool,
    sender: int,
    receiver: int,
    round_no: int,
    planned_run: int,
    bad_day: np.ndarray,
    rng: np.random.Generator,
    config: Optional[Config] = None,
) -> np.ndarray:
    """Compute boolean votes for all validators.
    
    True = YES (approve), False = NO (reject).
    
    Vectorized logic:
    1. Error rate adjusted for bad day (tripled, capped at 0.20)
    2. Honest vote: truth_valid flipped with probability eps
    3. Lazy validators override truth (always_yes -> True, always_no -> False)
    4. Target company bias activates if round_no >= turn_fraction * planned_run
       and transaction involves bias_target.
    5. When bias hits:
       - direction > 0 (+1): approve (True)
       - direction < 0 (-1): reject (False)
    """
    cfg = config or registry.config
    n = registry.n_validators

    # 1. Effective error rate per validator
    err = registry.error_rate
    eps = np.where(
        bad_day,
        np.minimum(cfg.bad_day_error_mult * err, cfg.bad_day_error_cap),
        err,
    )

    # 2. Draw flip random variable
    u_flip = rng.random(n)
    flip = u_flip < eps

    # 3. Honest base vote
    vote = np.full(n, truth_valid, dtype=bool) ^ flip

    # 4. Lazy validators override
    vote = np.where(registry.is_always_yes, True, vote)
    vote = np.where(registry.is_always_no, False, vote)

    # 5. Company bias logic
    involved = (registry.bias_target == sender) | (registry.bias_target == receiver)
    turn_round = (registry.turn_fraction * planned_run).astype(np.int64)
    bias_active_time = round_no >= turn_round
    bias_on = registry.bias_enabled & bias_active_time & involved

    u_bias = rng.random(n)
    hit = bias_on & (u_bias < registry.bias_strength)

    # Apply directional bias
    # direction > 0: approve (True); direction < 0: reject (False)
    vote = np.where(
        hit & (registry.bias_direction > 0),
        True,
        np.where(
            hit & (registry.bias_direction < 0),
            False,
            vote,
        ),
    )

    return vote
