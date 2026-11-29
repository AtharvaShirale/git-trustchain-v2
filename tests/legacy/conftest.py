"""Pytest bootstrap for legacy V1 unit and contract tests inside trustchain_v2.

Maps the standalone V1 modules in ``trustchain/legacy/`` onto their original
top-level import names (``validators``, ``bank``, ``score_validators``,
``check_scores``) and resolves standalone V2 package paths without modifying
any legacy test logic or assertions.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path
import shutil
import sys
import pytest

from trustchain.config import PathConfig

PATHS = PathConfig()
LEGACY_DIR = PATHS.root / "trustchain" / "legacy"

if str(LEGACY_DIR) not in sys.path:
    sys.path.insert(0, str(LEGACY_DIR))

# Alias legacy top-level module names cleanly
sys.modules.setdefault("bank", importlib.import_module("trustchain.legacy.bank_v1"))
sys.modules.setdefault("score_validators", importlib.import_module("trustchain.legacy.score_validators_v1"))
sys.modules.setdefault("check_scores", importlib.import_module("trustchain.legacy.check_scores_v1"))

import validators as _v1_pkg  # noqa: E402
import validators.config as _v1_cfg  # noqa: E402
import validators.registry as _v1_reg  # noqa: E402
import score_validators as _v1_scorer  # noqa: E402

# Point legacy defaults to self-contained trustchain_v2/data/ resources
_v1_scorer.PACKAGE_ROOT = PATHS.private_excel.parent
_orig_load_registry = _v1_reg.load_registry


def _compat_load_registry(excel_path=None, config=None):
    if excel_path is None and (config is None or config.excel_path == "data/validator_properties.xlsx"):
        excel_path = str(PATHS.private_excel)
    return _orig_load_registry(excel_path=excel_path, config=config)


_v1_reg.load_registry = _compat_load_registry
_v1_pkg.load_registry = _compat_load_registry


@pytest.fixture(autouse=True, scope="module")
def _legacy_repo_env(request, tmp_path_factory):
    """Provide standalone TRUSTCHAIN_REPO resolution for bank and scorer V1 tests."""
    old_env = os.environ.get("TRUSTCHAIN_REPO")
    mod_name = request.module.__name__
    if mod_name.endswith("test_bank_v1"):
        os.environ["TRUSTCHAIN_REPO"] = str(LEGACY_DIR)
    elif mod_name.endswith("test_scorer_v1"):
        fake_repo = tmp_path_factory.mktemp("legacy_v1_repo")
        win_target = fake_repo / "outputs" / "sample_experiment" / "windows.parquet"
        win_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PATHS.reference_v1_windows, win_target)
        os.environ["TRUSTCHAIN_REPO"] = str(fake_repo)
    yield
    if old_env is None:
        os.environ.pop("TRUSTCHAIN_REPO", None)
    else:
        os.environ["TRUSTCHAIN_REPO"] = old_env
