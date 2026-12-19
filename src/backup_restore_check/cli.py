"""Command line entry point."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, report
from .config import ConfigError, load
from .runner import run_job

EXAMPLE = '''# backup-restore-check job file. Each [[job]] tests the newest backup that
# matches "source". Run: backup-restore-check run this-file.toml

[[job]]
name = "app-nightly"
source = "/var/backups/app/app-*.tar.gz"   # glob, newest match wins
max_age = "26h"                            # fail if the newest backup is older
min_size = "1MB"                           # fail if it is suspiciously small
max_unpacked = "20GB"                      # refuse archives that unpack past this

[[job.check]]
type = "exists"
paths = ["db/app.sqlite3", "uploads/**"]

[[job.check]]
type = "sqlite"
path = "db/app.sqlite3"

[[job.check]]
type = "sha256sums"
path = "SHA256SUMS"

[[job]]
name = "mysql-dump"
source = "/var/backups/mysql/*.sql.gz"

[[job.check]]
type = "gzip"
path = "*.sql.gz"

[[job.check]]
type = "sql_dump"          # catches dumps cut short by a full disk or a killed job
path = "*.sql.gz"
tool = "mysqldump"
'''

EXIT_OK, EXIT_FAILED, EXIT_CONFIG = 0, 1, 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="backup-restore-check",
        description="Restore your backups into a sandbox and check that they actually work.")
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run the jobs in a TOML file")
    run.add_argument("config", type=Path)
    run.add_argument("--job", action="append", help="run only this job (repeatable)")
    run.add_argument("--format", choices=["text", "json", "junit"], default="text")
    run.add_argument("--output", type=Path, help="write the report here instead of stdout")
    run.add_argument("--prometheus", type=Path, metavar="FILE",
                     help="also write metrics for node_exporter's textfile collector")
    run.add_argument("--workdir", type=Path, help="where to restore (default: system temp dir)")
    run.add_argument("--keep", action="store_true", help="keep the restored copy for inspection")
    run.add_argument("-q", "--quiet", action="store_true",
                     help="text report only: print nothing when every job passes, only failing jobs otherwise")

    sub.add_parser("example", help="print an example job file")
    validate = sub.add_parser("validate", help="check a job file without running it")
    validate.add_argument("config", type=Path)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "example":
        print(EXAMPLE, end="")
        return EXIT_OK
    try:
        jobs = load(args.config)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    if args.command == "validate":
        print(f"{args.config}: {len(jobs)} job(s), "
              f"{sum(len(j.checks) for j in jobs)} check(s), valid")
        return EXIT_OK

    if args.job:
        unknown = set(args.job) - {j.name for j in jobs}
        if unknown:
            print(f"config error: no job named {', '.join(sorted(unknown))}", file=sys.stderr)
            return EXIT_CONFIG
        jobs = [j for j in jobs if j.name in args.job]
    if args.workdir:
        args.workdir.mkdir(parents=True, exist_ok=True)

    results = [run_job(j, workdir=args.workdir, keep=args.keep) for j in jobs]
    color = args.format == "text" and args.output is None and sys.stdout.isatty()
    rendered = {"text": lambda: report.text(results, color=color, quiet=args.quiet),
                "json": lambda: report.as_json(results),
                "junit": lambda: report.junit(results)}[args.format]()
    if args.output:
        report.write_atomic(args.output, rendered + "\n")
    elif rendered:
        print(rendered)
    if args.prometheus:
        report.write_atomic(args.prometheus, report.prometheus(results))
    return EXIT_OK if all(r.ok for r in results) else EXIT_FAILED
