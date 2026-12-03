import os
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from httpphone import backup as backup_script

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "backup.py"


class BackupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / "live.sqlite3"
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE t (v TEXT)")
            db.execute("INSERT INTO t VALUES ('kept')")
            db.commit()

    def test_backup_is_complete_private_and_restorable_while_the_database_is_open(self):
        live = sqlite3.connect(self.db)
        live.execute("INSERT INTO t VALUES ('in the wal')")
        live.commit()
        target = backup_script.backup(self.db, self.root / "out", keep=3, now=1_700_000_000)
        live.close()
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(target.parent).st_mode), 0o700)
        with closing(sqlite3.connect(target)) as copy:
            self.assertEqual([row[0] for row in copy.execute("SELECT v FROM t ORDER BY rowid")], ["kept", "in the wal"])

    def test_only_the_newest_backups_are_kept_and_no_partial_file_is_left(self):
        for index in range(5):
            backup_script.backup(self.db, self.root / "out", keep=2, now=1_700_000_000 + index)
        names = sorted(path.name for path in (self.root / "out").iterdir())  # no -wal, -shm or .partial left
        self.assertEqual(len(names), 2)
        self.assertTrue(all(name.endswith(".sqlite3") for name in names))
        self.assertIn("20231114T221324", names[-1])

    def test_missing_database_is_an_error(self):
        with self.assertRaises(backup_script.BackupError):
            backup_script.backup(self.root / "missing.sqlite3", self.root / "out", keep=1)
        with self.assertRaises(SystemExit):
            backup_script.main(["--db", str(self.root / "missing.sqlite3"), "--out", str(self.root / "out")])

    def test_scheduled_backup_runs_only_when_the_newest_one_is_old_enough(self):
        out = self.root / "out"
        first = backup_script.backup_if_due(self.db, out, keep=3, every_hours=24, now=1_700_000_000)
        self.assertIsNotNone(first)
        os.utime(first, (1_700_000_000, 1_700_000_000))
        self.assertIsNone(backup_script.backup_if_due(self.db, out, 3, 24, now=1_700_000_000 + 23 * 3600))
        self.assertIsNotNone(backup_script.backup_if_due(self.db, out, 3, 24, now=1_700_000_000 + 25 * 3600))
        self.assertIsNone(backup_script.backup_if_due(self.db, out, 3, 0, now=1_800_000_000))
        self.assertEqual(len(list(out.glob("*.sqlite3"))), 2)

    def test_the_command_line_script_still_works(self):
        import subprocess
        import sys
        out = self.root / "cli"
        result = subprocess.run([sys.executable, str(SCRIPT), "--db", str(self.db), "--out", str(out)],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list(out.glob("*.sqlite3"))), 1)


class GatewayDurabilityTests(unittest.TestCase):
    def setUp(self):
        from dataclasses import replace
        from test_gateway import settings
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.config = replace(settings(str(self.root / "gateway.sqlite3")), backup_hours=24, backup_keep=2)

    def test_startup_logs_the_setup_code_and_the_gateway_takes_its_own_backup(self):
        from fastapi.testclient import TestClient
        from httpphone.main import create_app
        with self.assertLogs("httpphone.security", "WARNING") as logs:
            with TestClient(create_app(self.config)) as client:
                code = (self.root / "setup-code.txt").read_text().strip()
                client.app.state.providers.backup()
        self.assertTrue(any(f"Account setup code: {code}" in line for line in logs.output))
        self.assertEqual(len(list((self.root / "backups").glob("httpphone-*.sqlite3"))), 1)
        copy = next((self.root / "backups").glob("httpphone-*.sqlite3"))
        with closing(sqlite3.connect(copy)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertTrue(db.execute("SELECT count(*) FROM accounts").fetchone()[0] == 0)

    def test_a_damaged_database_stops_startup_instead_of_being_written_over(self):
        from httpphone.store import Store
        Store(self.config).initialize()
        path = Path(self.config.db)
        data = bytearray(path.read_bytes())
        for offset in range(4096 * 2, min(len(data), 4096 * 6)):
            data[offset] = 0xAB
        path.write_bytes(bytes(data))
        for extra in (".wal", "-wal", "-shm"):
            Path(str(path) + extra).unlink(missing_ok=True)
        with self.assertRaises(Exception) as caught:
            Store(self.config).initialize()
        self.assertTrue(isinstance(caught.exception, RuntimeError) or "malformed" in str(caught.exception).lower()
                        or "not a database" in str(caught.exception).lower(), caught.exception)
        self.assertEqual(path.read_bytes(), bytes(data), "the damaged file must not be modified")

    def test_every_connection_uses_full_synchronous_commits(self):
        from httpphone.store import Store
        store = Store(self.config)
        store.initialize()
        with store.connection() as db:
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")


if __name__ == "__main__":
    unittest.main()
