# -*- mode: python ; coding: utf-8 -*-
# Build:  pyinstaller Rippr.spec --noconfirm      ->  dist/Rippr.exe
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

ROOT = Path(SPECPATH)
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "rippr" / "__init__.py").read_text()).group(1)
NUMS = tuple(int(x) for x in (re.findall(r"\d+", VERSION) + ["0"] * 4)[:4])

# The page. ui/dev/ (the browser mock) stays out of the build.
datas = [(str(ROOT / "rippr" / "ui" / name), "rippr/ui") for name in ("index.html", "styles.css", "app.js")]
binaries = []
hiddenimports = ["webview.platforms.winforms", "webview.platforms.edgechromium", "clr"]

# pywebview's own hook brings webview/lib (the WebView2 DLLs); its bridge scripts
# live in webview/js and are read from disk at runtime.
datas += collect_data_files("webview", subdir="js")

# The engine version check and the updater read package metadata.
datas += copy_metadata("yt-dlp") + copy_metadata("yt-dlp-ejs")

# curl_cffi ships the libcurl-impersonate build that lets yt-dlp present a real
# browser's TLS fingerprint. TikTok serves a bot-check page without it.
d, b, h = collect_all("curl_cffi")
datas += d
binaries += b
hiddenimports += h

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Other pywebview back ends and what they would drag in.
        "webview.platforms.gtk", "webview.platforms.qt", "webview.platforms.cocoa",
        "webview.platforms.cef", "webview.platforms.android", "webview.platforms.mshtml",
        "gi", "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy", "cefpython3",
        # Dev and build tools that happen to sit in the same environment.
        "tkinter", "PIL", "numpy", "pytest", "_pytest", "playwright", "pyflakes", "IPython",
        # Rippr installs Deno itself when a user asks for it.
        "deno",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMS, prodvers=NUMS, mask=0x3F, flags=0x0, OS=0x40004,
                      fileType=0x1, subtype=0x0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "Rippr"),
            StringStruct("FileDescription", "Rippr"),
            StringStruct("FileVersion", VERSION),
            StringStruct("InternalName", "Rippr"),
            StringStruct("LegalCopyright", "Copyright (c) 2026 TheHongMan. MIT License."),
            StringStruct("OriginalFilename", "Rippr.exe"),
            StringStruct("ProductName", "Rippr"),
            StringStruct("ProductVersion", VERSION),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Rippr",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX-packed executables trip antivirus heuristics
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(ROOT / "rippr.ico")],
    version=version_info,
)
