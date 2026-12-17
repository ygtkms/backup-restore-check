import gzip
import sys
import tempfile
import unittest
from pathlib import Path

from backup_restore_check.checks import run_check
from helpers import make_tree


class ChecksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_tree(Path(self.tmp.name) / "r").resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def run_spec(self, **spec):
        if spec["type"] == "command":
            spec.setdefault("timeout", 30.0)
        return run_check(self.root, spec, self.root)

    def test_exists(self):
        self.assertTrue(self.run_spec(type="exists", paths=["db/app.sqlite3", "uploads/*"]).ok)
        res = self.run_spec(type="exists", paths=["missing.txt"])
        self.assertFalse(res.ok)
        self.assertIn("missing.txt", res.detail)

    def test_min_files(self):
        self.assertTrue(self.run_spec(type="min_files", count=3).ok)
        self.assertFalse(self.run_spec(type="min_files", count=100).ok)

    def test_sha256sums(self):
        self.assertTrue(self.run_spec(type="sha256sums", path="SHA256SUMS").ok)
        (self.root / "uploads" / "logo.png").write_bytes(b"changed")
        res = self.run_spec(type="sha256sums", path="SHA256SUMS")
        self.assertFalse(res.ok)
        self.assertIn("mismatch", res.detail)

    def test_sha256sums_cannot_read_outside_restore(self):
        (self.root / "SHA256SUMS").write_text("0" * 64 + "  ../../etc/passwd\n")
        res = self.run_spec(type="sha256sums", path="SHA256SUMS")
        self.assertFalse(res.ok)
        self.assertIn("outside", res.detail)

    def test_sqlite(self):
        self.assertTrue(self.run_spec(type="sqlite", path="db/app.sqlite3").ok)
        self.assertFalse(self.run_spec(type="sqlite", path="db/app.sqlite3", min_tables=5).ok)
        (self.root / "db" / "app.sqlite3").write_bytes(b"not a database at all" * 100)
        self.assertFalse(self.run_spec(type="sqlite", path="db/app.sqlite3").ok)

    def test_gzip_detects_truncation(self):
        self.assertTrue(self.run_spec(type="gzip", path="*.sql.gz").ok)
        p = self.root / "mysql.sql.gz"
        p.write_bytes(p.read_bytes()[:-10])
        self.assertFalse(self.run_spec(type="gzip", path="mysql.sql.gz").ok)

    def test_sql_dump_trailer(self):
        self.assertTrue(self.run_spec(type="sql_dump", path="mysql.sql.gz", tool="mysqldump").ok)
        with gzip.open(self.root / "cut.sql.gz", "wb") as fh:
            fh.write(b"CREATE TABLE t (id int);\nINSERT INTO t VALUES (1),(2")
        res = self.run_spec(type="sql_dump", path="cut.sql.gz")
        self.assertFalse(res.ok)
        self.assertIn("truncated", res.detail)

    def test_glob_requires_every_match_to_pass(self):
        with gzip.open(self.root / "cut.sql.gz", "wb") as fh:
            fh.write(b"INSERT INTO t VALUES (1")
        self.assertFalse(self.run_spec(type="sql_dump", path="*.sql.gz").ok)
        self.assertFalse(self.run_spec(type="gzip", path="nothing/*.gz").ok)

    def test_contains(self):
        self.assertTrue(self.run_spec(type="contains", path="mysql.sql.gz", text="CREATE TABLE t").ok)
        self.assertFalse(self.run_spec(type="contains", path="mysql.sql.gz", text="DROP DATABASE").ok)

    def test_command(self):
        ok = self.run_spec(type="command", run=[sys.executable, "-c",
                           "import os,sys; sys.exit(0 if os.path.isdir(sys.argv[1]) else 3)", "{restore_dir}/db"])
        self.assertTrue(ok.ok, ok.detail)
        script = "import sys; print('boom', file=sys.stderr); sys.exit(4)"
        bad = self.run_spec(type="command", run=[sys.executable, "-c", script])
        self.assertFalse(bad.ok)
        self.assertIn("exit 4", bad.detail)
        self.assertIn("boom", bad.detail)
        self.assertFalse(self.run_spec(type="command", run=["definitely-not-a-real-binary"]).ok)
        slow = self.run_spec(type="command", run=[sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.5)
        self.assertFalse(slow.ok)
        self.assertIn("timed out", slow.detail)
