from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import prospective
import export_forward_scorecard as exporter


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "observer.sqlite"
        with closing(prospective.open_db(self.path)) as db, db:
            for symbol in prospective.MARKETS:
                db.execute("INSERT INTO coverage_minutes VALUES(?,?,?,?,?)", (987654321, "PRIVATE-SERVER", symbol, 100, "fresh"))
                db.execute("INSERT INTO decision_coverage VALUES(?,?,?,?,?,?)", (987654321, "PRIVATE-SERVER", symbol, 5400, "expired before fresh quote", 120))

    def test_readonly_and_allowlist(self):
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        data = exporter.export(self.path, now=6060)
        self.assertEqual(before, hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertEqual(set(data["markets"]), set(prospective.MARKETS))
        for m in data["markets"].values():
            self.assertEqual(m["coverage"]["fresh_minutes"], 1)
            self.assertEqual(m["coverage"]["recorded_missed_decisions"], 1)
            self.assertEqual(set(m["scenarios"]), {"0", "2", "5", "10"})
            self.assertFalse(m["review_ready"])
            self.assertFalse(m["stale_coverage"])
            self.assertIsNone(m["milestones"]["censored_fraction"])
        serialized = json.dumps(data, allow_nan=False)
        self.assertNotIn("987654321", serialized)
        self.assertNotIn("PRIVATE-SERVER", serialized)


    def test_real_pair_metrics_and_censored_are_not_zero(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            account, server, symbol = 987654321, "PRIVATE-SERVER", "XAUUSDm"
            for index, (outcome, r, filtered) in enumerate([("resolved", 1.0, 1), ("resolved", -0.5, 0), ("censored", None, 1)]):
                bar = 4500 + index * 900
                db.execute("INSERT INTO observations(account,server,symbol,bar,setup,observed,payload,status,side,entry,risk,r,filtered) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (account,server,symbol,bar,"Range breakout",bar+900,"{}",outcome,1,100,1,r,filtered))
                db.execute("INSERT INTO forward_validation VALUES(?,?,?,?,?,?,?,?,?)", (account,server,symbol,bar,"forward-validation-v1",bar+900,"Range breakout","scheduled",filtered))
        m = exporter.export(self.path, now=10*86400)["markets"]["XAUUSDm"]
        self.assertEqual(m["known_pairs"], 2)
        self.assertEqual(m["outcomes"]["censored"], 1)
        self.assertEqual(m["milestones"]["filtered_resolved"], 1)
        self.assertAlmostEqual(m["scenarios"]["0"]["baseline"]["net_r"], 0.5)
        self.assertAlmostEqual(m["scenarios"]["0"]["filtered"]["net_r"], 1.0)
        self.assertAlmostEqual(m["scenarios"]["10"]["baseline"]["net_r"], 0.3)
        self.assertAlmostEqual(m["scenarios"]["10"]["filtered"]["net_r"], 0.9)
        self.assertFalse(m["review_ready"])

    def test_connection_closed_even_on_error(self):
        original = sqlite3.connect
        opened = []

        def track(*args, **kwargs):
            db = original(*args, **kwargs)
            opened.append(db)
            return db

        with patch.object(exporter.sqlite3, "connect", side_effect=track):
            exporter.export(self.path)
            with self.assertRaises(ValueError):
                exporter.export(self.path, 1, "missing")
        self.assertEqual(len(opened), 2)
        for db in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                db.execute("SELECT 1")

    def test_stale(self):
        m = exporter.export(self.path, now=6000+37*3600)["markets"]["XAUUSDm"]
        self.assertTrue(m["stale_coverage"])

    def test_account_ambiguity(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO coverage_minutes VALUES(?,?,?,?,?)", (2, "other", "XAUUSDm", 100, "fresh"))
        with self.assertRaises(ValueError):
            exporter.export(self.path)
        self.assertIn("XAUUSDm", exporter.export(self.path, 987654321, "PRIVATE-SERVER")["markets"])

    def test_public_repository_refused(self):
        with patch.object(exporter, "api", return_value={"private": False, "visibility": "public"}) as api:
            with self.assertRaises(ValueError):
                exporter.publish({}, "test-token")
            self.assertEqual(api.call_count, 1)

    def test_private_repository_published_to_fixed_path(self):
        repo = {"private": True, "visibility": "private", "full_name": exporter.DESTINATION, "default_branch": "main"}
        with patch.object(exporter, "api", side_effect=[repo, {"sha": "prior"}, repo, {}]) as api:
            exporter.publish({"schema": exporter.SCHEMA}, "test-token")
            args = api.call_args.args
            self.assertEqual(args[1], "/repos/" + exporter.DESTINATION + "/contents/" + exporter.REPORT_PATH)
            self.assertEqual(args[2], "PUT")
            self.assertEqual(args[3]["sha"], "prior")


if __name__ == "__main__":
    unittest.main()
