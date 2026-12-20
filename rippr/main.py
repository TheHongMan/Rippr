"""Start-up: logging, one window per user, the download engine, then the UI.

Command line (all optional, mostly for testing a built Rippr.exe):
  --after PID       wait for that process to exit first (used by Restart)
  --uitest FILE     open the window, let the page check itself, write FILE, exit
  --selftest DIR    no window: read and download a short public video into DIR,
                    write DIR/report.json, exit
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import logging.handlers
import os
import sys
import threading
import time
import traceback

from . import APP_NAME, __version__, paths

log = logging.getLogger("rippr")


def _setup_stdio() -> None:
    """A windowed exe has no console: sys.stdout/stderr are None, and anything
    that prints would crash. Send them to a log file instead."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        target = paths.logs_dir() / "output.log"
        if target.exists() and target.stat().st_size > 1_000_000:
            target.replace(target.with_suffix(".log.1"))
        stream = open(target, "a", encoding="utf-8", buffering=1, errors="replace")
    except OSError:
        stream = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def _setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    try:
        handler = logging.handlers.RotatingFileHandler(
            paths.logs_dir() / "rippr.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)
    except OSError:
        pass
    if not paths.is_frozen():
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
        root.addHandler(console)

    def excepthook(exc_type, exc, tb):
        log.critical("Unhandled error:\n%s", "".join(traceback.format_exception(exc_type, exc, tb)))

    def thread_hook(args):
        if args.exc_type is SystemExit:
            return
        log.error("Unhandled error in thread %s:\n%s", getattr(args.thread, "name", "?"),
                  "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))

    sys.excepthook = excepthook
    threading.excepthook = thread_hook


def _message(text: str, flags: int = 0x10) -> int:
    if sys.platform != "win32":
        print(text, file=sys.stderr)
        return 1
    return ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, flags | 0x40000)  # MB_TOPMOST


def _webview2_available() -> bool:
    try:
        from webview.platforms import winforms
        return bool(winforms.is_chromium)
    except Exception:
        log.exception("couldn't check for WebView2")
        return True  # let pywebview try and report


def _engine_selftest(outdir: str) -> int:
    from . import bootstrap, components
    from .engine import DownloadManager
    from .settings import History, Settings

    os.makedirs(outdir, exist_ok=True)
    report: dict = {"version": __version__, "engine": dict(bootstrap.STATE),
                    "components": components.status(), "steps": []}
    # Browser impersonation (curl_cffi) is what gets TikTok past its bot check.
    # A build that lost the libcurl-impersonate DLL still runs, so count targets.
    try:
        from yt_dlp import YoutubeDL
        with YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            report["impersonate_targets"] = len(ydl._get_available_impersonate_targets())
    except Exception as ex:
        report["impersonate_targets"] = f"error: {ex}"
    settings = Settings(path=paths.data_dir() / "selftest-settings.json")
    settings.update({"folder": os.path.join(outdir, "downloads")})
    manager = DownloadManager(settings, History(path=paths.data_dir() / "selftest-history.json"),
                              lambda kind, payload: None)
    url = os.environ.get("RIPPR_SELFTEST_URL", "https://www.youtube.com/watch?v=jNQXAC9IVRw")

    def wait(job_id: str, timeout: float = 240) -> dict:
        start = time.time()
        while time.time() - start < timeout:
            job = manager.get(job_id)
            if job and job.status in ("done", "failed", "canceled"):
                return job.public()
            time.sleep(0.2)
        return {"status": "timeout"}

    try:
        t0 = time.time()
        probe = manager.probe(url)
        report["steps"].append({"step": "probe", "seconds": round(time.time() - t0, 1),
                                "ok": probe.get("ok"), "title": probe.get("title"),
                                "qualities": [q["label"] for q in probe.get("qualities") or []],
                                "error": probe.get("error")})
        for spec in ({"mode": "video", "fmt": "mp4", "quality": "best"},
                     {"mode": "audio", "fmt": "mp3"}):
            t0 = time.time()
            job = manager.add({"url": url, **spec})
            result = wait(job["id"])
            report["steps"].append({"step": f"{spec['mode']}-{spec['fmt']}",
                                    "seconds": round(time.time() - t0, 1),
                                    "status": result.get("status"), "file": result.get("filename"),
                                    "size": result.get("filesize"), "note": result.get("note"),
                                    "error": result.get("error")})
    except Exception as ex:
        report["crash"] = "".join(traceback.format_exception(ex))
    finally:
        manager.shutdown(timeout=2)
    report["ok"] = (not report.get("crash") and all(
        s.get("ok", s.get("status") == "done") for s in report["steps"]))
    with open(os.path.join(outdir, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=1, default=str)
    return 0 if report["ok"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="Rippr", add_help=False)
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--uitest")
    parser.add_argument("--selftest")
    args, _unknown = parser.parse_known_args(argv)

    _setup_stdio()
    _setup_logging()
    log.info("Rippr %s starting (frozen=%s)", __version__, paths.is_frozen())

    from . import winutil

    if args.after:
        winutil.wait_for_process_exit(args.after)

    testing = bool(args.uitest or args.selftest)
    if not testing and not winutil.acquire_single_instance(str(paths.data_dir())):
        winutil.focus_existing_window(APP_NAME)
        return 0

    from . import bootstrap
    try:
        state = bootstrap.activate()
        log.info("download engine: %s", state)
    except Exception as ex:
        log.exception("download engine failed to load")
        _message(f"Rippr couldn't load its download engine.\n\n{ex}")
        return 1

    if args.selftest:
        return _engine_selftest(args.selftest)

    if not _webview2_available():
        choice = _message(
            "Rippr needs the Microsoft Edge WebView2 Runtime to show its window.\n\n"
            "Select OK to open Microsoft's download page. Install the runtime, then open Rippr again.",
            0x30 | 0x1)  # MB_ICONWARNING | MB_OKCANCEL
        if choice == 1:
            import webbrowser
            webbrowser.open("https://developer.microsoft.com/microsoft-edge/webview2/")
        return 1

    from . import app
    try:
        return app.run(selftest=args.uitest)
    except Exception as ex:
        log.exception("Rippr crashed")
        _message(f"Rippr hit an unexpected problem and has to close.\n\n{ex}\n\n"
                 f"Details are in {paths.logs_dir()}")
        return 1
