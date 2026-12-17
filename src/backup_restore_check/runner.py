"""Run one job: find the newest backup, restore it into a sandbox, run checks."""
from __future__ import annotations

import glob
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .checks import CheckResult, run_check
from .config import Job
from .extract import ExtractError, restore
from .units import human_duration, human_size


@dataclass
class JobResult:
    job: str
    source: str | None = None
    backup_bytes: int | None = None
    backup_age: float | None = None
    restored_bytes: int | None = None
    seconds: float = 0.0
    checks: list[CheckResult] = field(default_factory=list)
    restore_dir: str | None = None

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)

    @property
    def failed(self) -> int:
        return sum(1 for c in self.checks if not c.ok)


def find_backup(pattern: str) -> Path | None:
    """The newest file or directory matching pattern (by modification time)."""
    expanded = str(Path(pattern).expanduser())
    matches = [Path(p) for p in glob.glob(expanded, recursive=True)]
    if not matches:
        return None
    return max(matches, key=lambda p: p.stat().st_mtime)


def run_job(job: Job, workdir: Path | None = None, keep: bool = False,
            now: float | None = None) -> JobResult:
    start = time.monotonic()
    now = time.time() if now is None else now
    result = JobResult(job=job.name)

    def add(name: str, ok: bool, detail: str, t0: float) -> bool:
        result.checks.append(CheckResult(name, ok, detail, time.monotonic() - t0))
        return ok

    t0 = time.monotonic()
    backup = find_backup(job.source)
    if backup is None:
        add("found", False, f"nothing matches {job.source}", t0)
        result.seconds = time.monotonic() - start
        return result
    result.source = str(backup)
    stat = backup.stat()
    result.backup_age = max(now - stat.st_mtime, 0.0)
    result.backup_bytes = (sum(p.stat().st_size for p in backup.rglob("*") if p.is_file())
                           if backup.is_dir() else stat.st_size)
    add("found", True, f"{backup.name}, {human_size(result.backup_bytes)}, "
        f"{human_duration(result.backup_age)} old", t0)

    if job.max_age is not None:
        add("max_age", result.backup_age <= job.max_age,
            f"{human_duration(result.backup_age)} old, limit {human_duration(job.max_age)}", time.monotonic())
    if job.min_size is not None:
        add("min_size", result.backup_bytes >= job.min_size,
            f"{human_size(result.backup_bytes)}, need at least {human_size(job.min_size)}", time.monotonic())

    sandbox = Path(tempfile.mkdtemp(prefix=f"brc-{job.name}-", dir=workdir))
    try:
        t0 = time.monotonic()
        root = sandbox / "restore"
        try:
            kind, restored = restore(backup, root, job.max_unpacked)
        except ExtractError as exc:
            add("restore", False, str(exc), t0)
        else:
            result.restored_bytes = restored
            add("restore", True, f"{kind}, {human_size(restored)} restored", t0)
            root = root.resolve()
            for spec in job.checks:
                t0 = time.monotonic()
                res = run_check(root, spec, backup)
                res.seconds = time.monotonic() - t0
                result.checks.append(res)
    finally:
        if keep:
            result.restore_dir = str(sandbox)
        else:
            shutil.rmtree(sandbox, ignore_errors=True)
    result.seconds = time.monotonic() - start
    return result
