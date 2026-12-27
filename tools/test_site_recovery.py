"""演练的在线比对边界，内存库即可运行。"""
import sqlite3
import unittest

if __package__:
    from . import site_recovery as recovery
else:
    import site_recovery as recovery


class WindowTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE worker_node(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE,
                                    heartbeat_at TEXT, current_job_id INTEGER);
            CREATE TABLE job(id INTEGER PRIMARY KEY AUTOINCREMENT, status TEXT);
            INSERT INTO job(status) VALUES ('ok');
            INSERT INTO worker_node(name, heartbeat_at) VALUES ('a', '01');
        """)

    def read(self):
        beat, = self.db.execute("SELECT heartbeat_at FROM worker_node").fetchone()
        seq, = self.db.execute("SELECT seq FROM sqlite_sequence WHERE name='worker_node'").fetchone()
        return recovery.table_state(self.db, live=True), {"beat": beat, "seq": seq}

    def test_heartbeat_upsert_and_exact_offline(self):
        initial = self.read()
        exact = recovery.table_state(self.db)
        self.db.execute("""INSERT INTO worker_node(name, heartbeat_at) VALUES('a','02')
                           ON CONFLICT(name) DO UPDATE SET heartbeat_at='02'""")
        newer = self.read()
        self.assertGreater(newer[1]["seq"], initial[1]["seq"])
        self.assertNotEqual(exact, recovery.table_state(self.db))
        recovery.check_window(initial, newer, newer)
        for field in ("beat", "seq"):
            rollback = {**newer[1], field: initial[1][field]}
            with self.assertRaises(RuntimeError):
                recovery.check_window(newer, (newer[0], rollback), newer)

    def test_sample_only_normalized_during_online_window(self):
        self.db.execute("ALTER TABLE worker_node ADD COLUMN resources_json TEXT")
        def sample(text):
            self.db.execute("UPDATE worker_node SET resources_json=?", (text,))
            return self.read()
        a = sample('{"cpu_pct":0.5,"cores":8}')
        exact = recovery.table_state(self.db)
        b = sample('{"cpu_pct":1.5,"cores":8}')
        recovery.check_window(a, b, b)
        self.assertNotEqual(exact, recovery.table_state(self.db))
        for changed in ('{"cpu_pct":1.5,"cores":6}', '{"cores":8}', '{"cores":8,"cpu_pct":null}'):
            with self.assertRaises(RuntimeError):
                recovery.check_window(a, sample(changed), b)

    def test_business_mutations_never_ignored(self):
        for sql in ("UPDATE job SET status='changed'", "UPDATE worker_node SET current_job_id=7",
                    "UPDATE sqlite_sequence SET seq=5 WHERE name='job'"):
            initial = self.read()
            self.db.execute(sql)
            with self.assertRaises(RuntimeError):
                recovery.check_window(initial, self.read(), initial)
            self.db.rollback()


if __name__ == "__main__":
    unittest.main()
