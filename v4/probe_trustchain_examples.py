"""Diagnostic probe that generates illustrative comparison payloads on a disposable DB."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.experiment import BankState


def make_entry(
    tx_id: int,
    sender: int,
    receiver: int,
    amount: float,
    seed: int,
    trad_outcome: str,
    trad_yes: float,
    trad_no: float,
    trad_nota: float,
    tc_outcome: str,
    tc_yes: float,
    tc_no: float,
    tc_nota: float,
) -> dict:
    """Build one illustrative comparison entry matching the Version 4 summary schema."""
    return {
        "tx_id": tx_id,
        "seed": seed,
        "sender": sender,
        "receiver": receiver,
        "sender_name": f"Company_{sender}",
        "receiver_name": f"Company_{receiver}",
        "amount": float(amount),
        "timestamp": 0.0,
        "validity": True,
        "settled": tc_outcome == "accepted",
        "sender_trust": None,
        "receiver_trust": None,
        "sender_tx_count": 0,
        "receiver_tx_count": 0,
        "traditional": {
            "outcome_label": trad_outcome,
            "yes_share": trad_yes,
            "no_share": trad_no,
            "yes_weight": trad_yes * 1000.0,
            "no_weight": trad_no * 1000.0,
            "decided_weight": 1000.0,
            "yes_votes": round(trad_yes * 100),
            "no_votes": round(trad_no * 100),
            "null_votes": round(trad_nota * 100),
            "threshold": 2 / 3,
            "proposer_id": sender,
            "proposer_name": f"Company_{sender}",
            "proposer_raw_stake": None,
            "votes": [],
        },
        "trustchain": {
            "outcome_label": tc_outcome,
            "yes_share": tc_yes,
            "no_share": tc_no,
            "yes_weight": tc_yes * 1000.0,
            "no_weight": tc_no * 1000.0,
            "decided_weight": 1000.0,
            "yes_votes": round(tc_yes * 100),
            "no_votes": round(tc_no * 100),
            "null_votes": round(tc_nota * 100),
            "threshold": 2 / 3,
            "proposer_id": sender,
            "proposer_name": f"Company_{sender}",
            "proposer_raw_stake": None,
            "proposer_effective_trust": None,
            "votes": [],
        },
    }


def main() -> None:
    examples = [
        make_entry(1, 10, 25, 9000.0, 111, "accepted", 0.68, 0.32, 0.0, "rejected", 0.30, 0.70, 0.0),
        make_entry(2, 30, 45, 500.0, 222, "rejected", 0.20, 0.80, 0.0, "rejected", 0.18, 0.82, 0.0),
        make_entry(3, 60, 75, 3000.0, 333, "accepted", 0.70, 0.30, 0.0, "rejected", 0.40, 0.60, 0.0),
        make_entry(4, 90, 105, 700.0, 444, "rejected", 0.45, 0.55, 0.0, "accepted", 0.72, 0.28, 0.0),
        make_entry(5, 120, 135, 4000.0, 555, "accepted", 0.80, 0.20, 0.0, "accepted", 0.82, 0.18, 0.0),
    ]

    with TemporaryDirectory() as tmpdir:
        state = BankState(database=Path(tmpdir) / "probe.sqlite3")
        try:
            state.initialize()
            live = state.run_transaction(7, 101, 1000.0, 1, proposal_valid=False, details=False)
            print(json.dumps({"examples": examples, "disposable_probe_round": live}, indent=2))
        finally:
            state.close()


if __name__ == "__main__":
    main()
