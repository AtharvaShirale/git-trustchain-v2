"""Stand-in Bank for TrustChain.
Generates realistic transactions with Zipf company popularity, variable weights,
and company-specific invalid rates for testing and development.
"""

from dataclasses import dataclass
from typing import Optional, Tuple
import numpy as np

from .config import Config


@dataclass(frozen=True)
class Transaction:
    tx_id: int
    sender: int
    receiver: int
    weight: int
    valid: bool


class StandInBank:
    """Simulates transactions according to the project specifications."""

    def __init__(self, config: Optional[Config] = None, seed: Optional[int] = None):
        self.config = config or Config()
        seed_val = seed if seed is not None else self.config.seed
        self.rng = np.random.default_rng(seed_val)
        self.tx_counter = 0

        # Precompute Zipf distribution weights for companies 0..299
        companies = np.arange(self.config.n_companies)
        zipf_weights = 1.0 / (companies + 1.0)
        self.company_probs = zipf_weights / np.sum(zipf_weights)

    def next_transaction(self) -> Transaction:
        """Generate the next synthetic transaction."""
        tx_id = self.tx_counter
        self.tx_counter += 1

        # 1. Pick sender and receiver using Zipf distribution (sender != receiver)
        sender = int(self.rng.choice(self.config.n_companies, p=self.company_probs))

        # Re-normalize probabilities excluding sender
        receiver_probs = self.company_probs.copy()
        receiver_probs[sender] = 0.0
        receiver_probs /= receiver_probs.sum()
        receiver = int(self.rng.choice(self.config.n_companies, p=receiver_probs))

        # 2. Transaction weight
        weight = self.config.fake_bank_simple_weight
        if self.rng.random() < self.config.fake_bank_p_batch:
            weight += self.config.fake_bank_batch_extra_weight
        if self.rng.random() < self.config.fake_bank_p_large:
            weight += self.config.fake_bank_large_extra_weight

        # 3. Validity: 15% invalid if company 7 is involved, 5% otherwise
        is_company7 = (sender == self.config.target_company_id) or (receiver == self.config.target_company_id)
        p_invalid = (
            self.config.fake_bank_p_invalid_company7
            if is_company7
            else self.config.fake_bank_p_invalid_general
        )
        is_invalid = self.rng.random() < p_invalid
        valid = not is_invalid

        return Transaction(
            tx_id=tx_id,
            sender=sender,
            receiver=receiver,
            weight=weight,
            valid=valid,
        )

    def generate_batch(self, count: int) -> list[Transaction]:
        """Generate a sequence of transactions."""
        return [self.next_transaction() for _ in range(count)]
