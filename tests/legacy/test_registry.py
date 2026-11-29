"""Unit tests for registry.py (Step 2 of Implementation Plan)."""

import pytest
import numpy as np
import pandas as pd
from validators.config import Config
from validators.registry import load_registry, get_public_validators, ValidatorRegistry


def test_registry_loading():
    config = Config()
    registry = load_registry(config=config)

    assert isinstance(registry, ValidatorRegistry)
    assert registry.n_validators == 1000
    assert len(registry.validator_id) == 1000
    assert np.array_equal(registry.validator_id, np.arange(1000))


def test_registry_type_counts():
    config = Config()
    registry = load_registry(config=config)

    assert np.sum(registry.is_honest) == 760
    assert np.sum(registry.is_honest_unreliable_offline) == 20
    assert np.sum(registry.is_honest_unreliable_slow) == 20
    assert np.sum(registry.is_biased) == 100
    assert np.sum(registry.is_always_yes) == 50
    assert np.sum(registry.is_always_no) == 50

    assert np.sum(registry.is_bad_200) == 200
    assert np.sum(registry.is_bad_240) == 240


def test_registry_stake_shares():
    config = Config()
    registry = load_registry(config=config)

    bad_200_stake = np.sum(registry.stake[registry.is_bad_200])
    bad_200_share = bad_200_stake / registry.total_stake

    # Plan requirement: bad-200 stake share between 0.15 and 0.30 (~22.6%)
    assert 0.15 <= bad_200_share <= 0.30
    assert pytest.approx(bad_200_share, rel=1e-2) == 0.2263


def test_registry_late_turners():
    config = Config()
    registry = load_registry(config=config)

    late_turners = registry.turn_fraction == 0.30
    assert np.sum(late_turners) == 20
    # All late turners must be biased
    assert np.all(registry.is_biased[late_turners])


def test_public_validators_table():
    config = Config()
    registry = load_registry(config=config)
    public_df = get_public_validators(registry)

    # Done when: the checks pass and the public table has exactly four columns
    assert list(public_df.columns) == ["validator_id", "stake", "join_window", "region"]
    assert len(public_df) == 1000
    assert not public_df.isnull().any().any()


def test_missing_column_raises_error(tmp_path):
    # Test that missing a required column raises ValueError
    bad_df = pd.DataFrame({
        "validator_id": np.arange(1000),
        "stake": np.ones(1000),
    })
    bad_file = tmp_path / "bad_validators.xlsx"
    bad_df.to_excel(bad_file, index=False)

    with pytest.raises(ValueError, match="Missing required columns"):
        load_registry(excel_path=str(bad_file))
