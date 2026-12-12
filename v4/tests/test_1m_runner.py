"""Tests for the 1M-round experiment schedule, Numba parity, CSV exports, and resume."""
from __future__ import annotations

import csv
import shutil
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.experiment import BankState
from core.fast_obs import FastObservationRunner
from core.observations import Observations
from core.retraining import FEATURES
import run_1m_experiment as r1m


class OneMillionRunnerTests(unittest.TestCase):
    def test_1m_schedule_covers_all_89700_pairs_valid_and_invalid(self):
        senders, receivers, valids, amounts, tx_seeds, u_pos, u_tc = r1m.build_all_pairs_schedule(
            1_000_000, 300, 7, 5.0, 100, 20_000, 20260206
        )
        self.assertEqual(len(senders), 1_000_000)
        self.assertTrue(np.all(senders != receivers))
        self.assertTrue(np.all((amounts >= 100) & (amounts <= 20_000)))

        # Account 7 exact 5% and 15% invalid
        acct7_mask = (senders == 7) | (receivers == 7)
        self.assertEqual(int(acct7_mask.sum()), 50_000)
        self.assertEqual(int((~valids & acct7_mask).sum()), 7_500)

        # Total 10% invalid / 90% valid
        self.assertEqual(int((~valids).sum()), 100_000)
        self.assertEqual(int(valids.sum()), 900_000)

        # Vectorized check that EVERY one of 300*299 = 89,700 ordered pairs has >=1 valid and >=1 invalid
        pair_ids = senders.astype(np.int32) * 300 + receivers.astype(np.int32)
        valid_pairs = np.unique(pair_ids[valids])
        invalid_pairs = np.unique(pair_ids[~valids])
        self.assertEqual(len(valid_pairs), 89_700)
        self.assertEqual(len(invalid_pairs), 89_700)
        self.assertTrue(np.array_equal(valid_pairs, invalid_pairs))

    def test_numba_fast_obs_matches_observations_exactly(self):
        obs_ref = Observations(1000, 300)
        obs_fast = Observations(1000, 300)
        fast = FastObservationRunner(obs_fast)
        rng = np.random.default_rng(123)
        for i in range(40):
            s = 7 if i % 6 == 0 else int(rng.integers(0, 300))
            r = int((s + 1 + rng.integers(0, 299)) % 300)
            votes = rng.choice([-1, 0, 1], size=1000, p=[0.4, 0.05, 0.55]).astype(np.int8)
            lat = np.where(votes == 0, np.nan, rng.uniform(50, 250, size=1000))
            acc = bool(i % 3 != 0)
            ov = bool(i % 15 == 0)
            obs_ref.observe(s, r, votes, lat, acc, ov, 4.0)
            fast.observe(s, r, votes, lat, acc, ov, 4.0)
            m1 = obs_ref.matrix(FEATURES, BankState().cfg.base_features)
            m2 = obs_fast.matrix(FEATURES, BankState().cfg.base_features)
            np.testing.assert_allclose(m1, m2, rtol=1e-12, atol=1e-12)

    def test_smoke_run_csv_outputs_and_deterministic_resume(self):
        with TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            out1 = tmp / "run_full"
            out2 = tmp / "run_resumed"

            # Run 1,200 rounds uninterrupted (retrains at 11,000, checkpoints at 10,500/11,000/11,200)
            rep_full = r1m.run_experiment(
                rounds=1_200,
                out_dir=out1,
                source_db=ROOT / "data" / "experiment.sqlite3",
                seed=777,
                target_percent=5.0,
                retrain_every=1_000,
                max_live_snapshots=200,
                commit_every=500,
                votes_chunk_size=1_000,
                store_sqlite_rounds=False,
                progress_every=600,
            )
            self.assertEqual(rep_full["end_round"], 11_200)
            self.assertEqual(rep_full["outcomes"]["total"], 1_200)

            # Check all expected CSV files exist with exact row counts
            with open(out1 / "transactions_summary.csv", "r", newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1_200)
            self.assertEqual(rows[0]["global_round"], "10001")
            self.assertEqual(rows[-1]["global_round"], "11200")

            with open(out1 / "votes_matrix_parts" / "votes_matrix_part_01.csv", "r", newline="", encoding="utf-8") as f:
                v1 = list(csv.reader(f))
            with open(out1 / "votes_matrix_parts" / "votes_matrix_part_02.csv", "r", newline="", encoding="utf-8") as f:
                v2 = list(csv.reader(f))
            self.assertEqual(len(v1), 1_001)  # header + 1000 rows
            self.assertEqual(len(v2), 201)    # header + 200 rows
            self.assertEqual(len(v1[0]), 1_001)

            with open(out1 / "models_retraining.csv", "r", newline="", encoding="utf-8") as f:
                mrows = list(csv.DictReader(f))
            self.assertEqual([r["model_version"] for r in mrows][-1], "edi-v4-r0011000")

            # Now test paused + resumed run: run first 1,000 of a 1,200-round run, then resume to 1,200
            paused = r1m.run_experiment(
                rounds=1_200,
                out_dir=out2,
                source_db=ROOT / "data" / "experiment.sqlite3",
                seed=777,
                target_percent=5.0,
                retrain_every=1_000,
                max_live_snapshots=200,
                commit_every=500,
                votes_chunk_size=1_000,
                store_sqlite_rounds=False,
                progress_every=1_000,
                stop_after=1_000,
            )
            self.assertEqual(paused["status"], "paused")
            self.assertEqual(paused["at"], 11_000)

            rep_resumed = r1m.run_experiment(
                rounds=1_200,
                out_dir=out2,
                source_db=ROOT / "data" / "experiment.sqlite3",
                seed=777,
                target_percent=5.0,
                retrain_every=1_000,
                max_live_snapshots=200,
                commit_every=500,
                votes_chunk_size=1_000,
                store_sqlite_rounds=False,
                progress_every=1_200,
            )
            self.assertEqual(rep_full["outcomes"], rep_resumed["outcomes"])
            self.assertEqual(rep_full["final_mean_trust_by_role"], rep_resumed["final_mean_trust_by_role"])


if __name__ == "__main__":
    unittest.main()
