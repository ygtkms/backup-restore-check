# Changelog

## Unreleased

- `run --quiet` (`-q`) prints nothing when every job passes and only the failing jobs otherwise, so cron mails you only when a backup is broken.

## 0.1.0 (2026-12-17)

First release.

- Restores the newest backup matching a glob: tar (gz, bz2, xz, zst), zip, a single file or a directory.
- Safe extraction: refuses absolute paths, `..`, symlinks out of the sandbox, device files and archives larger than `max_unpacked`.
- Checks: `max_age`, `min_size`, `exists`, `min_files`, `sha256sums`, `sqlite`, `gzip`, `sql_dump`, `contains`, `command`.
- Reports as text, JSON or JUnit XML, plus Prometheus textfile metrics written atomically.
- Exit codes 0, 1 and 2 for cron, systemd and CI.
