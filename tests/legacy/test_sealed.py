"""Unit tests for sealed.py (Step 10 of Implementation Plan)."""

import pytest
import os
import pandas as pd
from validators.config import Config
from validators.registry import load_registry
from validators.sealed import (
    create_sealed_answer_sheet,
    create_public_validators,
    verify_sealed_answer_sheet,
)


def test_sealed_answer_sheet_creation_and_hash(tmp_path):
    config = Config()
    registry = load_registry(config=config)

    sealed_dir = tmp_path / "sealed"
    csv_path, h = create_sealed_answer_sheet(registry, out_dir=str(sealed_dir), config=config)

    assert os.path.exists(csv_path)
    sha_path = str(sealed_dir / "answer_sheet.csv.sha256")
    assert os.path.exists(sha_path)

    # Verification function should return True
    assert verify_sealed_answer_sheet(csv_path, sha_path)

    # Inspect contents
    df = pd.read_csv(csv_path)
    assert len(df) == 1000
    expected_cols = [
        "validator_id",
        "behavior_type",
        "stake",
        "bias_target",
        "bias_direction",
        "bias_strength",
        "turn_fraction",
        "error_rate",
        "is_bad_200",
        "is_bad_240",
    ]
    assert list(df.columns) == expected_cols
    assert df["is_bad_200"].sum() == 200
    assert df["is_bad_240"].sum() == 240


def test_public_validators_file(tmp_path):
    config = Config()
    registry = load_registry(config=config)

    pub_path = str(tmp_path / "validators_public.csv")
    out = create_public_validators(registry, out_path=pub_path, config=config)

    assert os.path.exists(out)
    df = pd.read_csv(out)
    assert list(df.columns) == ["validator_id", "stake", "join_window", "region"]
    assert len(df) == 1000
