"""Keep the download engine (yt-dlp) current without a new Rippr release.

Checks PyPI for a newer yt-dlp, makes sure it can run inside this build (Python
version, the bundled curl_cffi, the yt-dlp-ejs version it pins), then downloads
the pure-Python wheels into %LOCALAPPDATA%\\Rippr\\engine\\<version>\\, each
verified against PyPI's SHA-256 digest. bootstrap.py loads it on next launch.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import threading
import time
from importlib import metadata
from typing import Callable

from . import bootstrap, netutil, paths

PYPI = "https://pypi.org/pypi/{name}/json"
PYPI_VERSION = "https://pypi.org/pypi/{name}/{version}/json"

_lock = threading.Lock()


def _key(v: str) -> tuple:
    return bootstrap._version_key(v)


def _pure_wheel(files: list[dict]) -> dict | None:
    for f in files:
        name = f.get("filename", "")
        if name.endswith("-py3-none-any.whl") and f.get("digests", {}).get("sha256"):
            return f
    return None


def _requirement(requires: list[str], package: str, extra: str | None):
    """Find `package`'s requirement (optionally under `extra`) in Requires-Dist."""
    from packaging.requirements import Requirement
    for line in requires or []:
        try:
            req = Requirement(line)
        except Exception:
            continue
        if req.name.lower().replace("_", "-") != package:
            continue
        marker = str(req.marker or "")
        if extra is None and "extra" not in marker:
            return req
        if extra is not None and f'extra == "{extra}"' in marker:
            return req
    return None


def _installed(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def check() -> dict:
    """Ask PyPI about the newest yt-dlp. Never raises; errors come back in 'error'."""
    current = bootstrap.STATE.get("active") or bootstrap.STATE.get("bundled") or "0"
    result = {"current": current, "latest": None, "available": False, "compatible": True,
              "reason": "", "error": None, "checked": time.time()}
    try:
        meta = netutil.get_json(PYPI.format(name="yt-dlp"))
    except Exception as ex:
        result["error"] = f"Couldn't reach PyPI ({ex.__class__.__name__})"
        return result

    info = meta.get("info", {})
    latest = info.get("version")
    result["latest"] = latest
    if not latest or _key(latest) <= _key(current):
        return result
    result["available"] = True

    from packaging.specifiers import SpecifierSet
    try:
        if info.get("requires_python") and not SpecifierSet(info["requires_python"]).contains(
                platform.python_version()):
            result.update(compatible=False, reason="needs a newer Python than this build of Rippr")
            return result
        requires = info.get("requires_dist") or []
        curl_req = _requirement(requires, "curl-cffi", "curl-cffi")
        curl_have = _installed("curl_cffi") or _installed("curl-cffi")
        if curl_req and curl_have and not curl_req.specifier.contains(curl_have, prereleases=True):
            result.update(compatible=False,
                          reason="needs a newer curl_cffi than this build ships; the next Rippr release will include it")
            return result
        ejs_req = _requirement(requires, "yt-dlp-ejs", "default")
        ejs_pin = None
        if ejs_req:
            pins = [s.version for s in ejs_req.specifier if s.operator == "=="]
            ejs_pin = pins[0] if pins else None
        result["ejs"] = ejs_pin
        if not _pure_wheel(meta.get("urls", [])):
            result.update(compatible=False, reason="no installable package was published")
    except Exception as ex:
        result.update(compatible=False, reason=f"couldn't read its requirements ({ex})")
    return result


def install(found: dict, progress: Callable[[dict], None] | None = None,
            cancel: threading.Event | None = None) -> dict:
    """Download the yt-dlp release described by `check()` and make it the one
    the next launch uses. Returns the new manifest."""
    if not found.get("available") or not found.get("compatible"):
        raise RuntimeError("No compatible update to install")
    version = found["latest"]
    with _lock:
        folder = paths.engine_dir() / version
        folder.mkdir(parents=True, exist_ok=True)
        wanted = [("yt-dlp", version)]
        if found.get("ejs"):
            wanted.append(("yt-dlp-ejs", found["ejs"]))

        files = []
        for index, (package, ver) in enumerate(wanted):
            meta = netutil.get_json(PYPI_VERSION.format(name=package, version=ver))
            wheel = _pure_wheel(meta.get("urls", []))
            if not wheel:
                raise RuntimeError(f"No wheel for {package} {ver}")
            dest = folder / wheel["filename"]

            def report(received, total, _i=index):
                if progress:
                    progress({"state": "downloading", "file": _i + 1, "files": len(wanted),
                              "received": received, "total": total})

            if not (dest.is_file() and netutil.sha256_file(dest) == wheel["digests"]["sha256"]):
                netutil.download(wheel["url"], dest, sha256=wheel["digests"]["sha256"],
                                 size=int(wheel.get("size") or 0) or None, progress=report, cancel=cancel)
            files.append({"name": wheel["filename"], "sha256": wheel["digests"]["sha256"]})

        manifest = {"version": version, "files": files, "installed": time.time()}
        tmp = bootstrap.manifest_path().with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=1)
        os.replace(tmp, bootstrap.manifest_path())
        _prune(keep={version, str(bootstrap.STATE.get("active"))})
        return manifest


def revert() -> None:
    """Go back to the yt-dlp bundled with this build (takes effect on restart)."""
    try:
        bootstrap.manifest_path().unlink(missing_ok=True)
    except OSError:
        pass


def _prune(keep: set[str]) -> None:
    root = paths.engine_dir()
    for child in root.iterdir():
        if child.is_dir() and child.name not in keep:
            shutil.rmtree(child, ignore_errors=True)


def pending_version() -> str | None:
    """A downloaded update that will load on next launch, if any."""
    manifest = bootstrap.read_manifest()
    if not manifest:
        return None
    version = manifest.get("version")
    if version and version != bootstrap.STATE.get("active"):
        return version
    return None
