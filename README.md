# backup-restore-check

[![CI](https://github.com/ygtkms/backup-restore-check/actions/workflows/ci.yml/badge.svg)](https://github.com/ygtkms/backup-restore-check/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![No dependencies](https://img.shields.io/badge/dependencies-none-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Most backup jobs report success when the archive is written. That tells you nothing about whether you can restore from it. A dump cut short by a full disk, a tarball truncated during upload or a SQLite file copied mid-write all look fine until the day you need them.

`backup-restore-check` takes the newest backup, restores it into a throwaway folder and checks the result. Run it from cron or a systemd timer after the nightly backup. It exits non-zero when something is wrong and can write Prometheus metrics, so a broken backup turns into an alert the next morning instead of a surprise during an outage.

A run with one healthy backup and one broken dump looks like this:

```text
$ backup-restore-check run jobs.toml
PASS site (0.1s)
  ok   found: site-2026-12-17.tar.gz, 1.1 MB, 2.4h old
  ok   max_age: 2.4h old, limit 26.0h
  ok   restore: tar, 1.2 MB restored
  ok   sha256sums: 42 file(s) match
  ok   sqlite: integrity ok, 1 table(s)
  ok   sql_dump: mysqldump completion trailer present
  ok   command: orders table has rows: exit 0
FAIL mysql-nightly (0.0s)
  ok   found: shop-2026-12-17.sql.gz, 812.4 MB, 3.1h old
  ok   restore: file, 812.4 MB restored
  FAIL sql_dump: shop-2026-12-17.sql.gz: no completion trailer at the end, the dump looks truncated
1/2 job(s) passed
```

## What it checks

| Check | Catches |
|---|---|
| `max_age`, `min_size` | The backup job stopped running, or wrote a near-empty file |
| restore | Corrupt or truncated `.tar`, `.tar.gz`, `.tar.bz2`, `.tar.xz`, `.tar.zst` and `.zip` archives |
| `exists`, `min_files` | Files or folders missing from the backup |
| `sha256sums` | Files that changed or went missing since the checksum list was written |
| `sqlite` | SQLite files that fail `PRAGMA integrity_check` or have no tables |
| `gzip` | Broken or truncated gzip streams |
| `sql_dump` | `mysqldump` and `pg_dump` output without its completion trailer, the usual sign of a dump that died halfway |
| `contains` | A file (gzip or plain) missing a string you expect |
| `command` | Anything else: `pg_restore --list`, a restore into a Docker container, an app's own health check |

Extraction never trusts the archive. Absolute paths, `..` components, symlinks that point outside the restore folder and device files are refused, and archives that would unpack past `max_unpacked` (default 50 GB) are stopped before anything is written. A tampered backup can't overwrite files on the machine that tests it.

## Install

Python 3.11 or newer. No third-party packages.

```sh
pip install git+https://github.com/ygtkms/backup-restore-check@v0.1.0
```

`.tar.zst` archives use Python's built-in zstd support on Python 3.14 and later, and the `zstd` command on older versions.

## Usage

Write a job file. `backup-restore-check example` prints a commented one.

```toml
[[job]]
name = "app-nightly"
source = "/var/backups/app/app-*.tar.gz"   # glob, the newest match is tested
max_age = "26h"
min_size = "1MB"

[[job.check]]
type = "sqlite"
path = "db/app.sqlite3"

[[job.check]]
type = "sha256sums"
path = "SHA256SUMS"

[[job.check]]
type = "command"
name = "pg_restore can read the dump"
run = ["pg_restore", "--list", "{restore_dir}/db.dump"]
timeout = "5m"
```

Paths in checks are relative to the restored copy and can be globs (`dumps/*.sql.gz`); every match has to pass. In `command`, `{restore_dir}` is the restored copy and `{backup}` is the original file. Sizes take `KB`, `MB`, `GB`, `KiB`, `MiB`, `GiB`; durations take `s`, `m`, `h`, `d`, `w` and combinations like `1h30m`.

```sh
backup-restore-check validate jobs.toml                     # check the file, run nothing
backup-restore-check run jobs.toml                          # human-readable report
backup-restore-check run jobs.toml --job app-nightly        # one job
backup-restore-check run jobs.toml --format json            # for scripts
backup-restore-check run jobs.toml --format junit --output report.xml   # for CI test reports
backup-restore-check run jobs.toml --keep --workdir /srv/scratch        # keep the restored copy to inspect it
backup-restore-check run jobs.toml --quiet                  # silent when everything passes
```

Cron mails whatever a job prints, so with `--quiet` you get a mail only when a backup fails:

```
30 6 * * * backup-restore-check run /etc/backup-restore-check/jobs.toml --quiet
```

Exit codes: `0` every job passed, `1` at least one check failed, `2` the job file is invalid.

## Monitoring with Prometheus

`--prometheus FILE` writes metrics in the format node_exporter's textfile collector reads. The file is replaced atomically, so the collector never sees half of it.

```sh
backup-restore-check run /etc/backup-restore-check/jobs.toml \
  --prometheus /var/lib/node_exporter/textfile_collector/backup_restore_check.prom
```

| Metric | Meaning |
|---|---|
| `backup_restore_check_success` | 1 if every check passed |
| `backup_restore_check_checks_failed` | Number of failed checks |
| `backup_restore_check_backup_age_seconds` | Age of the tested backup |
| `backup_restore_check_backup_size_bytes` | Size of the tested backup |
| `backup_restore_check_restored_bytes` | Bytes written by the restore |
| `backup_restore_check_duration_seconds` | Time the test took |
| `backup_restore_check_last_run_timestamp_seconds` | When the test last ran |

Each series carries a `backup_job` label with the job's name from the job file. It is not called `job`, because Prometheus gives every series it scrapes from node_exporter the scrape job's `job` label and would rename ours to `exported_job`.

Ready-made pieces are in [`examples/`](examples): a systemd service and timer, two alert rules (test failing, test not running) and a GitHub Actions workflow that publishes a JUnit report.

## Restoring safely

The tool restores into the system temp folder unless you pass `--workdir`. Large backups need that much free space there, so point `--workdir` at a scratch disk. The restored copy is deleted after the checks unless you pass `--keep`. Run it as a user that can read the backups but can't write to them.

## Development

```sh
pip install -e . ruff
PYTHONPATH=tests python -m unittest discover -s tests -v
ruff check src tests
```

## License

MIT
