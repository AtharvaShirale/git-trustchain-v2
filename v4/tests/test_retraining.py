"""Regression checks for observed features and a real, restartable model handoff."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from core.engine import V2Config
from core.experiment import BankState
from core.observations import Observations
from core.retraining import BASE, archived_features


class RetrainingTests(unittest.TestCase):
    def test_archive_history_stays_with_validator_and_uses_only_past_windows(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "windows.parquet"
            columns = {name: [4, 10, 1, 20, 2, 30, 3] for name in BASE}
            columns.update(window=[3, 0, 0, 1, 1, 2, 2], validator_id=[0, 1, 0, 1, 0, 1, 0],
                           truth_label_good=[0, 1, 0, 1, 0, 1, 0])
            pq.write_table(pa.table(columns), path)
            features, labels = archived_features(path)
            np.testing.assert_equal(labels, [1, 1, 1, 1, 0, 0, 0])
            np.testing.assert_allclose(features[:, 9], [1, 1.5, 2, 3, 10, 15, 20])
            np.testing.assert_allclose(features[:, 18], [1, 1.5, 2, 2.5, 10, 15, 20])

    def test_disputed_approvals_can_identify_an_arbitrary_account(self):
        obs = Observations(5, 300)
        for i in range(90):
            party = 88 if i % 3 == 0 else 99
            # Three independent reject votes make each proposal disputed.
            votes = np.array([1 if party == 88 else -1, 1, -1, -1, -1])
            obs.observe(party, i % 23, votes, np.full(5, 100), False, False, 4)
        self.assertGreater(obs.disputed_scores[88, 0], 4)
        self.assertEqual(obs.disputed_scores[88, 1], 0)
        self.assertEqual(obs.overdraft_yes.sum(), 0)

    def test_fit_checkpoint_restart_and_next_prediction(self):
        with TemporaryDirectory() as directory:
            database = Path(directory) / "bank.db"
            cfg = replace(V2Config(), window_size=100)
            state = BankState(database=database, cfg=cfg)
            try:
                for index in range(100):
                    state.run_transaction(7 if index % 5 == 0 else 19, 8, 100, index,
                                          proposal_valid=index % 7 != 0, details=False)
                self.assertEqual(state.transaction(100)["model_version"], "edi-v4-r0000000")
                metadata = state.trust_model._ml_bundle.metadata
                self.assertEqual(metadata["live_fit_rows"], 800)
                self.assertEqual(metadata["live_calibration_rows"], 200)
                scores, balances = state.trust.copy(), state.balances.copy()
                state.close()
                state = BankState(database=database, cfg=cfg)
                state.initialize()
                np.testing.assert_equal(state.trust, scores)
                np.testing.assert_equal(state.balances, balances)
                tx = state.run_transaction(21, 22, 100, 101, details=False)
                self.assertEqual(tx["model_version"], "edi-v4-r0000100")
                self.assertEqual(tx["ml_scored_voters"], 1000)
            finally:
                state.close()


if __name__ == "__main__":
    unittest.main()
