"""Unit tests for processes.py (Step 4 of Implementation Plan)."""

import pytest
import numpy as np
from validators.config import Config
from validators.registry import load_registry
from validators.processes import WorldProcesses, ProcessState


def test_long_run_availability():
    config = Config()
    registry = load_registry(config=config)

    # Disable outages to test pure Markov chain availability against base_availability
    proc = WorldProcesses(registry, config=config, seed=123, enable_outages=False)

    n_rounds = 5000
    online_counts = np.zeros(registry.n_validators, dtype=np.int64)

    for _ in range(n_rounds):
        state = proc.step(current_window=0)
        online_counts += state.online

    empirical_avail = online_counts / n_rounds
    # Compare mean across normal honest validators
    honest_mask = registry.is_honest
    expected_mean = np.mean(registry.base_availability[honest_mask])
    actual_mean = np.mean(empirical_avail[honest_mask])

    assert pytest.approx(actual_mean, abs=0.015) == expected_mean

    # Offline-type validators should have lower availability (~70%-90%)
    offline_mask = registry.is_honest_unreliable_offline
    actual_offline_mean = np.mean(empirical_avail[offline_mask])
    expected_offline_mean = np.mean(registry.base_availability[offline_mask])
    assert pytest.approx(actual_offline_mean, abs=0.03) == expected_offline_mean
    assert 0.70 <= actual_offline_mean <= 0.90


def test_regional_outage_takes_whole_region_offline():
    config = Config()
    registry = load_registry(config=config)
    proc = WorldProcesses(registry, config=config, seed=42)

    # Force an outage in region 3 for 50 rounds
    proc.outage_remaining[3] = 50

    state = proc.step(current_window=0)
    region_3_validators = (registry.region == 3)
    assert np.all(~state.online[region_3_validators])
    assert state.region_outage[3]


def test_bad_days_and_congestion():
    config = Config()
    registry = load_registry(config=config)
    proc = WorldProcesses(registry, config=config, seed=42)

    # Force bad day on validator 0 and congestion
    proc.bad_day_remaining[0] = 10
    proc.congestion_remaining = 10
    proc.current_congestion_mult = 2.5

    state = proc.step(current_window=0)
    assert state.bad_day[0]
    assert state.congestion_mult == 2.5
    assert proc.bad_day_remaining[0] == 9
    assert proc.congestion_remaining == 9


def test_process_stream_isolation():
    # Switching off one process should not perturb the availability chain random draws
    config = Config()
    registry = load_registry(config=config)

    proc1 = WorldProcesses(registry, config=config, seed=999, enable_outages=True)
    proc2 = WorldProcesses(registry, config=config, seed=999, enable_outages=False)

    for _ in range(50):
        s1 = proc1.step(current_window=0)
        s2 = proc2.step(current_window=0)
        # Chain online status must be identical
        assert np.array_equal(s1.chain_online, s2.chain_online)


def test_inactive_validator():
    config = Config()
    registry = load_registry(config=config)

    # Artificially set join_window of validator 5 to window 2
    registry.join_window[5] = 2

    proc = WorldProcesses(registry, config=config, seed=42)
    s0 = proc.step(current_window=0)
    assert not s0.active[5]
    assert not s0.online[5]

    s2 = proc.step(current_window=2)
    assert s2.active[5]
    # Reset back
    registry.join_window[5] = 0
