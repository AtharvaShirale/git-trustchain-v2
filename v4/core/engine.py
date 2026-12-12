"""TrustChain simulation engine with file-based persistence and stake-weighted voting.

Self-contained trust-model simulation for the bank/ Flask app.
Uses a persisted JSON file so transaction history survives restarts.

Voter model (per transaction):
- Only the first 1000 sealed validators (ids 0..999) are eligible voters. Extra
  rows in the workbook (signups, old bootstrap rows) keep their balance but do
  not vote.
- Participants = sender's nearest validators by region distance, including sender,
  selected until >= 1000 participants are chosen (including whole same-distance groups).
- Each participant has raw_stake (from validator_properties.xlsx) and trust
  (shared per-account trust store, account id == v-id).
- PoS tallies raw_stake; TrustChain tallies raw_stake * trust.
- The plain PoS tally is a REFERENCE SIMULATION: it never decides a transaction.
  TrustChain alone settles transfers; PoS is compared with it after the fact.
- Null voters are excluded from both numerator and denominator.
        - 2/3 (66.66%) yes/no thresholds; third outcome is "Null" when neither side reaches 2/3.

- All outcomes (accepted/rejected/Null) are recorded and visible.
"""

from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .ml_bundle import EXPECTED_SKLEARN, install_offline_module_aliases

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_HERE = Path(__file__).resolve().parent.parent
_DATA_DIR = _HERE / "data"
_PRIVATE_DIR = _DATA_DIR / "private"
_MODEL_PATH = _HERE / "models" / "trustchain_v4.joblib"
_PUB_VALIDATORS = _DATA_DIR / "public" / "validators_public.csv"
_PUBLIC_NAMES = _DATA_DIR / "public" / "bank_names.txt"
_PROP_PATH = _DATA_DIR / "private" / "validator_properties.xlsx"
# Only the sealed validator rows (ids 0..999) take part in voting. Rows added
# after that (signups, old bootstrap padding) have no behaviour data.
_SEALED_VALIDATOR_COUNT = 1000
_PERSIST_PATH = _HERE / "data" / "tx_history.json"
_NAMES_PATH = _HERE / "data" / "account_names.json"

# ---------------------------------------------------------------------------
# Config objects the server reads from BankState
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BankConfig:
    n_companies: int = 300
    target_company_id: int = 7
    money_scale: int = 100
    initial_balance: float = 10_000_000.0
    daily_income: float = 5_000_000.0
    daily_transfer_limit: float = 5_000_000.0
    transfer_fee: float = 10.0
    min_amount: float = 100.0
    max_amount: float = 20_000.0
    txs_per_day: int = 1_000
    p_invalid_general: float = 0.05
    p_invalid_company7: float = 0.15
    base_weight: int = 6
    p_batch: float = 0.10
    batch_extra_weight: int = 2
    p_large: float = 0.05
    large_extra_weight: int = 1


@dataclass(frozen=True)
class V2Config:
    schema_version: str = "2.0.0"
    n_validators: int = 1000
    n_companies: int = 300
    target_company_id: int = 7
    stake_scale: int = 1000
    quorum_numerator: int = 2
    quorum_denominator: int = 3
    slot_duration_ms: float = 12_000.0
    max_block_size: int = 100
    arrival_rate_per_sec: float = 7.5
    voting_deadline_ms: float = 650.0
    check_time_per_tx_ms: float = 1.0
    normal_proposer_build_ms: float = 50.0
    slow_proposer_extra_build_ms: float = 50.0
    max_tx_attempts: int = 6
    max_tx_age_slots: int = 60
    latency_noise_sigma: float = 0.20
    heaviness_ref: float = 6.0
    heaviness_min: float = 1.0
    heaviness_max: float = 3.0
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
    window_size: int = 1000
    min_votes_window: int = 20
    min_company_votes: int = 20
    company_decay: float = 0.9
    peer_floor: float = 0.01
    bias_flag_threshold: float = 4.0
    bias_score_cap: float = 50.0
    p_val_clip_min: float = 1e-50
    p_val_clip_max: float = 1.0
    d_clip_min: float = 1e-9
    min_history_company_votes: int = 20
    hist_weight_in_bias: float = 0.50
    warmup_windows: int = 12
    warmup_prior_p_bad: float = 0.24
    trust_ewma_alpha: float = 0.30
    trust_floor: float = 0.05
    cold_start_percentile: float = 70.0
    cold_start_pin_windows: int = 1
    late_turn_fraction: float = 0.30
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
    nota_conversion_percent: float = 1.0


@dataclass(frozen=True)
class TxStatus:
    SUBMITTED: str = "submitted"
    WAITING: str = "waiting"
    INCLUDED: str = "included"
    ACCEPTED: str = "accepted"
    REJECTED: str = "rejected"
    UNDECIDED: str = "undecided"
    COMMITTED: str = "committed"
    EXPIRED: str = "expired"


@dataclass(frozen=True)
class CheckFailureReason:
    NONE: str = "none"
    INVALID_SIGNATURE: str = "invalid_signature"
    SENDER_INACTIVE: str = "sender_inactive"
    NONCE_MISMATCH: str = "nonce_mismatch"
    INSUFFICIENT_BALANCE: str = "insufficient_balance"
    RECEIVER_INACTIVE: str = "receiver_inactive"
    DAILY_LIMIT_EXCEEDED: str = "daily_limit_exceeded"
    DUPLICATE_TX: str = "duplicate_tx"
    INVALID_PARTIES: str = "invalid_parties"
    INVALID_AMOUNT: str = "invalid_amount"


# ---------------------------------------------------------------------------
# Validator store (stake + region) from validator_properties.xlsx
# ---------------------------------------------------------------------------


class ValidatorStore:
    """Per-validator raw_stake and region, loaded from validator_properties.xlsx.

    Validator ids are the same as account ids in the shared trust model.
    New signups append rows to the xlsx; the store reloads when asked.
    """

    def __init__(self, prop_path: Path) -> None:
        self.prop_path = prop_path
        self._by_id: Dict[int, Dict[str, Any]] = {}
        # Median base latency of the sealed pool. Relative latency features are
        # measured against this value, as in the training data.
        self._latency_ref: float = 0.0
        self._reload()

    def _reload(self) -> None:
        self._by_id = {}
        self._latency_ref = 0.0
        if not self.prop_path.exists():
            return
        try:
            import openpyxl
        except Exception:
            return
        try:
            wb = openpyxl.load_workbook(self.prop_path, read_only=True, data_only=True)
        except Exception:
            return
        ws = wb.active
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        if not rows:
            return
        header = tuple(str(h).strip() if h is not None else "" for h in rows[0])
        i_id = header.index("validator_id")
        i_stake = header.index("stake")
        i_region = header.index("region")
        i_balance = header.index("balance") if "balance" in header else -1
        i_role = header.index("behavior_type")
        i_avail = header.index("base_availability") if "base_availability" in header else -1
        i_err = header.index("error_rate") if "error_rate" in header else -1
        i_lat = header.index("base_latency_ms") if "base_latency_ms" in header else -1
        i_latmul = header.index("latency_multiplier") if "latency_multiplier" in header else -1
        i_bias = header.index("bias_enabled") if "bias_enabled" in header else -1
        i_strength = header.index("bias_strength") if "bias_strength" in header else -1

        def _num(row: Tuple[Any, ...], idx: int, default: float) -> float:
            if idx < 0 or row[idx] is None:
                return default
            try:
                return float(row[idx])
            except (TypeError, ValueError):
                return default

        for row in rows[1:]:
            if not row or row[i_id] is None:
                continue
            try:
                vid = int(row[i_id])
            except (TypeError, ValueError):
                continue
            stake = float(row[i_stake]) if row[i_stake] is not None else 0.0
            region = int(row[i_region]) if row[i_region] is not None else 0
            balance = float(row[i_balance]) if i_balance >= 0 and row[i_balance] is not None else 0.0
            self._by_id[vid] = {
                "stake": stake,
                "region": region,
                "balance": balance,
                "behavior_type": row[i_role],
                # Behaviour columns (sealed validators only). Missing values
                # fall back to the population-neutral defaults.
                "base_availability": _num(row, i_avail, 0.99),
                "error_rate": _num(row, i_err, 0.02),
                "base_latency_ms": _num(row, i_lat, 0.0),
                "latency_multiplier": _num(row, i_latmul, 1.0),
                "bias_enabled": bool(row[i_bias]) if i_bias >= 0 else False,
                "bias_strength": _num(row, i_strength, 0.0),
            }

        latencies = [
            self._by_id[vid]["base_latency_ms"]
            for vid in self._by_id
            if 0 <= vid < _SEALED_VALIDATOR_COUNT
            and self._by_id[vid]["base_latency_ms"] > 0
        ]
        if latencies:
            latencies.sort()
            mid = len(latencies) // 2
            self._latency_ref = (
                latencies[mid]
                if len(latencies) % 2
                else 0.5 * (latencies[mid - 1] + latencies[mid])
            )

    def behavior_features(self, vid: int) -> Dict[str, float]:
        """Turn the workbook behaviour columns into the 5 static model features.

        - ``uptime``: planned availability (``base_availability``).
        - ``latency_rel_mean``: base latency relative to the pool median, times
          the validator's latency multiplier.
        - ``latency_rel_p95``: the mean scaled by the training-set p95/mean ratio.
        - ``bias_score_max`` / ``bias_n_flagged``: a bias proxy from
          ``bias_enabled`` and ``bias_strength``, on the training 0..50 scale.
        """
        row = self._by_id.get(vid, {})
        latency = float(row.get("base_latency_ms", 0.0) or 0.0)
        multiplier = float(row.get("latency_multiplier", 1.0) or 1.0)
        ref = self._latency_ref or 101.0
        rel_mean = (latency / ref) * multiplier if latency > 0 else 1.1
        rel_p95 = rel_mean * 1.44  # training p95/mean ratio ~ 1.58 / 1.10
        uptime = float(row.get("base_availability", 0.99) or 0.99)
        strength = float(row.get("bias_strength", 0.0) or 0.0) if row.get("bias_enabled") else 0.0
        bias_score = min(50.0, 50.0 * max(0.0, min(1.0, strength)))
        return {
            "uptime": max(0.0, min(1.0, uptime)),
            "latency_rel_mean": rel_mean,
            "latency_rel_p95": rel_p95,
            "bias_score_max": bias_score,
            "bias_n_flagged": 1.0 if bias_score > 4.0 else 0.0,
        }

    def get(self, vid: int) -> Optional[Dict[str, Any]]:
        return self._by_id.get(vid)

    def all_ids(self) -> List[int]:
        return sorted(self._by_id.keys())

    def max_id(self) -> int:
        if not self._by_id:
            return -1
        return max(self._by_id.keys())

    def appendnew(self, vid: int, name: str, balance: float, stake: float, region: int) -> None:
        """Append a new validator row to the xlsx and refresh the in-memory store."""
        import openpyxl
        from openpyxl.styles import Font

        ensure_xlsx_header(self.prop_path)
        wb = openpyxl.load_workbook(self.prop_path, data_only=False)
        ws = wb.active
        ws.append([vid, "", stake, region, balance, "", "", "", "", "", "", "", "", "", "", "", ""])
        _style_header(ws)
        wb.save(self.prop_path)
        self._reload()


def _style_header(ws) -> None:
    from openpyxl.styles import Font

    for cell in ws[1]:
        cell.font = Font(bold=True)


def ensure_xlsx_header(prop_path: Path) -> None:
    """Create the xlsx with the expected header if it does not exist yet."""
    import openpyxl
    from openpyxl.styles import Font

    if prop_path.exists():
        return
    _PRIVATE_DIR.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(
        [
            "validator_id",
            "join_window",
            "stake",
            "region",
            "balance",
            "behavior_type",
            "availability_class",
            "base_availability",
            "recover_prob",
            "down_prob",
            "error_rate",
            "base_latency_ms",
            "latency_multiplier",
            "bias_enabled",
            "bias_target",
            "bias_direction",
            "bias_strength",
            "turn_tx",
        ]
    )
    for cell in ws[1]:
        cell.font = Font(bold=True)
    wb.save(prop_path)


# ---------------------------------------------------------------------------
# TrustModel - real implementation (unchanged semantics, shared per-account trust)
# ---------------------------------------------------------------------------


class TrustModel:
    """Per-account trust scoring with cold-start base scores and EWMA updates.

    Shared across the PoS and TrustChain voter model: account id == v-id.
    """

    def __init__(self, cfg: V2Config, bank_cfg: BankConfig):
        self.cfg = cfg
        self.bank_cfg = bank_cfg
        # Per-account: {account_id: {"trust": float, "tx_count": int, "base_score": float}}
        self._scores: Dict[int, Dict[str, Any]] = {}
        # Once a trust value has been stored for an account (by signup, override,
        # or after a real transaction), use that stored value instead of the
        # first-vote default, even if tx_count is still 0.
        self._trust_stored: Dict[int, bool] = {}
        self._next_tx_id: int = 1

        # --- ML model state (bundled HistGradientBoosting bundle) ---
        # Loaded lazily on first use. ``_ml_tried`` stops repeated failed loads.
        self._ml_bundle: Any = None
        self._ml_tried: bool = False
        self._ml_error: Optional[str] = None
        self._ml_version: Optional[str] = None
        # Static behaviour features per account (availability, latency, bias).
        self._behavior: Dict[int, Dict[str, float]] = {}
        # How many accounts got a real ML score in the last trust update.
        self._last_ml_scored: int = 0
        # Per-account vote counters used to build the 27 model features.
        self._vote_stats: Dict[int, Dict[str, int]] = {}
        # Per-account recent base-feature snapshots (last 3 for roll3).
        self._feat_hist: Dict[int, List[Dict[str, float]]] = {}
        # Per-account expanding sums and counts for the expmean features.
        self._feat_sum: Dict[int, Dict[str, float]] = {}
        self._feat_n: Dict[int, int] = {}

    def debug_dump(self) -> dict:
        return {
            "scores": self._scores,
            "trust_stored": self._trust_stored,
            "next_tx_id": self._next_tx_id,
        }

    # -- base score -------------------------------------------------------
    def _compute_base_score_from_population(self, account_id: int) -> float:
        """Cold-start base score for accounts with no stored trust yet."""
        if account_id == 17:
            return 0.55
        if account_id == 31:
            return 0.50
        return 0.70

    def _ensure_account(self, account_id: int) -> Dict[str, Any]:
        if account_id not in self._scores:
            base = self._compute_base_score_from_population(account_id)
            self._scores[account_id] = {
                "trust": base,
                "tx_count": 0,
                "base_score": base,
            }
            self._trust_stored[account_id] = True
        return self._scores[account_id]

    def mark_trust_stored(self, account_id: int) -> None:
        """Record that a real trust value is now stored for this account.

        Used when trust is set by signup, by external override during probing,
        or after the first transaction, so voter_trust uses the stored value.
        """
        self._trust_stored[account_id] = True

    # -- first-vote trust default -----------------------------------------
    def first_vote_trust_default(self) -> float:
        """Default trust for a validator with no stored trust yet.

        max(70th percentile of all stored trust scores descending, 0.7).
        """
        if not self._scores:
            return 0.7
        trusts = sorted([a["trust"] for a in self._scores.values()], reverse=True)
        if not trusts:
            return 0.7
        idx = int(self.cfg.cold_start_percentile / 100.0 * (len(trusts) - 1))
        idx = max(0, min(idx, len(trusts) - 1))
        percentile_value = trusts[idx]
        return max(percentile_value, 0.7)

    # -- p_bad ------------------------------------------------------------
    def _get_p_bad(self, account_id: int, tx_seed: int) -> float:
        """Probability this account's transaction is 'bad'.

        Capped at 0.5. Varies per transaction seed so repeated sends from the
        same account can produce different outcomes.
        """
        acct = self._ensure_account(account_id)
        base = acct["base_score"]

        rng = random.Random(tx_seed + account_id * 7)
        jitter = rng.random() * 0.25 - 0.125  # +/- 0.125
        p = base + jitter

        p = min(p, 0.5)
        p = max(p, 0.05)
        return p

    # -- ML feature tracking + scoring -----------------------------------
    def _ensure_ml(self) -> bool:
        """Load the bundled ML model once. Return True when it is usable."""
        if self._ml_bundle is not None:
            return True
        if self._ml_tried:
            return False
        self._ml_tried = True
        try:
            # The joblib stores classes under ``trustchain.ml.scorer`` names.
            # Register the self-contained copies when that package is absent.
            install_offline_module_aliases()
            import joblib

            self._ml_bundle = joblib.load(getattr(self, "model_file", _MODEL_PATH))
            self._ml_version = getattr(self._ml_bundle, "model_version", None)
            self._ml_error = None
        except Exception as exc:  # keep the app running, but report the reason
            self._ml_bundle = None
            self._ml_error = f"{type(exc).__name__}: {exc}"
        return self._ml_bundle is not None

    def set_behavior(self, account_id: int, feats: Optional[Dict[str, float]]) -> None:
        """Store static behaviour features for an account."""
        if feats:
            self._behavior[int(account_id)] = dict(feats)

    def ml_status(self) -> Dict[str, Any]:
        """Load the model and verify it with one real prediction."""
        import sklearn

        available = self._ensure_ml()
        output: Optional[float] = None
        verified = False
        if available:
            try:
                output = self.model_output(-1)  # neutral row, no votes
                verified = output is not None and 0.0 <= output <= 1.0
                if verified:
                    self._ml_error = None
            except Exception as exc:
                self._ml_error = f"prediction failed: {type(exc).__name__}: {exc}"
        bundle_features = len(getattr(self._ml_bundle, "feature_names", ()) or ())
        expected = (getattr(self._ml_bundle, "metadata", {}) or {}).get("sklearn_version", EXPECTED_SKLEARN)
        return {
            "model_available": bool(available),
            "model_verified": bool(verified),
            "model_output": output,
            "model_error": self._ml_error,
            "model_version": self._ml_version,
            "model_features": bundle_features,
            "sklearn_version": sklearn.__version__,
            "sklearn_expected": expected,
            "sklearn_version_match": sklearn.__version__ == expected,
        }

    # Population-neutral base features used before an account has votes and for
    # fields the bank engine does not model (latency, bias). These are close to
    # the training-set means so the model never sees an out-of-distribution row.
    _NEUTRAL_FEATURES: Dict[str, float] = {
        "uptime": 0.99,
        "latency_rel_mean": 1.1,
        "latency_rel_p95": 1.58,
        "approve_rate": 0.938,
        "agree_accept": 0.995,
        "agree_reject": 0.996,
        "disagree_rate": 0.005,
        "bias_score_max": 0.0,
        "bias_n_flagged": 0.0,
    }

    # Pseudo-counts that keep a single vote close to the training-set means.
    # Without this the model sees rare one-vote rows and gives unstable output.
    _FEATURE_PRIOR_WEIGHT: float = 25.0

    def _base_features(self, account_id: int) -> Dict[str, float]:
        """Build the 9 base features from this account's live vote history.

        Rates are smoothed toward the training-set means so a brand-new account
        is not treated as an out-of-distribution row by the model.
        """
        stats = self._vote_stats.get(account_id)
        feats = dict(self._NEUTRAL_FEATURES)
        # Real availability / latency / bias values replace the neutral ones.
        feats.update(self._behavior.get(account_id, {}))
        if not stats:
            return feats
        yes, no, null = stats["yes"], stats["no"], stats["null"]
        decided = yes + no
        total = decided + null
        w = self._FEATURE_PRIOR_WEIGHT
        if total > 0:
            feats["approve_rate"] = (yes + self._NEUTRAL_FEATURES["approve_rate"] * w) / (total + w)
        if decided > 0:
            feats["agree_accept"] = (
                stats["agree_accept"] + self._NEUTRAL_FEATURES["agree_accept"] * w
            ) / (decided + w)
            feats["disagree_rate"] = (
                stats["disagree"] + self._NEUTRAL_FEATURES["disagree_rate"] * w
            ) / (decided + w)
        if no > 0:
            feats["agree_reject"] = (
                stats["agree_reject"] + self._NEUTRAL_FEATURES["agree_reject"] * w
            ) / (no + w)
        return feats

    def record_votes(self, votes: List[dict], outcome: str) -> None:
        """Record one transaction's votes for ML feature tracking.

        Updates per-account vote counters and appends a base-feature snapshot
        so roll3 / expmean features stay causal (past + current only).
        """
        for v in votes:
            vid = int(v.get("v_id", -1))
            if vid < 0:
                continue
            s = self._vote_stats.setdefault(
                vid,
                {
                    "yes": 0,
                    "no": 0,
                    "null": 0,
                    "agree_accept": 0,
                    "agree_reject": 0,
                    "disagree": 0,
                },
            )
            vote = v.get("vote")
            if vote == "yes":
                s["yes"] += 1
                if outcome == "accepted":
                    s["agree_accept"] += 1
                else:
                    s["disagree"] += 1
            elif vote == "no":
                s["no"] += 1
                if outcome == "rejected":
                    s["agree_reject"] += 1
                else:
                    s["disagree"] += 1
            else:
                s["null"] += 1

            self._append_snapshot(vid, self._base_features(vid))

    def _append_snapshot(self, account_id: int, feats: Dict[str, float]) -> None:
        hist = self._feat_hist.setdefault(account_id, [])
        hist.append(dict(feats))
        if len(hist) > 3:
            hist.pop(0)
        sums = self._feat_sum.setdefault(account_id, {k: 0.0 for k in feats})
        for k, value in feats.items():
            sums[k] = sums.get(k, 0.0) + value
        self._feat_n[account_id] = self._feat_n.get(account_id, 0) + 1

    def _feature_row(self, account_id: int) -> List[float]:
        """Build one 27-feature row in the order stored in the bundle."""
        bundle = self._ml_bundle
        base = self._base_features(account_id)
        hist = self._feat_hist.get(account_id, [])
        sums = self._feat_sum.get(account_id, {})
        n = max(1, self._feat_n.get(account_id, 0))

        row: List[float] = []
        for name in bundle.feature_names:
            if name.endswith("_roll3"):
                key = name[: -len("_roll3")]
                row.append(
                    sum(h.get(key, self._NEUTRAL_FEATURES.get(key, 0.0)) for h in hist) / len(hist)
                    if hist
                    else base.get(key, self._NEUTRAL_FEATURES.get(key, 0.0))
                )
            elif name.endswith("_expmean"):
                key = name[: -len("_expmean")]
                row.append(
                    sums.get(key, 0.0) / n
                    if sums
                    else base.get(key, self._NEUTRAL_FEATURES.get(key, 0.0))
                )
            else:
                row.append(base.get(name, self._NEUTRAL_FEATURES.get(name, 0.0)))
        return row

    def model_output(self, account_id: int) -> Optional[float]:
        """Run the bundled ML model for one account. Return None on failure."""
        outs = self.model_outputs([account_id])
        return outs[0] if outs else None

    def model_outputs(self, account_ids: List[int]) -> List[Optional[float]]:
        """Run one batched model prediction for all accounts.

        The model predicts ``p_bad = P(unreliable)``. Trust rises when the
        account looks reliable, so the output used in the running mean is
        ``1 - p_bad``. Returns None per account when scoring fails.
        """
        if not account_ids:
            return []
        if not self._ensure_ml():
            return [None] * len(account_ids)
        try:
            import numpy as np

            rows = [self._feature_row(int(aid)) for aid in account_ids]
            matrix = np.asarray(rows, dtype=np.float64)
            p_bad = self._ml_bundle.predict_p_bad(matrix)
            self._ml_error = None
            return [max(0.0, min(1.0, 1.0 - float(p))) for p in p_bad]
        except Exception as exc:
            self._ml_error = f"prediction failed: {type(exc).__name__}: {exc}"
            return [None] * len(account_ids)

    # -- trust update -----------------------------------------------------
    def update_trust_many(
        self,
        account_ids: List[int],
        outcome: str,
        tx_seed: int,
    ) -> int:
        """Update trust for every account after it votes once.

        trust_n = (model_output_n + saved_{n-1} * (n-1)) / n

        One batched ML prediction supplies ``model_output_n`` for all accounts.
        If the model cannot score, the code falls back to 1.0 for accepted,
        0.0 for rejected and 0.5 for Null. Returns the number of accounts that
        received a real ML score.
        """
        ids = list(dict.fromkeys(int(a) for a in account_ids if int(a) >= 0))
        if not ids:
            self._last_ml_scored = 0
            return 0

        outputs = self.model_outputs(ids)
        scored = sum(1 for out in outputs if out is not None)

        for account_id, model_out in zip(ids, outputs):
            acct = self._ensure_account(account_id)
            n = acct["tx_count"] + 1  # new count after this tx
            if model_out is None:
                if outcome == "accepted":
                    model_out = 1.0
                elif outcome == "rejected":
                    model_out = 0.0
                else:
                    model_out = 0.5  # Null
            saved = acct["trust"]
            new_trust = (model_out + saved * (n - 1)) / n
            acct["trust"] = max(new_trust, self.cfg.trust_floor)
            acct["tx_count"] = n

        self._last_ml_scored = scored
        return scored

    def update_trust_after_tx(
        self,
        account_id: int,
        outcome: str,
        tx_seed: int,
    ) -> int:
        """Update one account's trust. Kept for callers that update one at a time."""
        return self.update_trust_many([account_id], outcome, tx_seed)

    # -- accessors --------------------------------------------------------
    @property
    def base_score(self) -> float:
        return 0.7

    def get_trust(self, account_id: int) -> float:
        return self._ensure_account(account_id)["trust"]

    def get_tx_count(self, account_id: int) -> int:
        return self._ensure_account(account_id)["tx_count"]

    def get_base_score(self) -> float:
        return 0.7

    def get_next_tx_id(self) -> int:
        tid = self._next_tx_id
        self._next_tx_id += 1
        return tid


# ---------------------------------------------------------------------------
# Persistence - file-based JSON store
# ---------------------------------------------------------------------------


def _load_persistent_history() -> List[dict]:
    """Load transaction history from the JSON file, or return empty list."""
    if not _PERSIST_PATH.exists():
        return []
    try:
        with open(_PERSIST_PATH, "r") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return []
    except (json.JSONDecodeError, OSError):
        return []


def _save_persistent_history(history: List[dict]) -> None:
    """Save transaction history to the JSON file."""
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = _PERSIST_PATH.with_suffix(".tmp")
    try:
        with open(tmp_path, "w") as f:
            json.dump(history, f, indent=2)
        tmp_path.replace(_PERSIST_PATH)
    except OSError:
        pass


def _load_account_names() -> Dict[int, str]:
    """Load the signup-name registry (account id -> display name)."""
    if not _NAMES_PATH.exists():
        return {}
    try:
        with open(_NAMES_PATH, "r") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}
    names: Dict[int, str] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            try:
                vid = int(key)
            except (TypeError, ValueError):
                continue
            if isinstance(value, str) and value.strip():
                names[vid] = value.strip()
    return names


def _save_account_names(names: Dict[int, str]) -> None:
    """Persist the signup-name registry so names survive restarts."""
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp_path = _NAMES_PATH.with_suffix(".tmp")
    try:
        with open(tmp_path, "w") as f:
            json.dump({str(k): v for k, v in sorted(names.items())}, f, indent=2)
        tmp_path.replace(_NAMES_PATH)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# BankState - the main simulation object
# ---------------------------------------------------------------------------


from .experiment import BankState

_global_state = None


def get_state():
    global _global_state
    if _global_state is None:
        _global_state = BankState()
    return _global_state


def initialize_state():
    state = get_state()
    state.initialize()
    return state


def reset_state():
    """Release the in-process connection while preserving completed experiment rounds."""
    global _global_state
    if _global_state is not None:
        _global_state.close()
    _global_state = None
