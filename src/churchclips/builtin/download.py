"""Verified downloads: resumable, checked against the catalog's SHA-256."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

import httpx2

from churchclips.builtin.catalog import Download

Progress = Callable[[int, int], None]
"""Called with (bytes done, bytes total)."""
_CHUNK = 1024 * 1024


class DownloadError(RuntimeError):
    pass


def _verified_marker(path: Path) -> Path:
    return path.with_name(path.name + ".sha256")


def is_verified(path: Path, sha256: str) -> bool:
    """True when the file is there and was verified against this hash before (hashing a
    36 GB file again on every check would take minutes)."""
    marker = _verified_marker(path)
    return (
        path.is_file() and marker.is_file() and marker.read_text(encoding="utf-8").strip() == sha256
    )


def download(
    item: Download,
    dest: Path,
    progress: Progress | None = None,
    client: httpx2.Client | None = None,
) -> Path:
    """Fetch ``item`` to ``dest``, resuming a partial download, and verify its hash.
    Nothing unverified is ever left at ``dest``."""
    if is_verified(dest, item.sha256):
        if progress:
            progress(item.size, item.size)
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    digest = hashlib.sha256()
    done = 0
    if part.exists():
        with part.open("rb") as f:
            while chunk := f.read(_CHUNK):
                digest.update(chunk)
                done += len(chunk)
        if done > item.size:
            part.unlink()
            digest, done = hashlib.sha256(), 0

    own_client = client is None
    client = client or httpx2.Client(
        follow_redirects=True, timeout=httpx2.Timeout(30.0, read=120.0)
    )
    try:
        headers = {"Range": f"bytes={done}-"} if 0 < done < item.size else {}
        if done < item.size:
            with client.stream("GET", item.url, headers=headers) as response:
                if response.status_code == 200 and done:
                    digest, done = hashlib.sha256(), 0  # server ignored the range
                    mode = "wb"
                elif response.status_code in (200, 206):
                    mode = "ab" if done else "wb"
                else:
                    raise DownloadError(
                        f"Download of {item.filename} failed: HTTP {response.status_code}"
                    )
                with part.open(mode) as f:
                    for chunk in response.iter_bytes(_CHUNK):
                        f.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, item.size)
    except httpx2.HTTPError as exc:
        raise DownloadError(
            f"Download of {item.filename} was interrupted ({exc}). Run the command again to resume."
        ) from None
    finally:
        if own_client:
            client.close()

    if digest.hexdigest() != item.sha256:
        part.unlink(missing_ok=True)
        raise DownloadError(
            f"{item.filename} did not match its expected checksum and was deleted. "
            "Run the command again to download it afresh."
        )
    part.replace(dest)
    _verified_marker(dest).write_text(item.sha256 + "\n", encoding="utf-8")
    return dest
