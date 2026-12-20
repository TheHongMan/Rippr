"""Small, dependency-free HTTPS helpers with integrity checks.

Used to fetch optional components (FFmpeg, Deno) and download-engine updates.
Every binary that Rippr downloads is checked against a SHA-256 digest that the
publisher's API reports (GitHub release digests, PyPI file digests) before it is
used, and nothing is written outside Rippr's own data folder.
"""

from __future__ import annotations

import hashlib
import json
import os
import ssl
import threading
import urllib.request
from pathlib import Path
from typing import Callable

from . import __version__

USER_AGENT = f"Rippr/{__version__} (+https://github.com/TheHongMan/Rippr)"


class Cancelled(Exception):
    pass


class IntegrityError(Exception):
    pass


def _context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def get_json(url: str, timeout: float = 20) -> dict:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=_context()) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download(url: str, dest: Path, *, sha256: str, size: int | None = None,
             progress: Callable[[int, int], None] | None = None,
             cancel: threading.Event | None = None, timeout: float = 30) -> Path:
    """Stream `url` to `dest`, verifying size and SHA-256. On any failure the
    partial file is removed and an exception raised."""
    expected = sha256.lower().removeprefix("sha256:")
    tmp = dest.with_suffix(dest.suffix + ".part")
    digest = hashlib.sha256()
    received = 0
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_context()) as resp, \
                open(tmp, "wb") as out:
            total = int(resp.headers.get("Content-Length") or size or 0)
            while True:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                if progress:
                    progress(received, total)
        if size is not None and received != size:
            raise IntegrityError(f"Expected {size} bytes, got {received}")
        if digest.hexdigest() != expected:
            raise IntegrityError("The download didn't match its published checksum")
        os.replace(tmp, dest)
        return dest
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()
