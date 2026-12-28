# Changelog

## Unreleased

- **Changed:** unknown keys in a job or check are now an error instead of being ignored. A typo such as `max-age` or `min_table` used to switch that check off without a word; `validate` now names the key and suggests the right one. Job files with extra keys need them removed.
- **Changed:** the Prometheus label is now `backup_job` instead of `job`. Metrics from node_exporter's textfile collector are scraped with the scrape job's own `job` label, so Prometheus renamed ours to `exported_job` and alerts that used `{{ $labels.job }}` showed the scrape job instead of the backup. Update queries and alerts that use `job=` on `backup_restore_check_*` metrics.
- `.tar.zst` backups are decompressed with Python's own zstd module on Python 3.14+, so the `zstd` command is no longer needed there.
- The temporary `.tar` made from a `.tar.zst` is capped while it is written, so a small archive that inflates to something huge stops early instead of filling the disk.
- `run --quiet` (`-q`) prints nothing when every job passes and only the failing jobs otherwise, so cron mails you only when a backup is broken.

## 0.1.0 (2026-12-17)

First release.

- Restores the newest backup matching a glob: tar (gz, bz2, xz, zst), zip, a single file or a directory.
- Safe extraction: refuses absolute paths, `..`, symlinks out of the sandbox, device files and archives larger than `max_unpacked`.
- Checks: `max_age`, `min_size`, `exists`, `min_files`, `sha256sums`, `sqlite`, `gzip`, `sql_dump`, `contains`, `command`.
- Reports as text, JSON or JUnit XML, plus Prometheus textfile metrics written atomically.
- Exit codes 0, 1 and 2 for cron, systemd and CI.
