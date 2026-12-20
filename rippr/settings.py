"""Settings and download history, persisted as JSON.

The old build kept settings in the webview's localStorage, which pywebview wipes
on every launch (private mode is its default), so nothing survived a restart.
These stores write real files, atomically, and validate every value the UI
sends before it is kept.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from . import paths

VIDEO_FORMATS = ("mp4", "mkv", "webm")
AUDIO_FORMATS = ("mp3", "m4a", "opus", "flac", "wav")
QUALITIES = ("best", "4320", "2160", "1440", "1080", "720", "480", "360", "240", "144")
THEMES = ("system", "dark", "light")
COOKIE_BROWSERS = ("auto", "firefox", "chrome", "edge", "brave", "opera", "vivaldi", "chromium", "off")

HISTORY_LIMIT = 300


def default_settings() -> dict[str, Any]:
    return {
        "folder": str(paths.downloads_dir()),
        "recent_folders": [],
        "mode": "video",
        "quality": "best",
        "video_format": "mp4",
        "audio_format": "mp3",
        "subtitles": False,
        "subtitle_lang": "en",
        "theme": "system",
        "concurrency": 2,
        "filename_id": False,
        "audio_cover": True,
        "cookies_browser": "auto",
        "auto_start": False,
        "auto_update_engine": True,
        "last_engine_check": 0.0,
        "window": None,
    }


def _atomic_write(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _read_json(path: Path, fallback: Any) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return fallback
    except (OSError, ValueError):
        # A corrupt file should never stop the app from starting. Keep a copy
        # for debugging and start clean.
        try:
            os.replace(path, path.with_suffix(path.suffix + f".bad-{int(time.time())}"))
        except OSError:
            pass
        return fallback


def _valid_quality(value: Any) -> tuple[bool, Any]:
    """'best', or a quality tier in pixels, as '1080' in '1080p' (see formats.frame_side)."""
    value = str(value).strip().lower()
    if value == "best":
        return True, value
    if value.isdigit() and 100 <= int(value) <= 10000:
        return True, str(int(value))
    return False, None


def _clean_folder(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip().strip('"')
    if not value or len(value) > 1024 or "\x00" in value:
        return None
    return os.path.normpath(os.path.expandvars(os.path.expanduser(value)))


def _validate(key: str, value: Any) -> tuple[bool, Any]:
    """Return (ok, cleaned) for one settings key."""
    if key == "folder":
        cleaned = _clean_folder(value)
        return cleaned is not None, cleaned
    if key == "recent_folders":
        if not isinstance(value, list):
            return False, None
        out = []
        for item in value:
            c = _clean_folder(item)
            if c and c not in out:
                out.append(c)
        return True, out[:6]
    if key == "mode":
        return value in ("video", "audio"), value
    if key == "quality":
        return _valid_quality(value)
    if key == "video_format":
        return value in VIDEO_FORMATS, value
    if key == "audio_format":
        return value in AUDIO_FORMATS, value
    if key in ("subtitles", "filename_id", "audio_cover", "auto_start", "auto_update_engine"):
        return isinstance(value, bool), value
    if key == "subtitle_lang":
        ok = isinstance(value, str) and 1 <= len(value) <= 12 and all(
            c.isalnum() or c in "-_" for c in value)
        return ok, value.lower() if ok else None
    if key == "theme":
        return value in THEMES, value
    if key == "concurrency":
        try:
            n = int(value)
        except (TypeError, ValueError):
            return False, None
        return 1 <= n <= 4, n
    if key == "cookies_browser":
        return value in COOKIE_BROWSERS, value
    if key == "last_engine_check":
        return isinstance(value, (int, float)), float(value)
    if key == "window":
        if value is None:
            return True, None
        if not isinstance(value, dict):
            return False, None
        try:
            cleaned = {k: int(value[k]) for k in ("width", "height", "x", "y") if k in value}
        except (TypeError, ValueError):
            return False, None
        cleaned["maximized"] = bool(value.get("maximized", False))
        return True, cleaned
    return False, None


class Settings:
    def __init__(self, path: Path | None = None):
        self._path = path or paths.settings_file()
        self._lock = threading.RLock()
        self._data = default_settings()
        stored = _read_json(self._path, {})
        if isinstance(stored, dict):
            for key, value in stored.items():
                ok, cleaned = _validate(key, value)
                if ok:
                    self._data[key] = cleaned

    def get(self, key: str) -> Any:
        with self._lock:
            return self._data.get(key)

    def all(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        """Apply the valid keys of `patch`, save, and return the full settings."""
        if not isinstance(patch, dict):
            return self.all()
        with self._lock:
            changed = False
            for key, value in patch.items():
                ok, cleaned = _validate(key, value)
                if ok and self._data.get(key) != cleaned:
                    self._data[key] = cleaned
                    changed = True
            if "folder" in patch and self._data["folder"]:
                recents = [self._data["folder"]] + [
                    f for f in self._data["recent_folders"] if f != self._data["folder"]]
                self._data["recent_folders"] = recents[:6]
                changed = True
            if changed:
                self.save()
            return self.all()

    def save(self) -> None:
        with self._lock:
            try:
                _atomic_write(self._path, self._data)
            except OSError:
                pass


class History:
    """Finished and interrupted downloads, newest first, so the list survives a restart."""

    def __init__(self, path: Path | None = None):
        self._path = path or paths.history_file()
        self._lock = threading.RLock()
        stored = _read_json(self._path, [])
        self._items: list[dict[str, Any]] = [
            item for item in stored if isinstance(item, dict) and item.get("id")
        ] if isinstance(stored, list) else []

    def items(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(item) for item in self._items]

    def put(self, item: dict[str, Any]) -> None:
        with self._lock:
            self._items = [i for i in self._items if i.get("id") != item.get("id")]
            self._items.insert(0, item)
            del self._items[HISTORY_LIMIT:]
            self._save()

    def remove(self, ids: set[str]) -> None:
        with self._lock:
            before = len(self._items)
            self._items = [i for i in self._items if i.get("id") not in ids]
            if len(self._items) != before:
                self._save()

    def _save(self) -> None:
        try:
            _atomic_write(self._path, self._items)
        except OSError:
            pass
