"""Load and validate the TOML job file."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .units import parse_duration, parse_size

CHECK_TYPES = {"exists", "min_files", "sha256sums", "sqlite", "gzip", "sql_dump", "contains", "command"}
DEFAULT_MAX_UNPACKED = "50GB"


class ConfigError(Exception):
    pass


@dataclass
class Job:
    name: str
    source: str
    max_age: float | None = None
    min_size: int | None = None
    max_unpacked: int = field(default_factory=lambda: parse_size(DEFAULT_MAX_UNPACKED))
    checks: list[dict[str, Any]] = field(default_factory=list)


def _require(table: dict, key: str, where: str, kind: type = str) -> Any:
    if key not in table:
        raise ConfigError(f"{where}: missing '{key}'")
    if not isinstance(table[key], kind):
        raise ConfigError(f"{where}: '{key}' must be {kind.__name__}")
    return table[key]


def _validate_check(check: Any, where: str) -> dict[str, Any]:
    if not isinstance(check, dict):
        raise ConfigError(f"{where}: each check must be a table")
    ctype = _require(check, "type", where)
    if ctype not in CHECK_TYPES:
        raise ConfigError(f"{where}: unknown check type {ctype!r}, expected one of {sorted(CHECK_TYPES)}")
    out = dict(check)
    if ctype == "exists":
        paths = _require(check, "paths", where, list)
        if not paths or not all(isinstance(p, str) for p in paths):
            raise ConfigError(f"{where}: 'paths' must be a non-empty list of strings")
    elif ctype == "min_files":
        n = _require(check, "count", where, int)
        if n < 1:
            raise ConfigError(f"{where}: 'count' must be at least 1")
    elif ctype in ("sha256sums", "sqlite", "gzip", "sql_dump"):
        _require(check, "path", where)
    elif ctype == "contains":
        _require(check, "path", where)
        _require(check, "text", where)
    elif ctype == "command":
        run = _require(check, "run", where, list)
        if not run or not all(isinstance(a, str) for a in run):
            raise ConfigError(f"{where}: 'run' must be a list of strings, "
                              'e.g. ["pg_restore", "--list", "{restore_dir}/db.dump"]')
        try:
            out["timeout"] = parse_duration(check.get("timeout", "10m"))
        except ValueError as exc:
            raise ConfigError(f"{where}: {exc}") from exc
    return out


def load(path: Path) -> list[Job]:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: invalid TOML: {exc}") from exc
    raw_jobs = data.get("job")
    if not isinstance(raw_jobs, list) or not raw_jobs:
        raise ConfigError(f"{path}: define at least one [[job]] table")
    jobs: list[Job] = []
    names: set[str] = set()
    for i, raw in enumerate(raw_jobs):
        where = f"job[{i}]"
        name = _require(raw, "name", where)
        where = f"job '{name}'"
        if name in names:
            raise ConfigError(f"{where}: duplicate job name")
        names.add(name)
        job = Job(name=name, source=_require(raw, "source", where))
        try:
            if "max_age" in raw:
                job.max_age = parse_duration(raw["max_age"])
            if "min_size" in raw:
                job.min_size = parse_size(raw["min_size"])
            if "max_unpacked" in raw:
                job.max_unpacked = parse_size(raw["max_unpacked"])
        except ValueError as exc:
            raise ConfigError(f"{where}: {exc}") from exc
        checks = raw.get("check", [])
        if not isinstance(checks, list):
            raise ConfigError(f"{where}: use [[job.check]] tables for checks")
        job.checks = [_validate_check(c, f"{where} check[{j}]") for j, c in enumerate(checks)]
        jobs.append(job)
    return jobs
