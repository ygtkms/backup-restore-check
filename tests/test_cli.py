import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from xml.etree import ElementTree as ET

from backup_restore_check.cli import main
from helpers import age, make_tree, tar_dir

CONFIG = '''
[[job]]
name = "app"
source = "{dir}/backups/app-*.tar.gz"
max_age = "26h"
min_size = "100B"

[[job.check]]
type = "sqlite"
path = "db/app.sqlite3"

[[job.check]]
type = "sha256sums"
path = "SHA256SUMS"

[[job.check]]
type = "sql_dump"
path = "*.sql.gz"
'''


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "backups").mkdir()
        src = make_tree(self.dir / "src")
        old = tar_dir(src, self.dir / "backups" / "app-old.tar.gz")
        age(old, 7 * 86400)
        (src / "uploads" / "logo.png").write_bytes(b"newer upload")
        import hashlib
        rels = ("db/app.sqlite3", "uploads/logo.png")
        lines = [f"{hashlib.sha256((src / r).read_bytes()).hexdigest()}  {r}" for r in rels]
        (src / "SHA256SUMS").write_text("\n".join(lines) + "\n")
        self.newest = tar_dir(src, self.dir / "backups" / "app-new.tar.gz")
        self.cfg = self.dir / "jobs.toml"
        self.cfg.write_text(CONFIG.replace("{dir}", self.dir.as_posix()))

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_passing_run_tests_newest_backup(self):
        code, out, _ = self.cli("run", str(self.cfg), "--format", "json")
        self.assertEqual(code, 0, out)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertTrue(data["jobs"][0]["source"].endswith("app-new.tar.gz"))

    def test_stale_backup_fails_with_exit_1(self):
        age(self.newest, 3 * 86400)
        code, out, _ = self.cli("run", str(self.cfg))
        self.assertEqual(code, 1)
        self.assertIn("FAIL", out)
        self.assertIn("max_age", out)

    def test_prometheus_and_junit_output(self):
        prom = self.dir / "textfile" / "brc.prom"
        junit = self.dir / "report.xml"
        code, _, _ = self.cli("run", str(self.cfg), "--format", "junit", "--output", str(junit),
                              "--prometheus", str(prom))
        self.assertEqual(code, 0)
        text = prom.read_text()
        self.assertIn('backup_restore_check_success{backup_job="app"} 1', text)
        self.assertNotIn('{job=', text)  # node_exporter would rename it to exported_job
        self.assertIn("# TYPE backup_restore_check_backup_age_seconds gauge", text)
        suite = ET.parse(junit).getroot().find("testsuite")
        self.assertEqual(suite.get("failures"), "0")
        self.assertGreaterEqual(int(suite.get("tests")), 5)

    def test_corrupt_backup_fails(self):
        data = self.newest.read_bytes()
        self.newest.write_bytes(data[: len(data) // 3])
        code, out, _ = self.cli("run", str(self.cfg))
        self.assertEqual(code, 1)
        self.assertIn("restore", out)

    def test_missing_backup(self):
        for p in (self.dir / "backups").iterdir():
            p.unlink()
        code, out, _ = self.cli("run", str(self.cfg))
        self.assertEqual(code, 1)
        self.assertIn("nothing matches", out)

    def test_keep_leaves_restored_copy(self):
        code, out, _ = self.cli("run", str(self.cfg), "--keep", "--workdir", str(self.dir / "work"),
                                "--format", "json")
        self.assertEqual(code, 0)
        kept = Path(json.loads(out)["jobs"][0]["restore_dir"])
        self.assertTrue((kept / "restore" / "db" / "app.sqlite3").is_file())

    def test_config_errors_exit_2(self):
        bad = self.dir / "bad.toml"
        bad.write_text('[[job]]\nname = "x"\nsource = "/tmp/*"\n[[job.check]]\ntype = "teleport"\n')
        code, _, err = self.cli("run", str(bad))
        self.assertEqual(code, 2)
        self.assertIn("unknown check type", err)
        code, _, err = self.cli("run", str(self.cfg), "--job", "nope")
        self.assertEqual(code, 2)

    def test_misspelled_keys_are_rejected(self):
        cases = [
            ('max-age = "26h"', "job 'x': unknown key 'max-age', did you mean 'max_age'?"),
            ('[[job.check]]\ntype = "sqlite"\npath = "a.db"\nmin_table = 2',
             "check[0]: unknown key 'min_table', did you mean 'min_tables'?"),
            ('[[job.check]]\ntype = "exists"\npath = "a"',
             "check[0]: unknown key 'path', did you mean 'paths'?"),
        ]
        for extra, message in cases:
            with self.subTest(extra=extra):
                bad = self.dir / "typo.toml"
                bad.write_text(f'[[job]]\nname = "x"\nsource = "/tmp/*"\n{extra}\n')
                code, _, err = self.cli("validate", str(bad))
                self.assertEqual(code, 2)
                self.assertIn(message, err)

    def test_quiet_prints_nothing_when_all_pass(self):
        code, out, _ = self.cli("run", str(self.cfg), "--quiet")
        self.assertEqual(code, 0)
        self.assertEqual(out, "")

    def test_quiet_still_reports_failures(self):
        self.newest.write_bytes(self.newest.read_bytes()[:200])
        code, out, _ = self.cli("run", str(self.cfg), "-q")
        self.assertEqual(code, 1)
        self.assertIn("FAIL app", out)
        self.assertIn("0/1 job(s) passed", out)

    def test_example_config_is_valid(self):
        code, example, _ = self.cli("example")
        self.assertEqual(code, 0)
        path = self.dir / "example.toml"
        path.write_text(example)
        code, out, _ = self.cli("validate", str(path))
        self.assertEqual(code, 0)
        self.assertIn("2 job(s)", out)
