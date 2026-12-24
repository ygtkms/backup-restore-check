"""Render results as text, JSON, JUnit XML or Prometheus textfile metrics."""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path
from xml.etree import ElementTree as ET

from .runner import JobResult


def text(results: list[JobResult], color: bool = False, quiet: bool = False) -> str:
    """Human-readable report. With quiet, passing jobs are left out and an
    all-green run renders as an empty string, so cron only mails on failure."""
    if quiet:
        results = [r for r in results if not r.ok]
        if not results:
            return ""

    def paint(s: str, code: str) -> str:
        return f"\033[{code}m{s}\033[0m" if color else s

    lines = []
    for r in results:
        status = paint("PASS", "32") if r.ok else paint("FAIL", "31")
        lines.append(f"{status} {r.job} ({r.seconds:.1f}s)")
        for c in r.checks:
            mark = paint("ok  ", "32") if c.ok else paint("FAIL", "31")
            lines.append(f"  {mark} {c.name}: {c.detail}")
        if r.restore_dir:
            lines.append(f"  restored copy kept at {r.restore_dir}")
    passed = sum(r.ok for r in results)
    lines.append(f"{passed}/{len(results)} job(s) passed")
    return "\n".join(lines)


def as_json(results: list[JobResult]) -> str:
    return json.dumps({
        "ok": all(r.ok for r in results),
        "generated_at": int(time.time()),
        "jobs": [{
            "job": r.job, "ok": r.ok, "source": r.source, "backup_bytes": r.backup_bytes,
            "backup_age_seconds": r.backup_age, "restored_bytes": r.restored_bytes,
            "seconds": round(r.seconds, 3), "restore_dir": r.restore_dir,
            "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail,
                        "seconds": round(c.seconds, 3)} for c in r.checks],
        } for r in results],
    }, indent=2)


def junit(results: list[JobResult]) -> str:
    suites = ET.Element("testsuites", name="backup-restore-check")
    for r in results:
        suite = ET.SubElement(suites, "testsuite", name=r.job, tests=str(len(r.checks)),
                              failures=str(r.failed), time=f"{r.seconds:.3f}")
        for c in r.checks:
            case = ET.SubElement(suite, "testcase", classname=r.job, name=c.name, time=f"{c.seconds:.3f}")
            if not c.ok:
                ET.SubElement(case, "failure", message=c.detail).text = c.detail
    return ET.tostring(suites, encoding="unicode", xml_declaration=True)


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def prometheus(results: list[JobResult], now: float | None = None) -> str:
    now = time.time() if now is None else now
    metrics = {
        "success": ("gauge", "1 if the last restore test passed every check, else 0"),
        "last_run_timestamp_seconds": ("gauge", "Unix time of the last restore test"),
        "duration_seconds": ("gauge", "How long the last restore test took"),
        "checks_failed": ("gauge", "Number of failed checks in the last restore test"),
        "backup_age_seconds": ("gauge", "Age of the tested backup when it was tested"),
        "backup_size_bytes": ("gauge", "Size of the tested backup"),
        "restored_bytes": ("gauge", "Bytes written while restoring the backup"),
    }
    out = []
    for key, (kind, help_text) in metrics.items():
        name = f"backup_restore_check_{key}"
        out.append(f"# HELP {name} {help_text}")
        out.append(f"# TYPE {name} {kind}")
        for r in results:
            value = {
                "success": 1 if r.ok else 0,
                "last_run_timestamp_seconds": int(now),
                "duration_seconds": round(r.seconds, 3),
                "checks_failed": r.failed,
                "backup_age_seconds": None if r.backup_age is None else round(r.backup_age, 3),
                "backup_size_bytes": r.backup_bytes,
                "restored_bytes": r.restored_bytes,
            }[key]
            if value is not None:
                out.append(f'{name}{{backup_job="{_label(r.job)}"}} {value}')
    return "\n".join(out) + "\n"


def write_atomic(path: Path, content: str) -> None:
    """node_exporter's textfile collector can read a half-written file. Rename is atomic."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
