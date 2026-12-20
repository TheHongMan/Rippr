"""Where Rippr keeps its files.

Everything the app writes lives under one folder, %LOCALAPPDATA%\\Rippr, so a
user can find (or delete) it in one place. Set RIPPR_DATA_DIR to point the app
somewhere else, which the tests and the self-test mode rely on.
"""

from __future__ import annotations

import ctypes
import os
import sys
import uuid
from pathlib import Path

from . import APP_NAME


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_root() -> Path:
    """Folder that holds bundled read-only resources (the ui/ folder)."""
    if is_frozen():
        return Path(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
    return Path(__file__).resolve().parent.parent


def ui_dir() -> Path:
    return bundle_root() / "rippr" / "ui"


def data_dir() -> Path:
    override = os.environ.get("RIPPR_DATA_DIR")
    if override:
        base = Path(override)
    else:
        local = os.environ.get("LOCALAPPDATA")
        base = Path(local) / APP_NAME if local else Path.home() / f".{APP_NAME.lower()}"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sub(name: str) -> Path:
    p = data_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def components_dir() -> Path:
    return _sub("components")


def engine_dir() -> Path:
    return _sub("engine")


def logs_dir() -> Path:
    return _sub("logs")


def webview_dir() -> Path:
    return _sub("webview")


def thumbs_dir() -> Path:
    return _sub("thumbs")


def cache_dir() -> Path:
    """yt-dlp's own cache (YouTube player code and the like)."""
    return _sub("cache")


def settings_file() -> Path:
    return data_dir() / "settings.json"


def history_file() -> Path:
    return data_dir() / "history.json"


# --- Known folders -----------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_string(cls, value: str) -> "_GUID":
        u = uuid.UUID(value)
        g = cls()
        g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
        rest = u.bytes[8:]
        for i in range(8):
            g.Data4[i] = rest[i]
        return g


_FOLDERID_DOWNLOADS = "{374DE290-123F-4565-9164-39C4925E467B}"


def downloads_dir() -> Path:
    """The user's real Downloads folder, even when it has been moved (D:\\Downloads,
    OneDrive and so on). Falls back to ~/Downloads."""
    if sys.platform == "win32":
        try:
            path_ptr = ctypes.c_wchar_p()
            guid = _GUID.from_string(_FOLDERID_DOWNLOADS)
            hr = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(guid), 0, None, ctypes.byref(path_ptr))
            if hr == 0 and path_ptr.value:
                result = Path(path_ptr.value)
                ctypes.windll.ole32.CoTaskMemFree(path_ptr)
                return result
        except Exception:
            pass
    return Path.home() / "Downloads"
