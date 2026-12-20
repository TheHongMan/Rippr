"""Find, and optionally install, the helpers yt-dlp leans on.

FFmpeg merges HD video with its sound track and converts audio. A JavaScript
runtime (Deno, Node, Bun or QuickJS) lets yt-dlp solve YouTube's player
challenges so every format is offered. Neither ships inside Rippr.exe (they
would triple its size and slow every launch), so Rippr uses what is already on
the PC and offers a verified one-click install into its own folder otherwise.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

from . import netutil, paths

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

_cache_lock = threading.Lock()
_cache: dict[str, tuple[float, object]] = {}
_CACHE_TTL = 300


def _cached(key: str, fn):
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]
    value = fn()
    with _cache_lock:
        _cache[key] = (now, value)
    return value


def refresh() -> None:
    with _cache_lock:
        _cache.clear()


def _run_version(exe: str, args: list[str]) -> str:
    try:
        out = subprocess.run(
            [exe, *args], capture_output=True, text=True, timeout=15,
            creationflags=_NO_WINDOW, encoding="utf-8", errors="replace")
        return (out.stdout or "") + (out.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


def _version_tuple(text: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", text)
    return tuple(int(n) for n in nums[:3])


def _user_dirs() -> dict[str, Path]:
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    program_data = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    return {
        "winget": local / "Microsoft" / "WinGet" / "Links",
        "scoop": home / "scoop" / "shims",
        "choco": program_data / "chocolatey" / "bin",
        "pf_ffmpeg": program_files / "ffmpeg" / "bin",
        "c_ffmpeg": Path(r"C:\ffmpeg\bin"),
        "deno_home": home / ".deno" / "bin",
        "bun_home": home / ".bun" / "bin",
    }


# --- FFmpeg ------------------------------------------------------------------

def rippr_ffmpeg_dir() -> Path:
    return paths.components_dir() / "ffmpeg"


def _ffmpeg_candidates() -> list[tuple[Path, str]]:
    dirs = _user_dirs()
    found: list[tuple[Path, str]] = [(rippr_ffmpeg_dir(), "rippr")]
    which = shutil.which("ffmpeg")
    if which:
        found.append((Path(which).resolve().parent, "system"))
    for key in ("winget", "scoop", "choco", "pf_ffmpeg", "c_ffmpeg"):
        found.append((dirs[key], "system"))
    return found


def _detect_ffmpeg() -> dict:
    for folder, source in _ffmpeg_candidates():
        exe = folder / "ffmpeg.exe"
        if not exe.is_file():
            continue
        real = exe.resolve()
        out = _run_version(str(real), ["-hide_banner", "-version"])
        m = re.search(r"ffmpeg version (\S+)", out)
        if not m:
            continue
        probe = real.parent / "ffprobe.exe"
        return {
            "available": True,
            "dir": str(real.parent),
            "version": m.group(1).split("-")[0],
            "source": source,
            "ffprobe": probe.is_file(),
        }
    return {"available": False, "dir": None, "version": None, "source": None, "ffprobe": False}


def ffmpeg() -> dict:
    return _cached("ffmpeg", _detect_ffmpeg)


def ffmpeg_dir() -> str | None:
    return ffmpeg().get("dir")


# --- JavaScript runtime --------------------------------------------------------

def rippr_deno_path() -> Path:
    return paths.components_dir() / "deno" / "deno.exe"


def _first_existing(*candidates) -> str | None:
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def _detect_js() -> dict:
    """Return the runtimes yt-dlp should try, best first, plus a summary."""
    dirs = _user_dirs()
    runtimes: list[dict] = []

    deno = _first_existing(rippr_deno_path(), shutil.which("deno"), dirs["deno_home"] / "deno.exe")
    if deno:
        m = re.search(r"deno (\d+\.\d+\.\d+)", _run_version(deno, ["--version"]))
        if m and _version_tuple(m.group(1)) >= (2, 3, 0):
            runtimes.append({"name": "deno", "path": deno, "version": m.group(1),
                             "source": "rippr" if Path(deno) == rippr_deno_path() else "system"})

    node = shutil.which("node")
    if node:
        m = re.search(r"v(\d+\.\d+\.\d+)", _run_version(node, ["--version"]))
        if m and _version_tuple(m.group(1)) >= (22, 0, 0):
            runtimes.append({"name": "node", "path": node, "version": m.group(1), "source": "system"})

    bun = _first_existing(shutil.which("bun"), dirs["bun_home"] / "bun.exe")
    if bun:
        m = re.search(r"(\d+\.\d+\.\d+)", _run_version(bun, ["--version"]))
        if m and (1, 2, 11) <= _version_tuple(m.group(1)) <= (1, 3, 14):
            runtimes.append({"name": "bun", "path": bun, "version": m.group(1), "source": "system"})

    qjs = shutil.which("qjs")
    if qjs:
        runtimes.append({"name": "quickjs", "path": qjs, "version": "", "source": "system"})

    best = runtimes[0] if runtimes else None
    return {
        "available": bool(best),
        "name": best["name"] if best else None,
        "version": best["version"] if best else None,
        "source": best["source"] if best else None,
        "runtimes": runtimes,
    }


def js_runtime() -> dict:
    return _cached("js", _detect_js)


def ytdlp_js_runtimes() -> dict:
    """The `js_runtimes` option for yt-dlp: every usable runtime, best first."""
    rts = js_runtime().get("runtimes") or []
    return {rt["name"]: {"path": rt["path"]} for rt in rts} or {"deno": {}}


def status() -> dict:
    return {"ffmpeg": ffmpeg(), "js": js_runtime()}


# --- Installers ------------------------------------------------------------------

ProgressFn = Callable[[dict], None]


def _ffmpeg_source() -> dict:
    """Latest Gyan.dev 'essentials' build: the Windows FFmpeg linked from ffmpeg.org,
    with the SHA-256 digest GitHub publishes for the release asset."""
    rel = netutil.get_json("https://api.github.com/repos/GyanD/codexffmpeg/releases/latest")
    for asset in rel.get("assets", []):
        name = asset.get("name", "")
        if name.endswith("-essentials_build.zip"):
            digest = asset.get("digest") or ""
            if not digest.startswith("sha256:"):
                raise netutil.IntegrityError("No checksum published for the FFmpeg build")
            return {"url": asset["browser_download_url"], "sha256": digest,
                    "size": int(asset["size"]), "version": rel.get("tag_name", "")}
    raise RuntimeError("Couldn't find the FFmpeg download")


def _deno_source() -> dict:
    """Deno's official Windows wheel on PyPI (the same one `pip install yt-dlp[deno]`
    uses), with PyPI's SHA-256 digest."""
    meta = netutil.get_json("https://pypi.org/pypi/deno/json")
    for f in meta.get("urls", []):
        if f.get("filename", "").endswith("win_amd64.whl"):
            return {"url": f["url"], "sha256": f["digests"]["sha256"], "size": int(f["size"]),
                    "version": meta["info"]["version"]}
    raise RuntimeError("Couldn't find the Deno download")


def _extract_members(archive: Path, wanted: dict[str, Path]) -> None:
    """Copy archive members whose basename (lower-case) is a key of `wanted` to the
    mapped path. Only those exact files are written; archive paths are ignored, so
    nothing can escape the target folder."""
    with zipfile.ZipFile(archive) as zf:
        remaining = dict(wanted)
        for info in zf.infolist():
            base = info.filename.replace("\\", "/").rsplit("/", 1)[-1].lower()
            if base in remaining and not info.is_dir():
                target = remaining.pop(base)
                tmp = target.with_suffix(target.suffix + ".new")
                with zf.open(info) as src, open(tmp, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                os.replace(tmp, target)
        if remaining:
            raise RuntimeError("The download was missing " + ", ".join(sorted(remaining)))


class Installer:
    """Downloads one component on a background thread and reports progress."""

    def __init__(self, name: str, on_progress: ProgressFn):
        if name not in ("ffmpeg", "deno"):
            raise ValueError(name)
        self.name = name
        self._on_progress = on_progress
        self.cancel = threading.Event()
        self.thread = threading.Thread(target=self._run, name=f"install-{name}", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def _emit(self, state: str, **extra) -> None:
        self._on_progress({"component": self.name, "state": state, **extra})

    def _run(self) -> None:
        workdir = paths.components_dir() / f"_{self.name}_download"
        try:
            workdir.mkdir(parents=True, exist_ok=True)
            self._emit("resolving")
            source = _ffmpeg_source() if self.name == "ffmpeg" else _deno_source()
            archive = workdir / ("ffmpeg.zip" if self.name == "ffmpeg" else "deno.whl")
            last = [0.0]

            def progress(received: int, total: int) -> None:
                now = time.monotonic()
                if now - last[0] > 0.15 or received == total:
                    last[0] = now
                    self._emit("downloading", received=received, total=total or source["size"])

            netutil.download(source["url"], archive, sha256=source["sha256"], size=source["size"],
                             progress=progress, cancel=self.cancel)
            self._emit("installing")
            if self.name == "ffmpeg":
                target = rippr_ffmpeg_dir()
                target.mkdir(parents=True, exist_ok=True)
                _extract_members(archive, {"ffmpeg.exe": target / "ffmpeg.exe",
                                           "ffprobe.exe": target / "ffprobe.exe"})
            else:
                target = rippr_deno_path().parent
                target.mkdir(parents=True, exist_ok=True)
                _extract_members(archive, {"deno.exe": rippr_deno_path()})
            refresh()
            ok = ffmpeg()["available"] if self.name == "ffmpeg" else js_runtime()["available"]
            if not ok:
                raise RuntimeError("Installed, but it wouldn't start")
            self._emit("done", version=source.get("version"))
        except netutil.Cancelled:
            self._emit("canceled")
        except Exception as ex:  # report, never crash the app
            self._emit("failed", error=str(ex) or ex.__class__.__name__)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
