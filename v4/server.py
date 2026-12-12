"""Flask server for the Version 4 TrustChain simulator.

Serves the TrustChain V4 website and JSON APIs backed by core.experiment.BankState.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Optional, Tuple

from flask import Flask, jsonify, request, send_from_directory

if __package__:
    from .core.engine import get_state
else:
    from core.engine import get_state

HOME_EXAMPLES = [
    {
        "tx_id": 100,
        "seed": 11,
        "sender": 5,
        "receiver": 15,
        "sender_name": "Company_5",
        "receiver_name": "Company_15",
        "amount": 4000.0,
        "traditional_outcome": "accepted",
        "trustchain_outcome": "rejected",
        "illustrative": True,
        "label": "Illustrative Reference Scenario (Not Live SQLite)",
    },
    {
        "tx_id": 101,
        "seed": 22,
        "sender": 21,
        "receiver": 41,
        "sender_name": "Company_21",
        "receiver_name": "Company_41",
        "amount": 1500.0,
        "traditional_outcome": "rejected",
        "trustchain_outcome": "rejected",
        "illustrative": True,
        "label": "Illustrative Reference Scenario (Not Live SQLite)",
    },
    {
        "tx_id": 102,
        "seed": 33,
        "sender": 3,
        "receiver": 9,
        "sender_name": "Company_3",
        "receiver_name": "Company_9",
        "amount": 800.0,
        "traditional_outcome": "accepted",
        "trustchain_outcome": "rejected",
        "illustrative": True,
        "label": "Illustrative Reference Scenario (Not Live SQLite)",
    },
    {
        "tx_id": 103,
        "seed": 44,
        "sender": 7,
        "receiver": 22,
        "sender_name": "Company_7",
        "receiver_name": "Company_22",
        "amount": 3000.0,
        "traditional_outcome": "rejected",
        "trustchain_outcome": "accepted",
        "illustrative": True,
        "label": "Illustrative Reference Scenario (Not Live SQLite)",
    },
    {
        "tx_id": 104,
        "seed": 55,
        "sender": 50,
        "receiver": 60,
        "sender_name": "Company_50",
        "receiver_name": "Company_60",
        "amount": 2000.0,
        "traditional_outcome": "accepted",
        "trustchain_outcome": "accepted",
        "illustrative": True,
        "label": "Illustrative Reference Scenario (Not Live SQLite)",
    },
]

app = Flask(__name__, static_folder=None)
app.config["TRUSTED_HOSTS"] = ["localhost", "127.0.0.1", "::1"]
FRONTEND = Path(__file__).resolve().parent.parent / "frontend" / "dist"


def _ensure_initialized():
    state = get_state()
    state.initialize()
    return state


def _parse_int(value: Any, field: str) -> Tuple[Optional[int], Optional[str]]:
    if value is None or isinstance(value, bool):
        return None, f"{field} must be an integer"
    if isinstance(value, int):
        return value, None
    if isinstance(value, str):
        text = value.strip()
        if text and (text.isdigit() or (text[0] == "-" and text[1:].isdigit())):
            return int(text), None
    return None, f"{field} must be an integer"


def _parse_float(value: Any, field: str) -> Tuple[Optional[float], Optional[str]]:
    if value is None or isinstance(value, bool):
        return None, f"{field} must be a number"
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None, f"{field} must be a number"
    if not math.isfinite(parsed):
        return None, f"{field} must be finite"
    return parsed, None


def _parse_tx_payload(state, data: dict, *, allow_proposal_valid: bool = False):
    raw_sender = data.get("sender")
    raw_receiver = data.get("receiver")
    raw_amount = data.get("amount")
    if raw_sender is None or raw_receiver is None or raw_amount is None:
        return None, (jsonify({"error": "sender, receiver, and amount required"}), 400)

    sender, err = _parse_int(raw_sender, "sender")
    if err:
        return None, (jsonify({"error": err}), 400)
    receiver, err = _parse_int(raw_receiver, "receiver")
    if err:
        return None, (jsonify({"error": err}), 400)
    amount, err = _parse_float(raw_amount, "amount")
    if err:
        return None, (jsonify({"error": err}), 400)
    seed, err = _parse_int(data.get("seed", 1), "seed")
    if err:
        return None, (jsonify({"error": err}), 400)

    n_companies = state.bank_config.n_companies
    if not (0 <= sender < n_companies):
        return None, (jsonify({"error": f"Invalid sender (expected 0-{n_companies - 1})"}), 400)
    if not (0 <= receiver < n_companies):
        return None, (jsonify({"error": f"Invalid receiver (expected 0-{n_companies - 1})"}), 400)
    if sender == receiver:
        return None, (jsonify({"error": "Sender and receiver must be different"}), 400)
    if not (state.bank_config.min_amount <= amount <= state.bank_config.max_amount):
        return None, (
            jsonify(
                {
                    "error": f"Amount must be between {state.bank_config.min_amount} and {state.bank_config.max_amount}"
                }
            ),
            400,
        )

    proposal_valid = True
    if allow_proposal_valid:
        proposal_valid = data.get("proposal_valid", True)
        if not isinstance(proposal_valid, bool):
            return None, (jsonify({"error": "proposal_valid must be true or false"}), 400)

    return (sender, receiver, amount, seed, proposal_valid), None


# ---------------------------------------------------------------------------
# Health & config
# ---------------------------------------------------------------------------
@app.route("/api/health")
def health():
    state = _ensure_initialized()
    tm = state.trust_model
    ml = (
        tm.ml_status()
        if tm
        else {
            "model_available": False,
            "model_verified": False,
            "model_error": "trust model not initialized",
        }
    )
    return jsonify(
        {
            "status": "ok" if ml.get("model_verified") else "degraded",
            **ml,
            "base_score": tm.base_score if tm else 0.7,
            "round": state.at,
        }
    )


@app.route("/api/config")
def config():
    state = _ensure_initialized()
    cfg = state.config
    bc = state.bank_config
    return jsonify(
        {
            "n_companies": bc.n_companies,
            "n_validators": cfg.n_validators,
            "min_amount": bc.min_amount,
            "max_amount": bc.max_amount,
            "transfer_fee": bc.transfer_fee,
            "base_score": state.trust_model.base_score if state.trust_model else 0.7,
        }
    )


# ---------------------------------------------------------------------------
# User API
# ---------------------------------------------------------------------------
@app.route("/api/user/accounts")
def list_accounts():
    """List all 300 fixed customer accounts."""
    state = _ensure_initialized()
    accounts = state.get_all_accounts()
    return jsonify(
        {
            "total": len(accounts),
            "accounts": [
                {"id": a["id"], "name": a["name"], "balance": a["balance"]}
                for a in accounts
            ],
        }
    )


@app.route("/api/user/login", methods=["POST"])
def user_login():
    """Login as a user (select an existing account 0..299)."""
    state = _ensure_initialized()
    data = request.get_json(silent=True) or {}
    raw_id = data.get("account_id")
    if raw_id is None:
        return jsonify({"error": "account_id required"}), 400
    account_id, err = _parse_int(raw_id, "account_id")
    if err:
        return jsonify({"error": err}), 400

    accounts = state.get_all_accounts()
    if not (0 <= account_id < len(accounts)) or accounts[account_id]["id"] != account_id:
        return jsonify({"error": "Invalid account_id"}), 400
    account = accounts[account_id]
    return jsonify(
        {
            "account_id": account_id,
            "name": account["name"],
            "balance": account["balance"],
            "trust": account["trust"],
            "tx_count": account["tx_count"],
            "status": "active",
            "logged_in": True,
        }
    )


@app.route("/api/user/logout", methods=["POST"])
def user_logout():
    """Logout current user."""
    return jsonify({"logged_in": False})


@app.route("/api/user/signup", methods=["POST"])
def user_signup():
    return jsonify({"error": "The experiment uses 300 fixed bank accounts."}), 403


@app.route("/api/user/balance")
def user_balance():
    """Get current user's balance."""
    state = _ensure_initialized()
    data = request.get_json(silent=True) or {}
    raw_id = data.get("account_id")
    if raw_id is None:
        raw_id = request.args.get("account_id")
    if raw_id is None:
        return jsonify({"error": "account_id required"}), 400
    account_id, err = _parse_int(raw_id, "account_id")
    if err:
        return jsonify({"error": err}), 400

    accounts = state.get_all_accounts()
    if not (0 <= account_id < len(accounts)):
        return jsonify({"error": "Invalid account_id"}), 400
    return jsonify({"account_id": account_id, **accounts[account_id]})


@app.route("/api/user/transactions")
def user_transactions():
    """Get transaction history for a user (newest first by default)."""
    state = _ensure_initialized()
    data = request.get_json(silent=True) or {}
    raw_id = data.get("account_id")
    if raw_id is None:
        raw_id = request.args.get("account_id")
    if raw_id is None:
        return jsonify({"error": "account_id required"}), 400
    account_id, err = _parse_int(raw_id, "account_id")
    if err:
        return jsonify({"error": err}), 400
    if not (0 <= account_id < state.bank_config.n_companies):
        return jsonify({"error": "Invalid account_id"}), 400

    limit = max(1, min(500, request.args.get("limit", 100, type=int) or 100))
    offset = max(0, request.args.get("offset", 0, type=int) or 0)
    order = request.args.get("order", "desc")

    sim = state.get_simulator()
    total, history = sim.history(account=account_id, limit=limit, offset=offset, order=order)

    user_txs = []
    for tx in history:
        if tx["sender"] == account_id or tx["receiver"] == account_id:
            user_txs.append(
                {
                    "tx_id": tx["tx_id"],
                    "sender": tx["sender"],
                    "receiver": tx["receiver"],
                    "sender_name": tx["sender_name"],
                    "receiver_name": tx["receiver_name"],
                    "amount": tx["amount"],
                    "timestamp": tx["timestamp"],
                    "seed": tx["seed"],
                    "validity": tx["validity"],
                    "settled": tx.get("settled", tx["trustchain"]["outcome_label"] == "accepted"),
                    "sender_trust": tx.get("sender_trust"),
                    "receiver_trust": tx.get("receiver_trust"),
                    "model_version": tx.get("model_version"),
                    "traditional_outcome": tx["traditional"]["outcome_label"],
                    "trustchain_outcome": tx["trustchain"]["outcome_label"],
                    "traditional_committed": tx["traditional"].get("committed", False),
                    "trustchain_committed": tx["trustchain"].get("committed", False),
                }
            )

    return jsonify(
        {
            "total": total,
            "limit": limit,
            "offset": offset,
            "transactions": user_txs,
        }
    )


@app.get("/api/user/transactions/<int:tx_id>")
def user_transaction(tx_id):
    """Return the selected demo account's view of a recorded payment."""
    account = request.args.get("account_id", type=int)
    state = _ensure_initialized()
    if account is None or not 0 <= account < state.bank_config.n_companies:
        return jsonify(error="Select a valid account."), 400
    with state.lock:
        row = state.db.execute(
            "SELECT summary FROM rounds WHERE id=? AND (sender=? OR receiver=?)",
            (tx_id, account, account),
        ).fetchone()
    if row is None:
        return jsonify(error="Payment not found for this account."), 404
    tx = json.loads(row[0])
    own_balance = tx.get("sender_balance" if account == tx["sender"] else "receiver_balance")
    return jsonify(
        tx_id=tx["tx_id"], amount=tx["amount"], sender=tx["sender"], receiver=tx["receiver"],
        sender_name=tx["sender_name"], receiver_name=tx["receiver_name"],
        timestamp=tx.get("timestamp"), settled=tx["settled"],
        balance_after=own_balance,
        fee=state.bank_config.transfer_fee if tx["settled"] and account == tx["sender"] else None,
    )


@app.route("/api/user/send", methods=["POST"])
def send_transaction():
    """Send a transaction from the user's account."""
    state = _ensure_initialized()
    data = request.get_json(silent=True) or {}
    parsed, err_resp = _parse_tx_payload(state, data, allow_proposal_valid=False)
    if err_resp:
        return err_resp
    sender, receiver, amount, seed, _ = parsed

    sim = state.get_simulator()
    try:
        result = sim.run_transaction(sender, receiver, amount, seed, details=False)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 409
    if "error" in result:
        return jsonify({"error": result["error"]}), 400

    return jsonify(
        {
            "tx_id": result["tx_id"],
            "seed": result["seed"],
            "sender": result["sender"],
            "receiver": result["receiver"],
            "sender_name": result["sender_name"],
            "receiver_name": result["receiver_name"],
            "amount": result["amount"],
            "timestamp": result["timestamp"],
            "validity": result["validity"],
            "overdraft": result.get("overdraft", False),
            "sender_balance": result["sender_balance"],
            "settled": result.get("settled", result["trustchain"]["outcome_label"] == "accepted"),
            "settlement_system": "trustchain",
            "pos_note": "computed for comparison only; never blocks the transfer",
            "sender_trust": result["sender_trust"],
            "receiver_trust": result["receiver_trust"],
            "sender_tx_count": result["sender_tx_count"],
            "receiver_tx_count": result["receiver_tx_count"],
            "model_version": result.get("model_version"),
            "ml_scored_voters": result.get("ml_scored_voters", 0),
            "ml_error": result.get("ml_error"),
            "traditional": {
                "outcome": result["traditional"]["outcome_label"],
                "role": "comparison",
                "committed": False,
                "proposer_id": result["traditional"]["proposer_id"],
                "proposer_name": result["traditional"]["proposer_name"],
                "proposer_raw_stake": result["traditional"]["proposer_raw_stake"],
                "yes_share": result["traditional"]["yes_share"],
                "no_share": result["traditional"]["no_share"],
                "yes_votes": result["traditional"]["yes_votes"],
                "no_votes": result["traditional"]["no_votes"],
                "nota_votes": result["traditional"]["null_votes"],
            },
            "trustchain": {
                "outcome": result["trustchain"]["outcome_label"],
                "role": "settlement",
                "committed": result["trustchain"].get(
                    "committed", result["trustchain"]["outcome_label"] == "accepted"
                ),
                "proposer_id": result["trustchain"]["proposer_id"],
                "proposer_name": result["trustchain"]["proposer_name"],
                "proposer_raw_stake": result["trustchain"]["proposer_raw_stake"],
                "proposer_effective_trust": result["trustchain"]["proposer_effective_trust"],
                "yes_share": result["trustchain"]["yes_share"],
                "no_share": result["trustchain"]["no_share"],
                "yes_votes": result["trustchain"]["yes_votes"],
                "no_votes": result["trustchain"]["no_votes"],
                "nota_votes": result["trustchain"]["null_votes"],
            },
        }
    )


# ---------------------------------------------------------------------------
# Admin / Visualiser API
# ---------------------------------------------------------------------------
@app.route("/api/admin/transaction")
def get_latest_transaction():
    """Get the latest transaction comparison (for landing page)."""
    state = _ensure_initialized()
    sim = state.get_simulator()
    latest = sim.transaction()
    if latest is None:
        return jsonify({"error": "No live transactions yet", "examples": HOME_EXAMPLES}), 404

    result = compare_result_to_api(latest)
    result["examples"] = HOME_EXAMPLES
    result["_note"] = "illustrative home-view only"
    return jsonify(result)


@app.route("/api/admin/transaction/<int:tx_id>")
def get_transaction(tx_id: int):
    """Get a specific transaction by ID."""
    state = _ensure_initialized()
    sim = state.get_simulator()
    tx = sim.transaction(tx_id)
    if tx:
        return jsonify(compare_result_to_api(tx))
    return jsonify({"error": f"Transaction {tx_id} not found"}), 404


@app.route("/api/admin/history")
def get_history():
    """Get paginated transaction history for the visualiser (newest first by default)."""
    state = _ensure_initialized()
    sim = state.get_simulator()
    limit = max(1, min(500, request.args.get("limit", 100, type=int) or 100))
    offset = max(0, request.args.get("offset", 0, type=int) or 0)
    order = request.args.get("order", "desc")

    total, history = sim.history(limit=limit, offset=offset, order=order)

    chain = []
    for tx in history:
        chain.append(
            {
                "tx_id": tx["tx_id"],
                "sender": tx["sender"],
                "receiver": tx["receiver"],
                "sender_name": tx["sender_name"],
                "receiver_name": tx["receiver_name"],
                "amount": tx["amount"],
                "timestamp": tx["timestamp"],
                "seed": tx["seed"],
                "validity": tx.get("validity", True),
                "overdraft": tx.get("overdraft", False),
                "model_version": tx.get("model_version"),
                "traditional_outcome": tx["traditional"]["outcome_label"],
                "trustchain_outcome": tx["trustchain"]["outcome_label"],
                "traditional_committed": False,
                "settled": tx.get("settled", tx["trustchain"]["outcome_label"] == "accepted"),
            }
        )

    return jsonify(
        {
            "total": total,
            "limit": limit,
            "offset": offset,
            "order": "asc" if str(order).lower() == "asc" else "desc",
            "chain": chain,
            "examples": HOME_EXAMPLES,
            "_note": "data + illustrative examples",
        }
    )


@app.route("/api/admin/compare", methods=["POST"])
def admin_compare():
    """Run a new transaction comparison (for the admin visualiser)."""
    state = _ensure_initialized()
    data = request.get_json(silent=True) or {}
    parsed, err_resp = _parse_tx_payload(state, data, allow_proposal_valid=True)
    if err_resp:
        return err_resp
    sender, receiver, amount, seed, proposal_valid = parsed

    sim = state.get_simulator()
    try:
        result = sim.run_transaction(sender, receiver, amount, seed, proposal_valid=proposal_valid)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 409
    if "error" in result:
        return jsonify({"error": result["error"]}), 400
    return jsonify(compare_result_to_api(result))


def compare_result_to_api(tx: dict) -> dict:
    """Convert a simulation result to the API response format."""
    trad = tx["traditional"]
    tc = tx["trustchain"]
    sender = tx.get("sender", 0)

    return {
        "tx_id": tx["tx_id"],
        "seed": tx["seed"],
        "sender": tx["sender"],
        "receiver": tx["receiver"],
        "sender_name": tx["sender_name"],
        "receiver_name": tx["receiver_name"],
        "amount": tx["amount"],
        "timestamp": tx["timestamp"],
        "validity": tx["validity"],
        "overdraft": tx.get("overdraft", False),
        "settled": tx.get("settled", tc["outcome_label"] == "accepted"),
        "settlement_system": "trustchain",
        "pos_note": "computed for comparison only; never blocks the transfer",
        "sender_balance": tx.get("sender_balance"),
        "receiver_balance": tx.get("receiver_balance"),
        "sender_trust": tx.get("sender_trust"),
        "receiver_trust": tx.get("receiver_trust"),
        "sender_tx_count": tx.get("sender_tx_count", 0),
        "receiver_tx_count": tx.get("receiver_tx_count", 0),
        "model_version": tx.get("model_version"),
        "ml_scored_voters": tx.get("ml_scored_voters", 0),
        "ml_error": tx.get("ml_error"),
        "examples": HOME_EXAMPLES,
        "_note": "illustrative home-view only",
        "traditional": {
            "outcome": trad["outcome_label"],
            "role": "comparison",
            "committed": False,
            "proposer_id": trad.get("proposer_id", sender),
            "proposer_name": trad.get("proposer_name", f"Company_{sender}"),
            "proposer_raw_stake": trad.get("proposer_raw_stake"),
            "proposer_status": trad.get("proposer_status", ""),
            "included": trad.get("included", True),
            "yes_share": trad.get("yes_share", 0),
            "no_share": trad.get("no_share", 0),
            "yes_weight": trad.get("yes_weight"),
            "no_weight": trad.get("no_weight"),
            "decided_weight": trad.get("decided_weight"),
            "threshold": trad.get("threshold"),
            "yes_votes": trad.get("yes_votes", 0),
            "no_votes": trad.get("no_votes", 0),
            "nota_votes": trad.get("null_votes", 0),
            "decision_ms": trad.get("decision_ms"),
            "final_label": trad.get("final_label", ""),
            "final_reason": trad.get("final_reason", ""),
            "votes": trad.get("votes", []),
        },
        "trustchain": {
            "outcome": tc["outcome_label"],
            "role": "settlement",
            "committed": tc.get("committed", tc["outcome_label"] == "accepted"),
            "proposer_id": tc.get("proposer_id", sender),
            "proposer_name": tc.get("proposer_name", f"Company_{sender}"),
            "proposer_raw_stake": tc.get("proposer_raw_stake"),
            "proposer_effective_trust": tc.get("proposer_effective_trust"),
            "selection_probability": tc.get("selection_probability", 0),
            "u_draw": tc.get("u_draw", 0),
            "yes_share": tc.get("yes_share", 0),
            "no_share": tc.get("no_share", 0),
            "yes_weight": tc.get("yes_weight"),
            "no_weight": tc.get("no_weight"),
            "decided_weight": tc.get("decided_weight"),
            "threshold": tc.get("threshold"),
            "yes_votes": tc.get("yes_votes", 0),
            "no_votes": tc.get("no_votes", 0),
            "nota_votes": tc.get("null_votes", 0),
            "decision_ms": tc.get("decision_ms"),
            "final_label": tc.get("final_label", ""),
            "final_reason": tc.get("final_reason", ""),
            "ml_scored_voters": tc.get("ml_scored_voters", 0),
            "votes": tc.get("votes", []),
        },
    }


@app.route("/api/admin/doubt")
def doubts():
    """Return observed bias & overdraft account-validator pairs."""
    state = _ensure_initialized()
    with state.lock:
        state._sync()
        threshold = state.cfg.bias_flag_threshold
        pairs = state.obs.evidence(threshold)
        pairs.sort(
            key=lambda p: (
                -(1 if p["overdraft_approvals"] > 0 else 0),
                -p["excess_approval_score"],
                -p["overdraft_approvals"],
                p["account"],
                p["validator"],
            )
        )
        count = len(pairs)
        limit = request.args.get("limit", type=int)
        if limit is not None:
            offset = max(0, request.args.get("offset", 0, type=int))
            pairs = pairs[offset:offset + max(1, min(100, limit))]
        return jsonify(round=state.at, threshold=threshold, count=count, pairs=pairs)


# ---------------------------------------------------------------------------
# V4 website data and built frontend
# ---------------------------------------------------------------------------
@app.get("/api/examples")
def examples():
    return jsonify(examples=HOME_EXAMPLES)


@app.get("/")
@app.get("/customer")
@app.get("/admin")
@app.get("/analytics")
def website():
    return send_from_directory(FRONTEND, "index.html")


@app.get("/assets/<path:filename>")
def assets(filename):
    return send_from_directory(FRONTEND / "assets", filename)


@app.get("/trustchain-mark.svg")
def favicon():
    return send_from_directory(FRONTEND, "trustchain-mark.svg")


if __name__ == "__main__":
    port = int(os.environ.get("BANK_PORT", "8001"))
    _ensure_initialized()
    app.run(host="127.0.0.1", port=port, debug=False)
