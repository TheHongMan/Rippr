"""Choose which yt-dlp to run, before anything imports it.

PyInstaller freezes yt-dlp at build time, and sites change faster than releases
ship, which is the most common reason a downloader "suddenly stops working".
Rippr can fetch a newer yt-dlp (and the matching yt-dlp-ejs) from PyPI into its
data folder (see updater.py). This module puts that newer copy first on
sys.path at launch, after re-checking its SHA-256 digests, and falls back to the
bundled copy if it fails to import.

Must be imported and `activate()`d before any `import yt_dlp`.
"""

from __future__ import annotations

import json
import os
import sys
from importlib import metadata

from . import paths

STATE: dict = {
    "bundled": None,      # version frozen into this build
    "active": None,       # version actually imported
    "source": "bundled",  # 'bundled' | 'updated'
    "error": None,
}


def _version_key(v: str) -> tuple:
    out = []
    for part in str(v).replace("-", ".").split("."):
        out.append(int(part) if part.isdigit() else 0)
    return tuple(out)


def _bundled_version() -> str | None:
    try:
        return metadata.version("yt-dlp")
    except metadata.PackageNotFoundError:
        return None


def manifest_path():
    return paths.engine_dir() / "current.json"


def _bad_path():
    return paths.engine_dir() / "bad.json"


def read_manifest() -> dict | None:
    try:
        with open(manifest_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _bad_versions() -> set[str]:
    try:
        with open(_bad_path(), encoding="utf-8") as fh:
            return set(json.load(fh))
    except (OSError, ValueError, TypeError):
        return set()


def _mark_bad(version: str) -> None:
    bad = _bad_versions() | {version}
    try:
        with open(_bad_path(), "w", encoding="utf-8") as fh:
            json.dump(sorted(bad), fh)
    except OSError:
        pass


def _purge_modules() -> None:
    for name in list(sys.modules):
        if name == "yt_dlp" or name.startswith(("yt_dlp.", "yt_dlp_ejs", "yt_dlp_plugins")):
            del sys.modules[name]


def activate() -> dict:
    STATE["bundled"] = _bundled_version()
    manifest = None if os.environ.get("RIPPR_BUNDLED_ENGINE") else read_manifest()
    inserted: list[str] = []

    if manifest:
        version = str(manifest.get("version", ""))
        files = manifest.get("files") or []
        usable = (
            version
            and version not in _bad_versions()
            and (STATE["bundled"] is None or _version_key(version) > _version_key(STATE["bundled"]))
            and files
        )
        if usable:
            from .netutil import sha256_file
            folder = paths.engine_dir() / version
            try:
                for entry in files:
                    path = folder / entry["name"]
                    if sha256_file(path) != entry["sha256"]:
                        raise ValueError(f"{entry['name']} failed its checksum")
                    inserted.append(str(path))
            except Exception as ex:
                inserted = []
                STATE["error"] = f"Ignored engine {version}: {ex}"
            if inserted:
                for p in reversed(inserted):
                    sys.path.insert(0, p)

    try:
        import yt_dlp  # noqa: F401
        from yt_dlp.version import __version__ as active
        if inserted and active != manifest.get("version"):
            raise ImportError(f"expected {manifest.get('version')}, imported {active}")
        STATE["active"] = active
        STATE["source"] = "updated" if inserted else "bundled"
    except Exception as ex:
        if not inserted:
            raise
        # The update is broken: forget it and run the copy we shipped with.
        _mark_bad(str(manifest.get("version")))
        STATE["error"] = f"Engine {manifest.get('version')} failed to load ({ex}); using the bundled one"
        for p in inserted:
            while p in sys.path:
                sys.path.remove(p)
        _purge_modules()
        import yt_dlp  # noqa: F401
        from yt_dlp.version import __version__ as active
        STATE["active"] = active
        STATE["source"] = "bundled"
    return dict(STATE)
