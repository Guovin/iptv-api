import os
import sqlite3
import tempfile
import time
import unittest

from utils.channel_repository import ensure_channel_repository, prune_run_history


def seed(db_path, runs=10, candidates=50):
    ensure_channel_repository(db_path)
    conn = sqlite3.connect(db_path)
    base = time.time() - runs * 3600
    for i in range(runs):
        run_id = f"run{i:03d}"
        started = base + i * 3600
        conn.execute(
            "INSERT INTO runs(run_id, started_at, finished_at, status) VALUES (?, ?, ?, 'success')",
            (run_id, started, started + 60),
        )
        for j in range(candidates):
            key = f"r{j}" if j < candidates // 2 else f"r{i}-{j}"
            conn.execute(
                "INSERT INTO candidate_history VALUES (?, 'c1', ?, 'http://x', 'sub', ?, ?)",
                (run_id, key, started, started),
            )
            conn.execute(
                "INSERT INTO candidate_measurements(run_id, channel_key, result_key, valid, measured_at) "
                "VALUES (?, 'c1', ?, 1, ?)",
                (run_id, key, started),
            )
            conn.execute(
                "INSERT INTO candidate_pool(channel_key, result_key, url, first_seen_at, last_seen_at, last_run_id) "
                "VALUES ('c1', ?, 'http://x', ?, ?, ?) "
                "ON CONFLICT(channel_key, result_key) DO UPDATE SET last_seen_at=excluded.last_seen_at",
                (key, started, started, run_id),
            )
    conn.commit()
    conn.close()


class RunHistoryRetentionTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "channel_results.db")

    def tearDown(self):
        self.temp_dir.cleanup()

    def query(self, sql, params=()):
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def execute(self, sql, params=()):
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(sql, params)
            conn.commit()
        finally:
            conn.close()

    def count(self, table):
        return self.query(f"SELECT COUNT(*) FROM {table}")[0][0]

    def test_keeps_newest_runs(self):
        seed(self.db_path)
        stats = prune_run_history(self.db_path, 3)
        self.assertEqual(stats["runs"], 7)
        self.assertEqual(self.count("runs"), 3)
        self.assertEqual(self.count("candidate_history"), 150)
        self.assertEqual(self.count("candidate_measurements"), 150)
        kept = {row[0] for row in self.query("SELECT DISTINCT run_id FROM candidate_history")}
        self.assertEqual(kept, {"run007", "run008", "run009"})
        self.assertEqual(self.count("candidate_pool"), 25 + 3 * 25)

    def test_disabled_keeps_everything(self):
        seed(self.db_path, runs=4, candidates=4)
        self.assertEqual(prune_run_history(self.db_path, 0)["runs"], 0)
        self.assertEqual(self.count("runs"), 4)
        self.assertEqual(self.count("candidate_history"), 16)

    def test_keeps_in_progress_run_and_drops_interrupted_run(self):
        seed(self.db_path, runs=2, candidates=2)
        now = time.time()
        self.execute("INSERT INTO runs(run_id, started_at, status) VALUES ('stale', ?, 'running')", (now - 2 * 86400,))
        self.execute("INSERT INTO runs(run_id, started_at, status) VALUES ('live', ?, 'running')", (now - 7200,))
        self.execute("UPDATE runs SET started_at=? WHERE run_id='run001'", (now,))
        prune_run_history(self.db_path, 1)
        runs = {row[0] for row in self.query("SELECT run_id FROM runs")}
        self.assertEqual(runs, {"run001", "live"})

    def test_vacuums_when_mostly_free(self):
        seed(self.db_path, runs=20, candidates=200)
        stats = prune_run_history(self.db_path, 2)
        self.assertEqual(stats["vacuumed"], 1)
        self.assertEqual(self.query("PRAGMA freelist_count")[0][0], 0)


if __name__ == "__main__":
    unittest.main()
