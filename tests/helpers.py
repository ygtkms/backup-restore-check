import gzip
import hashlib
import io
import os
import sqlite3
import tarfile
import time
import zipfile
from pathlib import Path


def make_tree(root: Path) -> Path:
    """A small app backup: SQLite db, uploads, mysqldump, checksum list."""
    (root / "db").mkdir(parents=True)
    con = sqlite3.connect(root / "db" / "app.sqlite3")
    con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)")
    con.executemany("INSERT INTO users(name) VALUES (?)", [("a",), ("b",)])
    con.commit()
    con.close()
    (root / "uploads").mkdir()
    (root / "uploads" / "logo.png").write_bytes(b"\x89PNG fake")
    dump = b"CREATE TABLE t (id int);\nINSERT INTO t VALUES (1);\n-- Dump completed on 2026-12-17 03:00:01\n"
    with gzip.open(root / "mysql.sql.gz", "wb") as fh:
        fh.write(dump)
    lines = []
    for rel in ("db/app.sqlite3", "uploads/logo.png"):
        digest = hashlib.sha256((root / rel).read_bytes()).hexdigest()
        lines.append(f"{digest}  {rel}")
    (root / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    return root


def tar_dir(src: Path, out: Path) -> Path:
    with tarfile.open(out, "w:gz") as tar:
        for p in sorted(src.rglob("*")):
            tar.add(p, arcname=p.relative_to(src).as_posix(), recursive=False)
    return out


def zip_dir(src: Path, out: Path) -> Path:
    with zipfile.ZipFile(out, "w") as zf:
        for p in sorted(src.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(src).as_posix())
    return out


def tar_with_member(out: Path, name: str, data: bytes = b"x", **attrs) -> Path:
    with tarfile.open(out, "w") as tar:
        info = tarfile.TarInfo(name)
        info.size = len(data) if attrs.get("type", tarfile.REGTYPE) == tarfile.REGTYPE else 0
        for k, v in attrs.items():
            setattr(info, k, v)
        tar.addfile(info, io.BytesIO(data) if info.size else None)
    return out


def age(path: Path, seconds: float) -> None:
    t = time.time() - seconds
    os.utime(path, (t, t))
