"""Small Win32 helpers, via ctypes, so the app behaves like a native Windows app.

Everything here fails soft: if a call isn't available (older Windows, a
missing API), the app carries on without that nicety.
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import queue
import sys
import threading
from ctypes import wintypes

log = logging.getLogger("rippr.win")

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    dwmapi = ctypes.WinDLL("dwmapi")
    ole32 = ctypes.WinDLL("ole32")

    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    user32.MonitorFromRect.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPCVOID, wintypes.DWORD]
    try:
        user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        user32.GetDpiForWindow.restype = wintypes.UINT
        user32.GetDpiForSystem.restype = wintypes.UINT
    except AttributeError:  # before Windows 10 1607
        pass


# --- Single instance ------------------------------------------------------------------------

_mutex = None


def acquire_single_instance(key: str) -> bool:
    """True if this is the only Rippr using this data folder."""
    global _mutex
    if not IS_WINDOWS:
        return True
    digest = hashlib.sha1(key.lower().encode("utf-8")).hexdigest()[:16]
    handle = kernel32.CreateMutexW(None, False, f"Local\\Rippr.{digest}")
    if not handle:
        return True
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return False
    _mutex = handle
    return True


def wait_for_process_exit(pid: int, timeout_ms: int = 15000) -> None:
    if not IS_WINDOWS or pid <= 0:
        return
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        kernel32.WaitForSingleObject(handle, timeout_ms)
        kernel32.CloseHandle(handle)


def _process_image(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(handle)


def focus_existing_window(title: str) -> bool:
    """Bring the other Rippr window to the front. Matches the window title,
    a WinForms window class and our own executable, so an Explorer window
    showing a folder called "Rippr" is never picked."""
    if not IS_WINDOWS:
        return False
    # A venv's python.exe starts the base interpreter, so accept either image.
    mine = {os.path.normcase(os.path.abspath(p)) for p in
            (sys.executable, getattr(sys, "_base_executable", "") or sys.executable)}
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        text = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, text, 256)
        if text.value != title:
            return True
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        if not cls.value.startswith("WindowsForms"):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        image = _process_image(pid.value)
        if image and os.path.normcase(os.path.abspath(image)) in mine:
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(callback, 0)
    if not found:
        return False
    hwnd = found[0]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


# --- Window chrome --------------------------------------------------------------------------

def _colorref(hex_color: str) -> int | None:
    value = (hex_color or "").lstrip("#")
    if len(value) != 6:
        return None
    try:
        r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    except ValueError:
        return None
    return r | (g << 8) | (b << 16)


def set_title_bar(hwnd: int, dark: bool, caption: str | None = None, text: str | None = None) -> None:
    """Match the native title bar to the app's theme (dark mode on Windows 10+,
    caption and text colours on Windows 11)."""
    if not IS_WINDOWS or not hwnd:
        return
    try:
        flag = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (and its pre-20H1 id)
            if dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(flag), ctypes.sizeof(flag)) == 0:
                break
        for attr, value in ((35, caption), (36, text)):  # DWMWA_CAPTION_COLOR, DWMWA_TEXT_COLOR
            ref = _colorref(value) if value else None
            if ref is not None:
                c = wintypes.DWORD(ref)
                dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(c), ctypes.sizeof(c))
    except Exception:
        log.debug("title bar colours unavailable", exc_info=True)


class _FLASHWINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]


def is_foreground(hwnd: int) -> bool:
    if not IS_WINDOWS or not hwnd:
        return True
    return user32.GetForegroundWindow() == hwnd


def flash(hwnd: int) -> None:
    """Flash the taskbar button until the user comes back to the window."""
    if not IS_WINDOWS or not hwnd or is_foreground(hwnd):
        return
    try:
        info = _FLASHWINFO(ctypes.sizeof(_FLASHWINFO), hwnd, 0x2 | 0xC, 0, 0)  # TRAY | TIMERNOFG
        user32.FlashWindowEx(ctypes.byref(info))
    except Exception:
        pass


def rect_visible(x: int, y: int, w: int, h: int) -> bool:
    """Whether a window at these physical coordinates would be on a monitor."""
    if not IS_WINDOWS:
        return True
    rect = wintypes.RECT(x + 40, y + 10, x + max(w, 120) - 40, y + 60)
    return bool(user32.MonitorFromRect(ctypes.byref(rect), 0))  # MONITOR_DEFAULTTONULL


def system_dark_mode() -> bool:
    if not IS_WINDOWS:
        return True
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


# --- Clipboard ------------------------------------------------------------------------------

def clipboard_sequence() -> int:
    if not IS_WINDOWS:
        return 0
    return int(user32.GetClipboardSequenceNumber())


def clipboard_text(limit: int = 8192) -> str:
    """Plain text on the clipboard, or '' (never raises)."""
    if not IS_WINDOWS:
        return ""
    CF_UNICODETEXT = 13
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return ""
    for _ in range(5):
        if user32.OpenClipboard(None):
            break
        threading.Event().wait(0.02)
    else:
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)[:limit]
        finally:
            kernel32.GlobalUnlock(handle)
    except Exception:
        return ""
    finally:
        user32.CloseClipboard()


# --- Taskbar progress -----------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]

    def __init__(self, text: str):
        import uuid
        u = uuid.UUID(text)
        super().__init__(u.fields[0], u.fields[1], u.fields[2],
                         (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))


class Taskbar:
    """The progress bar on Rippr's taskbar button (ITaskbarList3), driven from a
    thread of its own that owns the COM object."""

    NOPROGRESS, INDETERMINATE, NORMAL, ERROR, PAUSED = 0, 1, 2, 4, 8

    def __init__(self, hwnd: int):
        self._hwnd = hwnd
        self._queue: queue.Queue = queue.Queue()
        self._last: tuple | None = None
        if IS_WINDOWS and hwnd:
            threading.Thread(target=self._loop, name="taskbar", daemon=True).start()

    def set(self, state: int, value: float = 0.0) -> None:
        key = (state, round(value, 3))
        if key == self._last:
            return
        self._last = key
        self._queue.put(key)

    def _loop(self) -> None:
        try:
            ole32.CoInitialize(None)
            clsid = _GUID("{56FDF344-FD6D-11d0-958A-006097C9A090}")
            iid = _GUID("{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}")
            ptr = ctypes.c_void_p()
            hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(ptr))
            if hr != 0 or not ptr.value:
                return
            vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
            hr_init = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p)(vtbl[3])
            set_value = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND,
                                           ctypes.c_ulonglong, ctypes.c_ulonglong)(vtbl[9])
            set_state = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wintypes.HWND, ctypes.c_int)(vtbl[10])
            hr_init(ptr)
        except Exception:
            log.debug("taskbar progress unavailable", exc_info=True)
            return
        while True:
            state, value = self._queue.get()
            try:
                set_state(ptr, self._hwnd, state)
                if state in (self.NORMAL, self.ERROR, self.PAUSED):
                    set_value(ptr, self._hwnd, int(max(0.0, min(1.0, value)) * 1000), 1000)
            except Exception:
                log.debug("taskbar update failed", exc_info=True)
