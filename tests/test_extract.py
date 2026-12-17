import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path

from backup_restore_check.extract import ExtractError, restore
from helpers import make_tree, tar_dir, tar_with_member, zip_dir

LIMIT = 10**9


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = make_tree(self.dir / "src")

    def tearDown(self):
        self.tmp.cleanup()

    def test_tar_and_zip_round_trip(self):
        for archive in (tar_dir(self.src, self.dir / "b.tar.gz"), zip_dir(self.src, self.dir / "b.zip")):
            dest = self.dir / ("out-" + archive.name)
            kind, size = restore(archive, dest, LIMIT)
            self.assertIn(kind, ("tar", "zip"))
            self.assertTrue((dest / "db" / "app.sqlite3").is_file())
            self.assertGreater(size, 0)

    def test_directory_and_single_file(self):
        kind, _ = restore(self.src, self.dir / "out-dir", LIMIT)
        self.assertEqual(kind, "dir")
        kind, _ = restore(self.src / "mysql.sql.gz", self.dir / "out-file", LIMIT)
        self.assertEqual(kind, "file")
        self.assertTrue((self.dir / "out-file" / "mysql.sql.gz").is_file())

    def test_rejects_traversal(self):
        archive = tar_with_member(self.dir / "evil.tar", "../../etc/cron.d/evil")
        with self.assertRaisesRegex(ExtractError, "escapes"):
            restore(archive, self.dir / "out", LIMIT)
        self.assertFalse((self.dir.parent / "etc").exists() and (self.dir.parent / "etc" / "cron.d" / "evil").exists())

    def test_rejects_absolute_path(self):
        archive = tar_with_member(self.dir / "abs.tar", "/etc/passwd")
        with self.assertRaisesRegex(ExtractError, "absolute"):
            restore(archive, self.dir / "out", LIMIT)

    def test_rejects_symlink_out_of_sandbox(self):
        archive = tar_with_member(self.dir / "link.tar", "innocent", type=tarfile.SYMTYPE, linkname="../../../root")
        with self.assertRaisesRegex(ExtractError, "outside"):
            restore(archive, self.dir / "out", LIMIT)

    def test_rejects_device_files(self):
        archive = tar_with_member(self.dir / "dev.tar", "sda", type=tarfile.BLKTYPE)
        with self.assertRaisesRegex(ExtractError, "device"):
            restore(archive, self.dir / "out", LIMIT)

    def test_size_limit_stops_zip_bombs(self):
        archive = self.dir / "bomb.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("zeros.bin", b"\0" * 2_000_000)
        with self.assertRaisesRegex(ExtractError, "more than"):
            restore(archive, self.dir / "out", 1_000_000)

    def test_corrupt_archive_is_reported(self):
        archive = tar_dir(self.src, self.dir / "b.tar.gz")
        data = archive.read_bytes()
        archive.write_bytes(data[: len(data) // 2])
        with self.assertRaisesRegex(ExtractError, "cannot read"):
            restore(archive, self.dir / "out", LIMIT)
