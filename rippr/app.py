"""The Rippr window: a pywebview (Edge WebView2) window running the UI in
rippr/ui, and the bridge between that page and the download engine.

There is no local web server. The page calls Python through pywebview's
js_api bridge (the `Api` class below) and Python pushes updates to the page
with `run_js`, batched a few times a second by `Emitter`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser

import webview

from . import APP_NAME, REPO_URL, __version__, bootstrap, components, cookies, netutil, paths, updater, winutil
from .engine import DownloadManager, data_uri, fetch_image
from .links import extract_url
from .settings import History, Settings

log = logging.getLogger("rippr.app")

MIN_SIZE = (600, 560)
DEFAULT_SIZE = (980, 720)
# Match --bg in ui/styles.css so the window never flashes another colour.
DARK_BG = "#110d0d"
LIGHT_BG = "#fbf8f8"
CHECK_EVERY = 20 * 3600

# Settings keys the page may change directly. The save folder only changes
# through the folder picker or the recent-folders list (both checked here).
_PAGE_SETTINGS = {"mode", "quality", "video_format", "audio_format", "subtitles", "subtitle_lang",
                  "theme", "concurrency", "filename_id", "audio_cover", "cookies_browser",
                  "auto_start", "auto_update_engine"}

_LINKS = {
    "repo": REPO_URL,
    "releases": REPO_URL + "/releases/latest",
    "issues": REPO_URL + "/issues",
    "ffmpeg": "https://www.gyan.dev/ffmpeg/builds/",
    "deno": "https://deno.com/",
    "ytdlp": "https://github.com/yt-dlp/yt-dlp",
}


class _State:
    """Module-level state. Deliberately not reachable from the page: pywebview
    resolves page calls by attribute path on the Api object, so the Api object
    holds no references to anything."""

    window = None
    hwnd = 0
    manager: DownloadManager | None = None
    settings: Settings | None = None
    emitter: "Emitter | None" = None
    taskbar: winutil.Taskbar | None = None
    installers: dict = {}
    ui_ready = False
    force_quit = False
    restart = False
    engine_check: dict | None = None
    engine_busy = False
    app_update: dict | None = None
    selftest: str | None = None
    failed_unseen = False
    page_loaded = False
    core_ready = False


S = _State()


# --- Push channel ----------------------------------------------------------------------------

class Emitter:
    """Collects events from any thread and delivers them to the page in
    batches. Job updates are coalesced per job, so a fast download costs a
    handful of page updates a second, not hundreds."""

    def __init__(self):
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._events: list[tuple[str, object]] = []
        self._active: dict[str, float | None] = {}
        self._wake = threading.Event()
        threading.Thread(target=self._loop, name="emitter", daemon=True).start()

    def emit(self, kind: str, payload) -> None:
        with self._lock:
            if kind == "job":
                self._jobs[payload["id"]] = payload
                if payload["status"] in ("queued", "running", "processing"):
                    self._active[payload["id"]] = payload.get("progress") if payload["status"] != "queued" else 0.0
                else:
                    self._active.pop(payload["id"], None)
            elif kind == "removed":
                for job_id in payload.get("ids", []):
                    self._active.pop(job_id, None)
                self._events.append((kind, payload))
            else:
                self._events.append((kind, payload))
        if kind == "finished":
            self._on_finished(payload)
        self._wake.set()

    def _on_finished(self, payload: dict) -> None:
        if payload.get("status") == "failed" and not winutil.is_foreground(S.hwnd):
            S.failed_unseen = True
        winutil.flash(S.hwnd)

    def _taskbar(self, active: dict) -> None:
        if S.taskbar is None:
            return
        if not active:
            if S.failed_unseen:
                S.taskbar.set(winutil.Taskbar.ERROR, 1.0)
            else:
                S.taskbar.set(winutil.Taskbar.NOPROGRESS)
            return
        known = [p for p in active.values() if p is not None]
        if not known:
            S.taskbar.set(winutil.Taskbar.INDETERMINATE)
        else:
            value = sum(p for p in active.values() if p is not None) / len(active)
            S.taskbar.set(winutil.Taskbar.ERROR if S.failed_unseen else winutil.Taskbar.NORMAL, value)

    def _loop(self) -> None:
        while True:
            self._wake.wait()
            time.sleep(0.1)
            if not S.ui_ready:
                time.sleep(0.25)
                continue
            self._wake.clear()
            with self._lock:
                jobs = list(self._jobs.values())
                events = self._events
                active = dict(self._active)
                self._jobs = {}
                self._events = []
            self._taskbar(active)
            batch = [{"kind": "job", "data": j} for j in jobs] + [{"kind": k, "data": d} for k, d in events]
            if not batch or S.window is None:
                continue
            try:
                S.window.run_js(f"window.rippr && window.rippr.receive({json.dumps(batch)})")
            except Exception:
                log.debug("push failed", exc_info=True)

    def refresh_taskbar(self) -> None:
        with self._lock:
            active = dict(self._active)
        self._taskbar(active)


def emit(kind: str, payload) -> None:
    if S.emitter is not None:
        S.emitter.emit(kind, payload)


# --- Engine (yt-dlp) and app updates ----------------------------------------------------------------

def engine_info() -> dict:
    st = bootstrap.STATE
    check = S.engine_check or {}
    return {
        "active": st.get("active"),
        "bundled": st.get("bundled"),
        "source": st.get("source"),
        "error": st.get("error"),
        "pending": updater.pending_version(),
        "latest": check.get("latest"),
        "available": bool(check.get("available")),
        "compatible": check.get("compatible", True),
        "reason": check.get("reason", ""),
        "check_error": check.get("error"),
        "checked": check.get("checked") or S.settings.get("last_engine_check"),
        "busy": S.engine_busy,
        "auto": S.settings.get("auto_update_engine"),
    }


def _version_key(v: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-]", v.lstrip("vV")))


def check_app_update() -> dict | None:
    try:
        rel = netutil.get_json(f"https://api.github.com/repos/{REPO_URL.split('github.com/')[1]}/releases/latest")
    except Exception:
        return None
    tag = str(rel.get("tag_name") or "")
    if tag and _version_key(tag) > _version_key(__version__):
        return {"version": tag.lstrip("vV"), "url": rel.get("html_url") or _LINKS["releases"]}
    return None


def install_engine_update(found: dict) -> dict:
    S.engine_busy = True
    emit("engine", engine_info())
    try:
        def progress(p):
            emit("engine_progress", p)
        updater.install(found, progress=progress)
        return {"ok": True}
    except Exception as ex:
        log.warning("engine update failed: %s", ex)
        return {"ok": False, "error": str(ex) or ex.__class__.__name__}
    finally:
        S.engine_busy = False
        emit("engine", engine_info())


def background_checks(force: bool = False) -> None:
    s = S.settings
    now = time.time()
    if not force and now - float(s.get("last_engine_check") or 0) < CHECK_EVERY:
        return
    found = updater.check()
    s.update({"last_engine_check": now})
    S.engine_check = found
    emit("engine", engine_info())
    if found.get("available") and found.get("compatible") and s.get("auto_update_engine"):
        install_engine_update(found)
    S.app_update = check_app_update()
    if S.app_update:
        emit("app_update", S.app_update)


def relaunch() -> None:
    args = [sys.executable] if paths.is_frozen() else [sys.executable, "-m", "rippr"]
    args += ["--after", str(os.getpid())]
    flags = 0x00000008 | 0x00000200 if sys.platform == "win32" else 0  # DETACHED_PROCESS | NEW_GROUP
    subprocess.Popen(args, close_fds=True, creationflags=flags, cwd=str(paths.bundle_root()))


# --- The page's API ------------------------------------------------------------------------------

def _job_path(job_id) -> str | None:
    job = S.manager.get(str(job_id)) if S.manager else None
    if job is None or not job.filepath or not os.path.exists(job.filepath):
        return None
    return job.filepath


class Api:
    """Every public method here can be called from the page as
    `pywebview.api.<name>(...)`. Arguments come from the page: validate them.
    No attributes, ever (see _State)."""

    # -- startup
    def init(self):
        return {
            "version": __version__,
            "settings": S.settings.all(),
            "jobs": S.manager.list(),
            "components": components.status(),
            "engine": engine_info(),
            "app_update": S.app_update,
            "interrupted": len(S.manager.interrupted_ids()),
            "folder_ok": os.path.isdir(S.settings.get("folder") or ""),
        }

    def ui_ready(self):
        S.ui_ready = True
        S.emitter.refresh_taskbar()
        threading.Thread(target=self._startup_checks, daemon=True).start()
        return True

    @staticmethod
    def _startup_checks():
        time.sleep(3)
        try:
            background_checks()
        except Exception:
            log.exception("background checks failed")

    def log_js_error(self, message):
        log.warning("page error: %s", str(message)[:2000])
        return True

    # -- links and jobs
    def probe(self, url, playlist=False):
        return S.manager.probe(str(url or ""), bool(playlist))

    def add(self, spec):
        try:
            return {"ok": True, "job": S.manager.add(spec if isinstance(spec, dict) else {})}
        except ValueError as ex:
            return {"ok": False, "error": str(ex)}

    def cancel(self, job_id):
        return S.manager.cancel(str(job_id))

    def retry(self, job_id):
        return S.manager.retry(str(job_id))

    def remove(self, ids):
        return S.manager.remove([str(i) for i in ids] if isinstance(ids, list) else [str(ids)])

    def restore(self, ids):
        return S.manager.restore([str(i) for i in ids] if isinstance(ids, list) else [])

    def clear_finished(self):
        return S.manager.clear_finished()

    def resume_interrupted(self):
        return S.manager.resume_interrupted()

    def job_log(self, job_id):
        return S.manager.job_log(str(job_id))

    def job_thumbnail(self, job_id):
        return S.manager.job_thumbnail(str(job_id))

    def fetch_thumbnail(self, url, referer=""):
        data = fetch_image(str(url or ""), str(referer or ""))
        return data_uri(data) if data else None

    # -- files and folders
    def open_file(self, job_id):
        path = _job_path(job_id)
        if not path:
            return False
        try:
            os.startfile(path)
            return True
        except OSError:
            return False

    def show_file(self, job_id):
        path = _job_path(job_id)
        if not path:
            return False
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            return True
        except OSError:
            return False

    def open_folder(self):
        folder = S.settings.get("folder")
        try:
            os.makedirs(folder, exist_ok=True)
            os.startfile(folder)
            return True
        except OSError:
            return False

    def choose_folder(self):
        current = S.settings.get("folder")
        try:
            result = S.window.create_file_dialog(webview.FileDialog.FOLDER,
                                                 directory=current if os.path.isdir(current) else "")
        except Exception:
            log.exception("folder dialog failed")
            return None
        if not result:
            return None
        folder = result[0] if isinstance(result, (list, tuple)) else result
        if not folder or not os.path.isdir(folder):
            return None
        return S.settings.update({"folder": folder})

    def set_folder(self, path):
        path = str(path or "")
        recents = S.settings.get("recent_folders") or []
        if path not in recents or not os.path.isdir(path):
            return None
        return S.settings.update({"folder": path})

    def open_logs(self):
        try:
            os.startfile(paths.logs_dir())
            return True
        except OSError:
            return False

    def open_link(self, which):
        url = _LINKS.get(str(which))
        if url is None and S.app_update and which == "update":
            url = S.app_update.get("url")
        if not url:
            return False
        webbrowser.open(url)
        return True

    # -- settings
    def update_settings(self, patch):
        if not isinstance(patch, dict):
            return S.settings.all()
        clean = {k: v for k, v in patch.items() if k in _PAGE_SETTINGS}
        before = S.settings.all()
        after = S.settings.update(clean)
        if after["concurrency"] != before["concurrency"]:
            S.manager._pump()
        if after["cookies_browser"] != before["cookies_browser"]:
            cookies.forget()
        return after

    def clipboard(self):
        text = winutil.clipboard_text()
        return {"url": extract_url(text) or "", "seq": winutil.clipboard_sequence()}

    def set_chrome(self, dark, caption=None, text=None):
        winutil.set_title_bar(S.hwnd, bool(dark), caption if isinstance(caption, str) else None,
                              text if isinstance(text, str) else None)
        return True

    def focused(self):
        if S.failed_unseen:
            S.failed_unseen = False
            S.emitter.refresh_taskbar()
        return True

    # -- helpers (FFmpeg, Deno)
    def components(self, refresh=False):
        if refresh:
            components.refresh()
        return components.status()

    def install_component(self, name):
        name = str(name)
        if name not in ("ffmpeg", "deno"):
            return False
        current = S.installers.get(name)
        if current is not None and current.thread.is_alive():
            return True

        def on_progress(p):
            emit("component", p)
            if p.get("state") in ("done", "failed", "canceled"):
                emit("components", components.status())

        inst = components.Installer(name, on_progress)
        S.installers[name] = inst
        inst.start()
        return True

    def cancel_install(self, name):
        inst = S.installers.get(str(name))
        if inst is not None:
            inst.cancel.set()
        return True

    # -- download engine
    def engine(self):
        return engine_info()

    def check_engine(self):
        background_checks(force=True)
        return engine_info()

    def update_engine(self):
        found = S.engine_check
        if not found or not found.get("available"):
            found = updater.check()
            S.engine_check = found
        if not (found.get("available") and found.get("compatible")):
            return {"ok": False, "error": found.get("reason") or found.get("error") or "No update available"}
        return install_engine_update(found)

    def revert_engine(self):
        updater.revert()
        return engine_info()

    # -- app
    def restart(self):
        S.restart = True
        S.force_quit = True
        S.window.destroy()
        return True

    def quit(self, force=False):
        S.force_quit = bool(force) or S.force_quit
        S.window.destroy()
        return True

    def selftest_report(self, report):
        if S.selftest:
            S.force_quit = True
            try:
                with open(S.selftest, "w", encoding="utf-8") as fh:
                    json.dump(report, fh, indent=1)
            finally:
                threading.Timer(0.5, lambda: S.window.destroy()).start()
        return True


# --- Window plumbing ----------------------------------------------------------------------------------

def build_html(boot: dict, dark: bool) -> str:
    ui = paths.ui_dir()
    html = (ui / "index.html").read_text(encoding="utf-8")
    css = (ui / "styles.css").read_text(encoding="utf-8")
    js = (ui / "app.js").read_text(encoding="utf-8")
    html = re.sub(r"\s*<script[^>]*\bdata-dev\b[^>]*>\s*</script>", "", html)
    boot_js = "window.__RIPPR_BOOT__ = " + json.dumps(boot).replace("</", "<\\/") + ";"
    html = html.replace('<link rel="stylesheet" href="styles.css">', "<style>\n" + css + "\n</style>")
    html = html.replace('<script src="app.js"></script>',
                        "<script>\n" + boot_js + "\n</script>\n<script>\n" + js + "\n</script>")
    html = html.replace('<html lang="en" data-theme="dark">',
                        f'<html lang="en" data-theme="{"dark" if dark else "light"}">')
    if 'src="app.js"' in html or 'href="styles.css"' in html or "dev/mock.js" in html:
        raise RuntimeError("UI files could not be inlined")
    return html


def _allowed_navigation(uri: str) -> bool:
    # The page itself arrives as one data: navigation (NavigateToString). After
    # it has loaded, nothing may replace it: pywebview injects the bridge to
    # Python into whatever page the window shows.
    return not S.page_loaded and uri.startswith(("about:blank", "data:text/html"))


def _on_navigation_done(sender, args):
    try:
        if args.IsSuccess:
            S.page_loaded = True
    except Exception:
        S.page_loaded = True
    # Fallback in case WebView2 finished starting before before_show attached
    # _on_core_ready: by the first page load its core certainly exists.
    _setup_core(sender)


def _on_navigation(sender, args):
    uri = str(args.Uri or "")
    if _allowed_navigation(uri):
        return
    args.Cancel = True
    log.info("blocked navigation to %s", uri[:200])
    if uri.startswith(("http://", "https://")):
        # A link dropped somewhere the page didn't catch: treat it as a paste.
        emit("link", {"url": uri})


_MENU_KEEP = {"cut", "copy", "paste", "pasteAndMatchStyle", "selectAll", "undo", "redo"}


def _on_context_menu(sender, args):
    try:
        target = args.ContextMenuTarget
        if not (target.IsEditable or target.HasSelection):
            args.Handled = True
            return
        items = args.MenuItems
        for i in range(items.Count - 1, -1, -1):
            if items[i].Name not in _MENU_KEEP:
                items.RemoveAt(i)
        if items.Count == 0:
            args.Handled = True
    except Exception:
        args.Handled = True


def _setup_core(web) -> None:
    """Right-click menus: back on (pywebview turns them off outside debug
    mode), filtered to editing items by _on_context_menu. Runs once."""
    if S.core_ready:
        return
    try:
        core = web.CoreWebView2
        if core is None:
            return
        core.Settings.AreDefaultContextMenusEnabled = True
        core.ContextMenuRequested += _on_context_menu
        S.core_ready = True
        log.info("webview ready (%s)", core.Environment.BrowserVersionString)
    except Exception:
        log.exception("webview setup failed")


def _on_core_ready(sender, args):
    try:
        if args.IsSuccess:
            _setup_core(sender)
    except Exception:
        log.exception("webview setup failed")


def _on_before_show(window):
    try:
        form = window.native
        S.hwnd = int(form.Handle.ToInt64())
        web = form.webview
        web.NavigationStarting += _on_navigation
        web.NavigationCompleted += _on_navigation_done
        web.CoreWebView2InitializationCompleted += _on_core_ready
        dark = _resolved_dark(S.settings.get("theme"))
        winutil.set_title_bar(S.hwnd, dark, DARK_BG if dark else LIGHT_BG, "#f3eded" if dark else "#1d1718")
        S.taskbar = winutil.Taskbar(S.hwnd)
    except Exception:
        log.exception("window setup failed")


def _save_bounds(window) -> None:
    try:
        form = window.native
        state = str(form.WindowState)
        bounds = form.Bounds if state == "Normal" else form.RestoreBounds
        scale = (winutil.user32.GetDpiForWindow(S.hwnd) / 96) if S.hwnd else 1.0
        scale = scale or 1.0
        S.settings.update({"window": {
            "x": int(bounds.X / scale), "y": int(bounds.Y / scale),
            "width": int(bounds.Width / scale), "height": int(bounds.Height / scale),
            "maximized": state == "Maximized",
        }})
    except Exception:
        log.debug("couldn't save window bounds", exc_info=True)


def _on_closing(window):
    if not S.force_quit and S.ui_ready and S.manager.pending_count() > 0:
        emit("confirm_quit", {"count": S.manager.pending_count()})
        return False
    _save_bounds(window)
    return True


def _resolved_dark(theme: str) -> bool:
    if theme == "dark":
        return True
    if theme == "light":
        return False
    return winutil.system_dark_mode()


def _window_geometry() -> dict:
    saved = S.settings.get("window") or {}
    width = max(MIN_SIZE[0], int(saved.get("width") or DEFAULT_SIZE[0]))
    height = max(MIN_SIZE[1], int(saved.get("height") or DEFAULT_SIZE[1]))
    geo = {"width": width, "height": height, "maximized": bool(saved.get("maximized"))}
    if "x" in saved and "y" in saved:
        try:
            scale = winutil.user32.GetDpiForSystem() / 96 if winutil.IS_WINDOWS else 1.0
        except Exception:
            scale = 1.0
        if winutil.rect_visible(int(saved["x"] * scale), int(saved["y"] * scale),
                                int(width * scale), int(height * scale)):
            geo["x"], geo["y"] = int(saved["x"]), int(saved["y"])
    return geo


def run(selftest: str | None = None) -> int:
    S.selftest = selftest
    S.settings = Settings()
    history = History()
    S.emitter = Emitter()
    S.manager = DownloadManager(S.settings, history, emit)

    settings_now = S.settings.all()
    boot = {
        "version": __version__,
        "settings": settings_now,
        "jobs": S.manager.list(),
        "selftest": bool(selftest),
    }
    dark = _resolved_dark(settings_now["theme"])
    html = build_html(boot, dark)
    geo = _window_geometry()
    window = webview.create_window(
        APP_NAME, html=html, js_api=Api(),
        width=geo["width"], height=geo["height"], x=geo.get("x"), y=geo.get("y"),
        maximized=geo["maximized"], min_size=MIN_SIZE,
        background_color=DARK_BG if dark else LIGHT_BG, text_select=True,
    )
    S.window = window
    window.events.before_show += _on_before_show
    window.events.closing += _on_closing

    icon = None
    if not paths.is_frozen():
        candidate = paths.bundle_root() / "rippr.ico"
        icon = str(candidate) if candidate.is_file() else None
    debug = os.environ.get("RIPPR_DEBUG") == "1"
    webview.start(private_mode=True, debug=debug, icon=icon)

    # The window is gone; stop downloads (they resume next time) and leave.
    try:
        S.manager.shutdown()
    except Exception:
        log.exception("shutdown failed")
    if S.restart:
        try:
            relaunch()
        except Exception:
            log.exception("restart failed")
    return 0
