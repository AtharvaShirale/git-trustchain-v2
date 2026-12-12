"""Old pool-padding helper. NOT called by the engine any more.

Voting now uses only the sealed validator rows (ids 0..999), so the pool does
not need padding. This module is kept for any manual/debug use only.

Original purpose: extend the validator_properties.xlsx pool when it is too small.

The existing sealed rows (ids 0..999) are never modified. When the current
validator pool is smaller than TARGET_POOL_SIZE, additional rows are appended
with auto-incremented ids, 0..9 regions, and stake drawn from a lognormal
distribution matched to the existing pool.

This makes region-based nearest selection produce different participant sets
for different senders, so the PoS vs TrustChain comparison is meaningful.
"""

from __future__ import annotations

import math
import random
from pathlib import Path
from typing import Any, Dict, List, Optional

from core.engine import ValidatorStore, _PRIVATE_DIR, _style_header, ensure_xlsx_header


TARGET_POOL_SIZE = 4000
_STAKE_LOG_MEAN = 6.377
_STAKE_LOG_STD = 1.037
_REGIONS = 10


def bootstrap_validatorsIfNeeded(store: ValidatorStore, rng_seed: int = 20260205) -> Dict[str, Any]:
    """Ensure the validator pool is at least TARGET_POOL_SIZE by appending new rows.

    Returns a summary of what was added (or that nothing was added).
    """
    current = len(store.all_ids())
    if current >= TARGET_POOL_SIZE:
        return {"added": 0, "total": current, "action": "none"}

    rng = random.Random(rng_seed)
    start_id = store.max_id() + 1
    if start_id < 0:
        start_id = 0

    # generate region-balanced set: assign each new id a region in round-robin
    # across 0..9 so every region has plenty of validators
    new_rows: List[tuple] = []
    id_counter = start_id
    while len(store.all_ids()) + len(new_rows) < TARGET_POOL_SIZE:
        region = id_counter % _REGIONS
        # lognormal stake, clipped to a sensible range
        log_stake = rng.gauss(_STAKE_LOG_MEAN, _STAKE_LOG_STD)
        stake = math.exp(log_stake)
        stake = max(10.0, min(stake, 20000.0))
        new_rows.append((id_counter, "", stake, region))
        id_counter += 1

    # write them to the xlsx
    _append_rows(store.prop_path, new_rows)

    # refresh store
    store._reload()

    return {"added": len(new_rows), "total": len(store.all_ids()), "start_id": start_id}


def _append_rows(prop_path: Path, rows: List[tuple]) -> None:
    """Append rows to the validator_properties.xlsx (id, join_window, stake, region, ...)."""
    import openpyxl

    ensure_xlsx_header(prop_path)
    wb = openpyxl.load_workbook(prop_path, data_only=False)
    ws = wb.active
    for row in rows:
        vid, join_window, stake, region = row
        ws.append([vid, join_window, stake, region, 0.0, "", "", "", "", "", "", "", "", "", "", "", "", "", ""])
    _style_header(ws)
    wb.save(prop_path)


def sample_existing_stake_distribution(store: ValidatorStore) -> Dict[str, float]:
    """Return a quick summary of the existing stake distribution for logging/debug."""
    stakes = [store.get(vid)["stake"] for vid in store.all_ids() if store.get(vid)]
    if not stakes:
        return {"n": 0, "min": 0, "median": 0, "max": 0, "mean": 0}
    s = sorted(stakes)
    n = len(s)
    return {
        "n": n,
        "min": s[0],
        "p10": s[n // 10] if n >= 10 else s[0],
        "median": s[n // 2] if n >= 2 else s[0],
        "p90": s[n * 9 // 10] if n >= 10 else s[-1],
        "max": s[-1],
        "mean": sum(s) / n,
    }
