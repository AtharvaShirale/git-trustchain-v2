"""Unit tests for latency.py (Step 6 of Implementation Plan)."""

import pytest
import numpy as np
from validators.config import Config
from validators.registry import load_registry
from validators.latency import compute_latencies


def test_heaviness_scaling_double():
    config = Config()
    registry = load_registry(config=config)

    bad_day = np.zeros(registry.n_validators, dtype=bool)

    # Use identical seeds to verify exact scaling
    rng1 = np.random.default_rng(100)
    lat_w6 = compute_latencies(
        registry=registry,
        weight=6,
        congestion_mult=1.0,
        bad_day=bad_day,
        rng=rng1,
        config=config,
    )

    rng2 = np.random.default_rng(100)
    lat_w12 = compute_latencies(
        registry=registry,
        weight=12,
        congestion_mult=1.0,
        bad_day=bad_day,
        rng=rng2,
        config=config,
    )

    # Heaviness: clip(6/6, 1, 3) = 1.0; clip(12/6, 1, 3) = 2.0 -> exactly double
    assert np.allclose(lat_w12, 2.0 * lat_w6)


def test_heaviness_clipping():
    config = Config()
    registry = load_registry(config=config)
    bad_day = np.zeros(registry.n_validators, dtype=bool)

    rng1 = np.random.default_rng(100)
    lat_w3 = compute_latencies(registry, 3, 1.0, bad_day, rng1, config)  # 3/6 clipped to 1.0

    rng2 = np.random.default_rng(100)
    lat_w6 = compute_latencies(registry, 6, 1.0, bad_day, rng2, config)  # 6/6 = 1.0
    assert np.allclose(lat_w3, lat_w6)

    rng3 = np.random.default_rng(100)
    lat_w30 = compute_latencies(registry, 30, 1.0, bad_day, rng3, config) # 30/6 clipped to 3.0
    assert np.allclose(lat_w30, 3.0 * lat_w6)


def test_congestion_scaling_double():
    config = Config()
    registry = load_registry(config=config)
    bad_day = np.zeros(registry.n_validators, dtype=bool)

    rng1 = np.random.default_rng(200)
    lat_c1 = compute_latencies(registry, 6, 1.0, bad_day, rng1, config)

    rng2 = np.random.default_rng(200)
    lat_c2 = compute_latencies(registry, 6, 2.0, bad_day, rng2, config)

    assert np.allclose(lat_c2, 2.0 * lat_c1)


def test_bad_day_doubles_latency():
    config = Config()
    registry = load_registry(config=config)

    bad_day_off = np.zeros(registry.n_validators, dtype=bool)
    bad_day_on = np.ones(registry.n_validators, dtype=bool)

    rng1 = np.random.default_rng(300)
    lat_normal = compute_latencies(registry, 6, 1.0, bad_day_off, rng1, config)

    rng2 = np.random.default_rng(300)
    lat_badday = compute_latencies(registry, 6, 1.0, bad_day_on, rng2, config)

    assert np.allclose(lat_badday, 2.0 * lat_normal)


def test_type_speed_ratios():
    config = Config()
    registry = load_registry(config=config)
    bad_day = np.zeros(registry.n_validators, dtype=bool)

    # Average across several draws
    n_samples = 500
    all_latencies = []
    rng = np.random.default_rng(400)
    for _ in range(n_samples):
        lat = compute_latencies(registry, 6, 1.0, bad_day, rng, config)
        all_latencies.append(lat)

    mean_lat = np.mean(all_latencies, axis=0)

    honest_lat = np.mean(mean_lat[registry.is_honest])
    slow_lat = np.mean(mean_lat[registry.is_honest_unreliable_slow])
    lazy_lat = np.mean(mean_lat[registry.is_always_yes | registry.is_always_no])

    # Slow validators average about 5 times honest (~4 to 6)
    slow_ratio = slow_lat / honest_lat
    assert 4.0 <= slow_ratio <= 6.0

    # Lazy validators average about 0.7 times honest
    lazy_ratio = lazy_lat / honest_lat
    assert pytest.approx(lazy_ratio, abs=0.03) == 0.70
