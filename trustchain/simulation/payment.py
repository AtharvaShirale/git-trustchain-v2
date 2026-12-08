"""Bounded vote evidence for user-submitted payments."""

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class PaymentAttempt:
    summary: dict[str, Any]
    active: np.ndarray
    online: np.ndarray
    votes: np.ndarray
    reply_ms: np.ndarray
    weights: np.ndarray
    probabilities: np.ndarray
    trust: np.ndarray

    def validator_page(self, public, offset: int, limit: int) -> list[dict]:
        rows = []
        deadline = self.summary["deadline_ms"]
        decision = self.summary["decision_offset_ms"]
        deciding_id = self.summary["deciding_validator_id"]
        outcome = self.summary["outcome"]
        for i in range(offset, min(offset + limit, len(self.votes))):
            validator_id = int(public.validator_id[i])
            active, online = bool(self.active[i]), bool(self.online[i])
            reply = float(self.reply_ms[i])
            on_time = online and reply <= deadline
            rows.append({
                "validator_id": validator_id,
                "active": active, "online": online, "on_time": on_time,
                "vote": ("yes" if self.votes[i] else "no") if online else None,
                "agreed_with_consensus": bool(self.votes[i] == (outcome == 1)) if on_time and outcome != -1 else None,
                "reply_ms": round(reply, 3) if online else None,
                "counted_at_decision": bool(on_time and (
                    deciding_id is None or (reply, validator_id) <= (decision, deciding_id)
                )),
                "raw_stake": float(public.stake[i]),
                "effective_trust": float(self.trust[i]),
                "proposer_weight": float(self.weights[i]),
                "selection_probability": float(self.probabilities[i]),
            })
        return rows
