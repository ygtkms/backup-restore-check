"""Unpack tar and zip archives into a sandbox without trusting their contents.

A backup can be corrupt or tampered with. Extraction refuses absolute paths,
'..' components, links that point outside the sandbox, device files, and
archives that would unpack past a size limit (zip bombs).
"""
from __future__ import annotations

import os
import shutil
import tarfile
import zipfile
from pathlib import Path


class ExtractError(Exception):
    pass


TAR_SUFFIXES = (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".tar.zst")


def archive_kind(path: Path) -> str:
    name = path.name.lower()
    if path.is_dir():
        return "dir"
    if name.endswith(".zip"):
        return "zip"
    if name.endswith(".tar.zst"):
        return "tar.zst"
    if name.endswith(TAR_SUFFIXES):
        return "tar"
    return "file"


def _safe_target(dest: Path, member: str) -> Path:
    if not member or member.startswith(("/", "\\")) or (len(member) > 1 and member[1] == ":"):
        raise ExtractError(f"absolute path in archive: {member!r}")
    norm = member.replace("\\", "/")
    if ".." in norm.split("/"):
        raise ExtractError(f"path escapes the restore folder: {member!r}")
    target = (dest / norm).resolve()
    if target != dest and dest not in target.parents:
        raise ExtractError(f"path escapes the restore folder: {member!r}")
    return target


def _extract_tar(src: Path, dest: Path, limit: int) -> int:
    total = 0
    try:
        with tarfile.open(src, "r:*") as tar:
            for m in tar:
                _safe_target(dest, m.name)
                if m.isdev() or m.isfifo():
                    raise ExtractError(f"device or fifo in archive: {m.name!r}")
                if m.islnk():
                    _safe_target(dest, m.linkname)
                elif m.issym():
                    if m.linkname.startswith("/"):
                        raise ExtractError(f"absolute symlink in archive: {m.name!r}")
                    joined = os.path.normpath(os.path.join(os.path.dirname(m.name), m.linkname))
                    if joined == ".." or joined.startswith("../"):
                        raise ExtractError(f"symlink points outside the restore folder: {m.name!r}")
                total += max(m.size, 0)
                if total > limit:
                    raise ExtractError(f"archive unpacks to more than {limit} bytes")
            # "data" filter (3.12+) adds its own checks on top of ours.
            if hasattr(tarfile, "data_filter"):
                tar.extractall(dest, filter="data")
            else:  # pragma: no cover
                tar.extractall(dest)
    except (tarfile.TarError, EOFError, OSError) as exc:
        raise ExtractError(f"cannot read tar archive: {exc}") from exc
    return total


def _extract_zip(src: Path, dest: Path, limit: int) -> int:
    total = 0
    try:
        with zipfile.ZipFile(src) as zf:
            bad = zf.testzip()
            if bad is not None:
                raise ExtractError(f"CRC error in zip member {bad!r}")
            for info in zf.infolist():
                _safe_target(dest, info.filename)
                mode = (info.external_attr >> 16) & 0o170000
                if mode == 0o120000:
                    raise ExtractError(f"symlink in zip archive: {info.filename!r}")
                total += info.file_size
                if total > limit:
                    raise ExtractError(f"archive unpacks to more than {limit} bytes")
            zf.extractall(dest)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError) as exc:
        raise ExtractError(f"cannot read zip archive: {exc}") from exc
    return total


# A .tar.zst is decompressed to a temporary .tar first. The temporary file is capped so a
# small archive that inflates to something huge cannot fill the disk before the tar size
# check runs: tar adds headers and padding, so allow the unpack limit twice over plus slack.
ZST_SLACK = 64 * 1024 * 1024
CHUNK = 1 << 20


def _zstd_stream(src: Path):
    """Yield decompressed chunks: the standard library on Python 3.14+, else the zstd command."""
    try:
        from compression import zstd  # Python 3.14+
    except ImportError:
        zstd = None
    if zstd is not None:
        try:
            with zstd.open(src, "rb") as fh:
                while chunk := fh.read(CHUNK):
                    yield chunk
        except zstd.ZstdError as exc:
            raise ExtractError(f"cannot read zstd archive: {exc}") from exc
        return
    exe = shutil.which("zstd")
    if not exe:
        raise ExtractError("this is a .tar.zst archive: install the zstd command or use Python 3.14+")
    import subprocess
    proc = subprocess.Popen([exe, "-dc", str(src)], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        while chunk := proc.stdout.read(CHUNK):
            yield chunk
        if proc.wait() != 0:
            raise ExtractError(f"zstd failed: {proc.stderr.read().decode(errors='replace').strip()}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stdout.close()
        proc.stderr.close()


def _extract_zst(src: Path, dest: Path, limit: int) -> int:
    tmp_tar = dest.parent / (dest.name + ".tar")
    cap = 2 * limit + ZST_SLACK
    written = 0
    try:
        with tmp_tar.open("wb") as out:
            for chunk in _zstd_stream(src):
                written += len(chunk)
                if written > cap:
                    raise ExtractError(f"archive unpacks to more than {limit} bytes")
                out.write(chunk)
        return _extract_tar(tmp_tar, dest, limit)
    finally:
        tmp_tar.unlink(missing_ok=True)


def restore(src: Path, dest: Path, limit: int) -> tuple[str, int]:
    """Put a copy of the backup under dest. Returns (kind, bytes restored)."""
    dest.mkdir(parents=True, exist_ok=True)
    dest = dest.resolve()
    kind = archive_kind(src)
    if kind == "tar":
        return kind, _extract_tar(src, dest, limit)
    if kind == "tar.zst":
        return kind, _extract_zst(src, dest, limit)
    if kind == "zip":
        return kind, _extract_zip(src, dest, limit)
    if kind == "dir":
        shutil.copytree(src, dest, dirs_exist_ok=True, symlinks=True)
        return kind, sum(p.stat().st_size for p in dest.rglob("*") if p.is_file())
    shutil.copy2(src, dest / src.name)
    return kind, src.stat().st_size
