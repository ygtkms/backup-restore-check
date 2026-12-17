"""Checks that run against a restored copy of a backup."""
from __future__ import annotations

import gzip
import hashlib
import shlex
import sqlite3
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Trailers the dump tools write as their very last lines. A dump cut short by
# a full disk or a killed process is still valid SQL up to the cut, so it
# imports "fine" and silently loses tables. The trailer is the cheap way to tell.
DUMP_TRAILERS = {
    "mysqldump": b"-- Dump completed",
    "pg_dump": b"-- PostgreSQL database dump complete",
}
TAIL_BYTES = 64 * 1024


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str
    seconds: float = 0.0


def _inside(root: Path, rel: str) -> Path:
    path = (root / rel).resolve()
    if path != root and root not in path.parents:
        raise ValueError(f"path {rel!r} points outside the restore folder")
    return path


def _open_maybe_gzip(path: Path):
    return gzip.open(path, "rb") if path.name.endswith(".gz") else path.open("rb")


def check_exists(root: Path, spec: dict[str, Any]) -> CheckResult:
    missing = [p for p in spec["paths"] if not any(root.glob(p))]
    if missing:
        return CheckResult("exists", False, "not found: " + ", ".join(missing))
    return CheckResult("exists", True, f"{len(spec['paths'])} path pattern(s) found")


def check_min_files(root: Path, spec: dict[str, Any]) -> CheckResult:
    count = sum(1 for p in root.rglob("*") if p.is_file())
    ok = count >= spec["count"]
    return CheckResult("min_files", ok, f"{count} files, need at least {spec['count']}")


def check_sha256sums(root: Path, spec: dict[str, Any]) -> CheckResult:
    """Verify a sha256sum-format list ("<hex>  <path>"). Paths are relative to the list."""
    sums = _inside(root, spec["path"])
    if not sums.is_file():
        return CheckResult("sha256sums", False, f"{spec['path']} not found")
    base = sums.parent
    bad, checked = [], 0
    for lineno, line in enumerate(sums.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            bad.append(f"line {lineno}: not '<sha256>  <file>'")
            continue
        digest, rel = parts[0].lower(), parts[1].lstrip("*")
        try:
            target = _inside(base, rel)
        except ValueError as exc:
            bad.append(str(exc))
            continue
        if not target.is_file():
            bad.append(f"{rel}: missing")
            continue
        h = hashlib.sha256()
        with target.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        checked += 1
        if h.hexdigest() != digest:
            bad.append(f"{rel}: checksum mismatch")
    if bad:
        shown = "; ".join(bad[:5]) + (f" (+{len(bad) - 5} more)" if len(bad) > 5 else "")
        return CheckResult("sha256sums", False, shown)
    if checked == 0:
        return CheckResult("sha256sums", False, f"{spec['path']} lists no files")
    return CheckResult("sha256sums", True, f"{checked} file(s) match")


def check_sqlite(root: Path, spec: dict[str, Any]) -> CheckResult:
    db = _inside(root, spec["path"])
    if not db.is_file():
        return CheckResult("sqlite", False, f"{spec['path']} not found")
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            result = con.execute("PRAGMA integrity_check").fetchall()
            tables = con.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        finally:
            con.close()
    except sqlite3.DatabaseError as exc:
        return CheckResult("sqlite", False, f"{spec['path']}: {exc}")
    if result != [("ok",)]:
        return CheckResult("sqlite", False, f"integrity_check: {result[0][0]}")
    need = spec.get("min_tables", 1)
    if tables < need:
        return CheckResult("sqlite", False, f"{tables} table(s), need at least {need}")
    return CheckResult("sqlite", True, f"integrity ok, {tables} table(s)")


def check_gzip(root: Path, spec: dict[str, Any]) -> CheckResult:
    path = _inside(root, spec["path"])
    if not path.is_file():
        return CheckResult("gzip", False, f"{spec['path']} not found")
    size = 0
    try:
        with gzip.open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                size += len(block)
    except (OSError, EOFError, zlib.error) as exc:
        return CheckResult("gzip", False, f"{spec['path']}: {exc}")
    return CheckResult("gzip", True, f"stream ok, {size} bytes uncompressed")


def check_sql_dump(root: Path, spec: dict[str, Any]) -> CheckResult:
    path = _inside(root, spec["path"])
    if not path.is_file():
        return CheckResult("sql_dump", False, f"{spec['path']} not found")
    tool = spec.get("tool")
    trailers = {tool: DUMP_TRAILERS[tool]} if tool in DUMP_TRAILERS else DUMP_TRAILERS
    tail = b""
    try:
        with _open_maybe_gzip(path) as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                tail = (tail + block)[-TAIL_BYTES:]
    except (OSError, EOFError, zlib.error) as exc:
        return CheckResult("sql_dump", False, f"{spec['path']}: {exc}")
    for name, marker in trailers.items():
        if marker in tail:
            return CheckResult("sql_dump", True, f"{name} completion trailer present")
    return CheckResult("sql_dump", False, f"{spec['path']}: no completion trailer at the end, the dump looks truncated")


def check_contains(root: Path, spec: dict[str, Any]) -> CheckResult:
    path = _inside(root, spec["path"])
    if not path.is_file():
        return CheckResult("contains", False, f"{spec['path']} not found")
    needle = spec["text"].encode()
    carry = b""
    with _open_maybe_gzip(path) as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            if needle in carry + block:
                return CheckResult("contains", True, f"{spec['path']} contains {spec['text']!r}")
            carry = block[-len(needle):]
    return CheckResult("contains", False, f"{spec['path']} does not contain {spec['text']!r}")


def check_command(root: Path, spec: dict[str, Any], source: Path) -> CheckResult:
    argv = [a.replace("{restore_dir}", str(root)).replace("{backup}", str(source)) for a in spec["run"]]
    label = spec.get("name") or shlex.join(spec["run"])
    try:
        proc = subprocess.run(argv, cwd=root, capture_output=True, timeout=spec["timeout"])
    except FileNotFoundError:
        return CheckResult(f"command: {label}", False, f"{argv[0]}: command not found")
    except subprocess.TimeoutExpired:
        return CheckResult(f"command: {label}", False, f"timed out after {spec['timeout']:.0f}s")
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).decode(errors="replace").strip().splitlines()
        return CheckResult(f"command: {label}", False,
                           f"exit {proc.returncode}" + (f": {err[-1]}" if err else ""))
    return CheckResult(f"command: {label}", True, "exit 0")


GLOB_CHARS = set("*?[")


def _expand(root: Path, spec: dict[str, Any], fn) -> CheckResult:
    """Let file checks take a glob ("dumps/*.sql.gz"). Every match must pass."""
    pattern = spec["path"]
    if not GLOB_CHARS & set(pattern):
        return fn(root, spec)
    matches = sorted(p for p in root.glob(pattern) if p.is_file())
    if not matches:
        return CheckResult(spec["type"], False, f"nothing matches {pattern}")
    results = [fn(root, {**spec, "path": m.relative_to(root).as_posix()}) for m in matches]
    failed = [r for r in results if not r.ok]
    if failed:
        return CheckResult(spec["type"], False, "; ".join(r.detail for r in failed[:5]))
    if len(results) == 1:
        return results[0]
    return CheckResult(spec["type"], True, f"{len(results)} files: {results[0].detail}")


def run_check(root: Path, spec: dict[str, Any], source: Path) -> CheckResult:
    try:
        if spec["type"] == "command":
            return check_command(root, spec, source)
        fn = {
            "exists": check_exists,
            "min_files": check_min_files,
            "sha256sums": check_sha256sums,
            "sqlite": check_sqlite,
            "gzip": check_gzip,
            "sql_dump": check_sql_dump,
            "contains": check_contains,
        }[spec["type"]]
        if "path" in spec:
            return _expand(root, spec, fn)
        return fn(root, spec)
    except ValueError as exc:
        return CheckResult(spec["type"], False, str(exc))
