"""End-to-end tests for Flask server routes, validation, history pagination, and research runner."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core.engine as engine_mod
import server


class ServerAndFlowTests(unittest.TestCase):
    def setUp(self):
        self._tmpdir = TemporaryDirectory()
        self._db_path = Path(self._tmpdir.name) / "test_server.sqlite3"
        self._prev_env = os.environ.get("EDI_DATABASE")
        os.environ["EDI_DATABASE"] = str(self._db_path)
        engine_mod.reset_state()
        server.app.config["TESTING"] = True
        self.client = server.app.test_client()

    def tearDown(self):
        engine_mod.reset_state()
        if self._prev_env is None:
            os.environ.pop("EDI_DATABASE", None)
        else:
            os.environ["EDI_DATABASE"] = self._prev_env
        self._tmpdir.cleanup()

    def test_health_config_and_account_zero_login(self):
        res = self.client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["model_verified"])
        self.assertIsNone(body["model_error"])
        self.assertTrue(body["sklearn_version_match"])

        cfg = self.client.get("/api/config").get_json()
        self.assertEqual(cfg["n_companies"], 300)
        self.assertEqual(cfg["transfer_fee"], 10.0)

        login_zero = self.client.post("/api/user/login", json={"account_id": 0})
        self.assertEqual(login_zero.status_code, 200)
        self.assertTrue(login_zero.get_json()["logged_in"])
        self.assertEqual(login_zero.get_json()["account_id"], 0)

        signup = self.client.post("/api/user/signup", json={"name": "X"})
        self.assertEqual(signup.status_code, 403)

    def test_validation_returns_400_instead_of_500(self):
        for fn in (
            lambda: self.client.post("/api/user/login", json={"account_id": "abc"}),
            lambda: self.client.post("/api/user/login", json={"account_id": True}),
            lambda: self.client.get("/api/user/balance?account_id=notanint"),
            lambda: self.client.get("/api/user/transactions?account_id=notanint"),
            lambda: self.client.post("/api/user/send", json={"sender": "x", "receiver": 1, "amount": 100}),
            lambda: self.client.post("/api/admin/compare", json={"sender": 1, "receiver": 2, "amount": "nan"}),
            lambda: self.client.post(
                "/api/admin/compare",
                json={"sender": 1, "receiver": 2, "amount": 500, "proposal_valid": "no"},
            ),
        ):
            res = fn()
            self.assertEqual(res.status_code, 400)
            self.assertIn("error", res.get_json())

    def test_transactions_history_pagination_and_doubt(self):
        # Run 3 transactions through user/admin routes
        r1 = self.client.post("/api/user/send", json={"sender": 0, "receiver": 1, "amount": 500, "seed": 11})
        self.assertEqual(r1.status_code, 200)
        j1 = r1.get_json()
        self.assertEqual(j1["tx_id"], 1)
        self.assertTrue(j1["settled"])
        self.assertEqual(j1["sender_balance"], 10_000_000.0 - 510.0)
        self.assertEqual(j1["ml_scored_voters"], 1000)

        r2 = self.client.post(
            "/api/admin/compare",
            json={"sender": 10, "receiver": 11, "amount": 1000, "seed": 22, "proposal_valid": False},
        )
        self.assertEqual(r2.status_code, 200)
        j2 = r2.get_json()
        self.assertFalse(j2["settled"])

        r3 = self.client.post("/api/user/send", json={"sender": 0, "receiver": 2, "amount": 200, "seed": 33})
        self.assertEqual(r3.status_code, 200)

        # History pagination newest-first
        page1 = self.client.get("/api/admin/history?limit=2&offset=0&order=desc").get_json()
        self.assertEqual(page1["total"], 3)
        self.assertEqual([item["tx_id"] for item in page1["chain"]], [3, 2])
        page2 = self.client.get("/api/admin/history?limit=2&offset=2&order=desc").get_json()
        self.assertEqual([item["tx_id"] for item in page2["chain"]], [1])

        # User transactions newest-first for account 0
        utx = self.client.get("/api/user/transactions?account_id=0").get_json()
        self.assertEqual(utx["total"], 2)
        self.assertEqual([t["tx_id"] for t in utx["transactions"]], [3, 1])

        # Doubt endpoint returns expected fields
        doubt = self.client.get("/api/admin/doubt").get_json()
        self.assertEqual(doubt["round"], 3)
        self.assertEqual(doubt["threshold"], 4.0)
        self.assertEqual(doubt["count"], len(doubt["pairs"]))

    def test_v4_website_evidence_matches_the_settled_round(self):
        for path in ("/simulation", "/transactions", "/methodology", "/validators", "/api/validators", "/api/analytics"):
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get("/api/examples", headers={"Host": "example.com"}).status_code, 400)
        examples = self.client.get("/api/examples").get_json()["examples"]
        self.assertEqual([example["tx_id"] for example in examples], list(range(100, 105)))
        self.assertTrue(all(example["illustrative"] for example in examples))

        body = self.client.post("/api/user/send", json={"sender": 0, "receiver": 1, "amount": 500}).get_json()
        self.assertTrue(body["settled"])
        self.assertEqual(self.client.get("/api/user/balance?account_id=1").get_json()["balance"], 10_000_500)
        detail = self.client.get("/api/admin/transaction/1").get_json()
        ballot = detail["trustchain"]["votes"][0]
        self.assertAlmostEqual(ballot["new_stake"], ballot["raw_stake"] * ballot["trust"])
        self.assertIsNotNone(detail["trustchain"]["yes_weight"])
        uri = "/api/user/transactions/1?account_id="
        sender = self.client.get(uri + "0").get_json()
        receiver = self.client.get(uri + "1").get_json()
        self.assertEqual(sender["balance_after"], 9_999_490)
        self.assertEqual(sender["fee"], 10)
        self.assertEqual(receiver["balance_after"], 10_000_500)
        self.assertIsNone(receiver["fee"])
        self.assertEqual(sender["timestamp"], detail["timestamp"])
        self.assertTrue(sender["settled"])
        for customer in (sender, receiver):
            self.assertTrue({"sender_balance", "receiver_balance", "traditional", "trustchain", "seed", "model_version"}.isdisjoint(customer))
        self.assertEqual(self.client.get(uri + "2").status_code, 404)
        self.assertEqual(self.client.get(uri + "bad").status_code, 400)
        self.client.post("/api/user/send", json={"sender": 0, "receiver": 2, "amount": 500})
        self.assertEqual(self.client.get(uri + "0").get_json()["balance_after"], sender["balance_after"])

    def test_research_script_blocks_unwarmed_db(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "run_research.py"), "--rounds", "5", "--database", str(self._db_path)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("warm-up", proc.stderr)

    def test_probe_script_runs_cleanly_on_disposable_db(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "probe_trustchain_examples.py")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        parsed = json.loads(proc.stdout)
        self.assertEqual(len(parsed["examples"]), 5)
        self.assertEqual(parsed["disposable_probe_round"]["tx_id"], 1)


if __name__ == "__main__":
    unittest.main()
