"""The download engine: a queue of jobs that yt-dlp runs on worker threads.

Each job gets its own YoutubeDL instance and thread. Progress, post-processing
stages and finished files come back through yt-dlp's hooks and are pushed to
the UI through the `emit` callback. Cancelling raises DownloadCancelled from
the next hook and kills any FFmpeg (or JS runtime) process the job started,
then removes the partial files that job created, and nothing else.
"""

from __future__ import annotations

import base64
import glob
import logging
import json
import os
import subprocess
import threading
import time
import urllib.request
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Callable

from yt_dlp import YoutubeDL
from yt_dlp.postprocessor.common import PostProcessor
from yt_dlp.postprocessor.embedthumbnail import EmbedThumbnailPP
from yt_dlp.postprocessor.ffmpeg import (
    FFmpegExtractAudioPP,
    FFmpegMetadataPP,
    FFmpegSubtitlesConvertorPP,
    FFmpegThumbnailsConvertorPP,
    FFmpegVideoRemuxerPP,
)
from yt_dlp.utils import DownloadCancelled, DownloadError, ReExtractInfo

from . import __version__, components, cookies, errors, formats, paths
from .links import clean_url

try:
    from yt_dlp.cookies import CookieLoadError
except ImportError:  # older yt-dlp
    class CookieLoadError(Exception):  # type: ignore[no-redef]
        pass

log = logging.getLogger("rippr.engine")

ACTIVE = ("running", "processing")
FINISHED = ("done", "failed", "canceled", "interrupted")
SIGN_IN_CODES = ("login", "bot", "age", "private")
PROBE_TTL = 600
TRASH_TTL = 12

LANG_NAMES = {
    "en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
    "pt": "Portuguese", "nl": "Dutch", "sv": "Swedish", "no": "Norwegian", "da": "Danish",
    "fi": "Finnish", "pl": "Polish", "cs": "Czech", "tr": "Turkish", "ru": "Russian",
    "uk": "Ukrainian", "ar": "Arabic", "he": "Hebrew", "hi": "Hindi", "id": "Indonesian",
    "ms": "Malay", "th": "Thai", "vi": "Vietnamese", "zh": "Chinese", "zh-hans": "Chinese",
    "zh-hant": "Chinese", "ja": "Japanese", "ko": "Korean", "el": "Greek", "hu": "Hungarian",
    "ro": "Romanian", "tl": "Filipino", "fa": "Persian", "bn": "Bengali", "ta": "Tamil",
}

_tls = threading.local()


# --- Process tracking ----------------------------------------------------------------

def _install_process_tracking() -> None:
    """yt-dlp starts FFmpeg (and Deno for YouTube) through its own Popen
    subclass. Remember which job started each process so Cancel can stop it."""
    from yt_dlp.utils import _utils

    cls = _utils.Popen
    if getattr(cls, "_rippr_tracked", False):
        return
    original = cls.__init__

    def __init__(self, *args, **kwargs):
        original(self, *args, **kwargs)
        rt = getattr(_tls, "rt", None)
        if rt is not None:
            rt.procs.append(self)

    cls.__init__ = __init__
    cls._rippr_tracked = True


# --- Small helpers -----------------------------------------------------------------------

def _now() -> float:
    return time.time()


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _clip(value: Any, limit: int) -> str:
    return str(value or "")[:limit]


def _size_of(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def pick_subtitle(lang: str, normal: dict, auto: dict) -> tuple[str | None, str | None]:
    """One subtitle track for `lang`: the uploader's own first (exact, then a
    regional variant like en-GB), then the site's automatic captions."""
    lang = (lang or "en").lower()
    for k in normal:
        if k.lower() == lang:
            return k, "normal"
    for k in normal:
        if k.lower().startswith(lang + "-"):
            return k, "normal"
    for k in auto:
        if k.lower() == lang:
            return k, "auto"
    for k in auto:
        if k.lower() == lang + "-orig":
            return k, "auto"
    for k in auto:
        if k.lower().startswith(lang + "-"):
            return k, "auto"
    return None, None


def lang_name(code: str) -> str:
    code = (code or "").lower()
    return LANG_NAMES.get(code) or LANG_NAMES.get(code.split("-")[0]) or code.upper()


def _est_size(f: dict, duration: float | None) -> int:
    size = f.get("filesize") or f.get("filesize_approx")
    if size:
        return int(size)
    tbr = f.get("tbr")
    if tbr and duration:
        return int(tbr * 125 * duration)
    return 0


_IMG_MAGIC = (
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"\x89PNG", "image/png"),
    (b"GIF8", "image/gif"),
)


def _mime(data: bytes) -> str | None:
    for magic, mime in _IMG_MAGIC:
        if data.startswith(magic):
            return mime
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    return None


def fetch_image(url: str, referer: str = "", limit: int = 2_000_000) -> bytes | None:
    """Download a thumbnail the webview couldn't load itself (hotlink checks)."""
    if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):
        return None
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
        "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    try:
        from .netutil import _context
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15, context=_context()) as resp:
            data = resp.read(limit + 1)
    except Exception:
        return None
    if len(data) > limit or not _mime(data):
        return None
    return data


def data_uri(data: bytes) -> str:
    return f"data:{_mime(data) or 'image/jpeg'};base64,{base64.b64encode(data).decode('ascii')}"


# --- Job state ----------------------------------------------------------------------------

@dataclass
class Job:
    id: str
    url: str
    mode: str = "video"
    quality: str = "best"
    fmt: str = "mp4"
    subtitles: bool = False
    subtitle_lang: str = "en"
    folder: str = ""
    playlist: bool = False
    filename_id: bool = False
    audio_cover: bool = True
    # What it is
    title: str = ""
    thumbnail: str = ""
    site: str = ""
    uploader: str = ""
    duration: float | None = None
    video_id: str = ""
    ie: str = ""
    # Where it's at
    status: str = "queued"
    stage: str = ""
    progress: float | None = None
    downloaded: int = 0
    total: int = 0
    speed: float | None = None
    eta: float | None = None
    item_index: int = 0
    item_count: int = 0
    item_title: str = ""
    items_failed: int = 0
    # What came out
    filepath: str = ""
    filesize: int = 0
    resolution: str = ""
    saved_format: str = ""
    note: str = ""
    error: dict | None = None
    already: bool = False
    cookies_used: str = ""
    created: float = 0.0
    started: float = 0.0
    finished: float = 0.0
    # Private: partial-file stems this job may have left, for cleanup on remove.
    temp_bases: list = field(default_factory=list)

    _PRIVATE = ("temp_bases",)

    def public(self) -> dict:
        d = asdict(self)
        for key in self._PRIVATE:
            d.pop(key, None)
        d["filename"] = os.path.basename(self.filepath) if self.filepath else ""
        d["missing"] = bool(self.status == "done" and self.filepath and not os.path.exists(self.filepath))
        return d

    def record(self) -> dict:
        return asdict(self)

    @classmethod
    def from_record(cls, rec: dict) -> "Job | None":
        names = {f.name for f in fields(cls)}
        try:
            job = cls(**{k: v for k, v in rec.items() if k in names})
        except TypeError:
            return None
        if not isinstance(job.id, str) or not isinstance(job.url, str):
            return None
        return job


AUDIO_EXTS = frozenset({".mp3", ".m4a", ".opus", ".flac", ".wav", ".aac", ".ogg", ".oga", ".weba"})


def _audio_only_note(site: str, duration, has_thumbnails: bool) -> str:
    """Why a video request came back as sound only.

    TikTok gives audio only for two different reasons. A photo or slideshow post
    really has nothing but its backing track. A Shop or promoted video is a real
    clip whose video address TikTok blanks out, so only its music can be fetched;
    nothing Rippr can send (cookies, another format) gets the video back. A real
    clip still reports a length and cover thumbnails, which a photo post doesn't.
    """
    if (site or "").lower() == "tiktok":
        if duration and duration > 0 and has_thumbnails:
            return ("TikTok didn't provide this video, so only its sound was saved. "
                    "Some Shop and promoted videos are served this way and can't be downloaded")
        return "This post has no video, so its sound was saved. Photo and slideshow posts work this way"
    return "This link only has sound, so that's what was saved"


class _Runtime:
    """Per-run scratch state that never leaves the engine."""

    def __init__(self, job: Job):
        self.job = job
        self.cancel = threading.Event()
        self.interrupt = False       # app is quitting: keep partial files to resume later
        self.remove_after = False
        self.procs: list = []
        self.log: deque[str] = deque(maxlen=600)
        self.errors: list[str] = []
        self.started = _now()
        self.has_ffmpeg = False
        self.browser: str | None = None
        self.bases: set[str] = set()
        self.completed_bases: set[str] = set()
        self.preexisting: set[str] = set()
        self.new_dirs: set[str] = set()
        self.finals: list[str] = []
        self.already: list[str] = []
        self.plan: list[tuple[str, int]] = []
        self.parts: dict[str, tuple[int, int]] = {}
        self.finished_parts: set[str] = set()
        self.item_vcodec: str | None = None
        self.item_duration: float | None = None
        self.item_has_thumbnails = False
        self.max_side = 0
        self.chosen_side = 0
        self.skipped_live = 0
        self.subs_missing = False
        self.last_emit = 0.0
        self.n_entries = 0
        self.ydl = None

    def write(self, line: str) -> None:
        self.log.append(f"{time.strftime('%H:%M:%S')} {line}")

    def kill_procs(self) -> None:
        for proc in list(self.procs):
            try:
                if proc.poll() is None:
                    proc.kill()
            except Exception:
                pass


class _JobLogger:
    def __init__(self, rt: _Runtime):
        self.rt = rt

    def debug(self, msg: str) -> None:
        if msg.startswith("[debug] "):
            return
        self.rt.write(msg)

    def info(self, msg: str) -> None:
        self.rt.write(msg)

    def warning(self, msg: str) -> None:
        self.rt.write(f"WARNING: {msg}")

    def error(self, msg: str) -> None:
        self.rt.write(msg)
        self.rt.errors.append(msg)


class _QuietLogger:
    def __init__(self):
        self.errors: list[str] = []

    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass

    def error(self, msg):
        self.errors.append(msg)


class _Failure(Exception):
    """A job failed for a reason worth showing the user."""


class _Cancelled(Exception):
    pass


# --- yt-dlp customisations ---------------------------------------------------------------------

class _YDL(YoutubeDL):
    """Pick exactly one subtitle track, and never fail a video over subtitles."""

    rippr_sub_lang: str | None = None
    rippr_rt: _Runtime | None = None

    def process_subtitles(self, video_id, normal_subtitles, automatic_captions):
        lang = self.rippr_sub_lang
        if not lang:
            return super().process_subtitles(video_id, normal_subtitles, automatic_captions)
        key, source = pick_subtitle(lang, normal_subtitles or {}, automatic_captions or {})
        if not key:
            if self.rippr_rt is not None:
                self.rippr_rt.subs_missing = True
            return None
        normal = {key: normal_subtitles[key]} if source == "normal" else {}
        auto = {key: automatic_captions[key]} if source == "auto" else {}
        return super().process_subtitles(video_id, normal, auto)

    def _write_subtitles(self, info_dict, filename):
        try:
            return super()._write_subtitles(info_dict, filename)
        except DownloadError as err:
            self.report_warning(f"Skipped subtitles: {err}")
            if self.rippr_rt is not None:
                self.rippr_rt.subs_missing = True
            return []


class RipprNamePP(PostProcessor):
    """Runs before yt-dlp names the file: records what is being downloaded and
    picks "Title (2).mp4" when "Title.mp4" already belongs to another video."""

    def __init__(self, downloader, callback):
        super().__init__(downloader)
        self._callback = callback

    def run(self, info):
        self._callback(self._downloader, info)
        return [], info


class RipprPlanPP(PostProcessor):
    """Runs just before the download, when the chosen formats are known."""

    def __init__(self, downloader, callback):
        super().__init__(downloader)
        self._callback = callback

    def run(self, info):
        self._callback(info)
        return [], info


class RipprSafeEmbedThumbnailPP(EmbedThumbnailPP):
    """Cover art is a bonus. If embedding it fails, keep the audio and drop the image."""

    def run(self, info):
        try:
            return super().run(info)
        except DownloadCancelled:
            raise
        except Exception as ex:
            self.report_warning(f"Skipped cover art: {ex}")
            for thumb in info.get("thumbnails") or []:
                path = thumb.get("filepath")
                if path and os.path.isfile(path):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            return [], info


def _safe(cls):
    """A post-processor whose failure costs only its own extra (tags, a
    container change, subtitle conversion), never the download itself."""

    class Safe(cls):
        def run(self, info):
            try:
                return super().run(info)
            except DownloadCancelled:
                raise
            except Exception as ex:
                self.report_warning(f"Skipped {cls.pp_key()}: {ex}")
                return [], info

    Safe.__name__ = Safe.__qualname__ = cls.__name__
    return Safe


SafeSubtitlesConvertorPP = _safe(FFmpegSubtitlesConvertorPP)
SafeThumbnailsConvertorPP = _safe(FFmpegThumbnailsConvertorPP)
SafeMetadataPP = _safe(FFmpegMetadataPP)
SafeVideoRemuxerPP = _safe(FFmpegVideoRemuxerPP)

_REMUX_KEEP = {"aac": "m4a", "m4a": "m4a", "mp3": "mp3", "opus": "opus", "ogg": "ogg"}

_POST_DOWNLOAD_PPS = ("Merger", "ExtractAudio", "VideoRemuxer", "Metadata", "EmbedThumbnail",
                      "RipprSafeEmbedThumbnail", "VideoConvertor")


def _stage_label(key: str, job: Job) -> str | None:
    if key == "Merger":
        return "Merging video and audio"
    if key == "ExtractAudio":
        return f"Converting to {job.fmt.upper()}"
    if key == "VideoRemuxer":
        return f"Packaging as {job.fmt.upper()}"
    if key == "Metadata":
        return "Writing tags"
    if key in ("EmbedThumbnail", "RipprSafeEmbedThumbnail"):
        return "Adding cover art"
    if key.startswith("Fixup"):
        return "Tidying up the file"
    if key == "SubtitlesConvertor":
        return "Converting subtitles"
    return None


# --- The manager ------------------------------------------------------------------------------

EmitFn = Callable[[str, Any], None]


class DownloadManager:
    def __init__(self, settings, history, emit: EmitFn):
        self._settings = settings
        self._history = history
        self._emit = emit
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._rt: dict[str, _Runtime] = {}
        self._logs: dict[str, deque] = {}
        self._trash: dict[str, tuple[float, Job]] = {}
        self._probe_cache: dict[tuple[str, bool], tuple[float, dict]] = {}
        self._closing = False
        _install_process_tracking()
        self._load_history()
        self._janitor = threading.Thread(target=self._janitor_loop, name="janitor", daemon=True)
        self._janitor.start()

    # ---- state ---------------------------------------------------------------------------------

    def _load_history(self) -> None:
        changed = []
        for rec in reversed(self._history.items()):
            job = Job.from_record(rec)
            if job is None:
                continue
            if job.status in ("queued", "running", "processing"):
                job.status = "interrupted"
                job.stage = ""
                job.speed = job.eta = None
                changed.append(job)
            self._jobs[job.id] = job
        for job in changed:
            self._history.put(job.record())

    def list(self) -> list[dict]:
        with self._lock:
            return [j.public() for j in reversed(list(self._jobs.values()))]

    def active_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status in ACTIVE)

    def pending_count(self) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.status in ACTIVE + ("queued",))

    def interrupted_ids(self) -> list[str]:
        with self._lock:
            return [j.id for j in self._jobs.values() if j.status == "interrupted"]

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id) if isinstance(job_id, str) else None

    def job_log(self, job_id: str) -> str:
        with self._lock:
            rt = self._rt.get(job_id)
            lines = list(rt.log) if rt else list(self._logs.get(job_id) or [])
            job = self._jobs.get(job_id)
        if not lines:
            return ""
        head = [f"Rippr {__version__}"]
        if job:
            head.append(f"Link: {job.url}")
            if job.error:
                head.append(f"Error: {job.error.get('detail') or job.error.get('title')}")
        return "\n".join(head + [""] + lines)

    def _emit_job(self, job: Job, force: bool = True) -> None:
        if not force:
            rt = self._rt.get(job.id)
            now = time.monotonic()
            if rt is not None:
                if now - rt.last_emit < 0.2:
                    return
                rt.last_emit = now
        self._emit("job", job.public())

    def _save(self, job: Job) -> None:
        self._history.put(job.record())

    # ---- queue control ------------------------------------------------------------------------

    def add(self, spec: dict) -> dict:
        if not isinstance(spec, dict):
            raise ValueError("bad request")
        url = clean_url(spec.get("url"))
        mode = spec.get("mode") if spec.get("mode") in ("video", "audio") else "video"
        from . import settings as settings_mod
        allowed = settings_mod.VIDEO_FORMATS if mode == "video" else settings_mod.AUDIO_FORMATS
        fmt = spec.get("fmt") if spec.get("fmt") in allowed else allowed[0]
        ok, quality = settings_mod._valid_quality(spec.get("quality", "best"))
        s = self._settings.all()
        lang_ok, lang = settings_mod._validate("subtitle_lang", spec.get("subtitle_lang") or s["subtitle_lang"])
        try:
            duration = float(spec["duration"]) if spec.get("duration") is not None else None
        except (TypeError, ValueError):
            duration = None
        job = Job(
            id=uuid.uuid4().hex[:12],
            url=url,
            mode=mode,
            quality=quality if ok else "best",
            fmt=fmt,
            subtitles=bool(spec.get("subtitles")) and mode == "video",
            subtitle_lang=lang if lang_ok else "en",
            folder=s["folder"],
            playlist=bool(spec.get("playlist")),
            filename_id=bool(s["filename_id"]),
            audio_cover=bool(s["audio_cover"]),
            title=_clip(spec.get("title"), 400),
            thumbnail=_clip(spec.get("thumbnail"), 4096) if str(spec.get("thumbnail") or "").startswith("http") else "",
            site=_clip(spec.get("site"), 60),
            uploader=_clip(spec.get("uploader"), 200),
            duration=duration,
            item_count=int(spec.get("count") or 0) if str(spec.get("count") or "0").isdigit() else 0,
            created=_now(),
        )
        with self._lock:
            self._jobs[job.id] = job
            self._save(job)
        self._emit_job(job)
        if job.thumbnail:
            self._prefetch_thumb(job)
        self._pump()
        return job.public()

    def cancel(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if job.status == "queued":
                job.status = "canceled"
                job.finished = _now()
                self._save(job)
                self._emit_job(job)
                return True
            rt = self._rt.get(job_id)
            if rt is None or job.status not in ACTIVE:
                return False
            rt.cancel.set()
            job.stage = "Canceling"
        rt.kill_procs()
        self._emit_job(job)
        return True

    def retry(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            gone = job.status == "done" and job.filepath and not os.path.exists(job.filepath)
            if job.status not in ("failed", "canceled", "interrupted") and not gone:
                return False
            if gone:
                job.filepath = ""
                job.filesize = 0
            self._reset(job)
            self._save(job)
        self._emit_job(job)
        self._pump()
        return True

    def resume_interrupted(self) -> int:
        with self._lock:
            jobs = [j for j in self._jobs.values() if j.status == "interrupted"]
            for job in jobs:
                self._reset(job)
                self._save(job)
        for job in jobs:
            self._emit_job(job)
        self._pump()
        return len(jobs)

    @staticmethod
    def _reset(job: Job) -> None:
        job.status = "queued"
        job.stage = ""
        job.progress = None
        job.downloaded = job.total = 0
        job.speed = job.eta = None
        job.item_index = 0
        job.item_title = ""
        job.items_failed = 0
        job.error = None
        job.note = ""
        job.already = False
        job.finished = 0.0
        if job.playlist:
            job.filepath = ""

    def remove(self, ids: list[str]) -> list[str]:
        removed = []
        with self._lock:
            for job_id in ids if isinstance(ids, list) else []:
                job = self._jobs.get(job_id)
                if job is None:
                    continue
                rt = self._rt.get(job_id)
                if rt is not None:
                    rt.remove_after = True
                    rt.cancel.set()
                    rt.kill_procs()
                    continue
                if job.status == "queued":
                    job.status = "canceled"
                del self._jobs[job_id]
                self._trash[job_id] = (time.monotonic(), job)
                removed.append(job_id)
            if removed:
                self._history.remove(set(removed))
        if removed:
            self._emit("removed", {"ids": removed})
        return removed

    def clear_finished(self) -> list[str]:
        with self._lock:
            ids = [j.id for j in self._jobs.values() if j.status in ("done", "failed", "canceled")]
        return self.remove(ids)

    def restore(self, ids: list[str]) -> int:
        restored = []
        with self._lock:
            for job_id in ids if isinstance(ids, list) else []:
                hit = self._trash.pop(job_id, None)
                if hit is None:
                    continue
                job = hit[1]
                self._jobs[job.id] = job
                # Keep creation order so the list doesn't reshuffle.
                self._jobs = dict(sorted(self._jobs.items(), key=lambda kv: kv[1].created))
                self._save(job)
                restored.append(job)
        for job in restored:
            self._emit_job(job)
        return len(restored)

    def _purge(self, job: Job) -> None:
        if job.status != "done":
            self._delete_partials(job.temp_bases, set(), since=None)
        try:
            (paths.thumbs_dir() / f"{job.id}.img").unlink(missing_ok=True)
        except OSError:
            pass
        self._logs.pop(job.id, None)

    def _janitor_loop(self) -> None:
        while True:
            time.sleep(3)
            now = time.monotonic()
            expired = []
            with self._lock:
                for job_id, (when, job) in list(self._trash.items()):
                    if now - when > TRASH_TTL:
                        expired.append(job)
                        del self._trash[job_id]
                for key, (when, _) in list(self._probe_cache.items()):
                    if now - when > PROBE_TTL:
                        del self._probe_cache[key]
            for job in expired:
                try:
                    self._purge(job)
                except Exception:
                    log.exception("purge failed")

    def _pump(self) -> None:
        with self._lock:
            if self._closing:
                return
            limit = int(self._settings.get("concurrency") or 2)
            running = len(self._rt)
            for job in list(self._jobs.values()):
                if running >= limit:
                    break
                if job.status == "queued" and job.id not in self._rt:
                    self._start(job)
                    running += 1

    def _start(self, job: Job) -> None:
        rt = _Runtime(job)
        self._rt[job.id] = rt
        job.status = "running"
        job.stage = "Starting"
        job.started = _now()
        job.progress = None
        self._save(job)
        self._emit_job(job)
        threading.Thread(target=self._run, args=(job, rt), name=f"job-{job.id}", daemon=True).start()

    def shutdown(self, timeout: float = 6.0) -> None:
        """Stop everything for app exit. Running jobs become 'interrupted' and
        keep their partial files, so they can resume next time."""
        with self._lock:
            self._closing = True
            runtimes = list(self._rt.values())
            for job in self._jobs.values():
                if job.status == "queued":
                    job.status = "interrupted"
                    self._save(job)
            trash = [job for _, job in self._trash.values()]
            self._trash.clear()
        for rt in runtimes:
            rt.interrupt = True
            rt.cancel.set()
            rt.kill_procs()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if not self._rt:
                    break
            time.sleep(0.05)
        with self._lock:
            for job_id, rt in list(self._rt.items()):
                job = rt.job
                job.status = "interrupted"
                job.stage = ""
                job.temp_bases = sorted(rt.bases - rt.completed_bases)
                self._save(job)
        for job in trash:
            try:
                self._purge(job)
            except Exception:
                pass

    # ---- running a job --------------------------------------------------------------------------

    def _run(self, job: Job, rt: _Runtime) -> None:
        _tls.rt = rt
        rt.write(f"Rippr {__version__} · {job.mode} · {job.fmt} · quality {job.quality}")
        try:
            try:
                os.makedirs(job.folder, exist_ok=True)
            except OSError as ex:
                raise _Failure(f"Permission denied: can't use the folder {job.folder} ({ex})")
            pref = self._settings.get("cookies_browser") or "auto"
            browser = None
            if pref != "off" and cookies.needs_sign_in(job.url):
                self._stage(job, "Checking your browser sign-in")
                browser = cookies.browser_for(job.url, pref)
            try:
                self._attempt(job, rt, browser)
            except _Failure as failure:
                code = errors.classify(str(failure))
                if code in SIGN_IN_CODES and browser is None and pref != "off" and not rt.cancel.is_set():
                    self._stage(job, "Checking your browser sign-in")
                    browser = cookies.browser_for(job.url, pref)
                    if not browser:
                        raise
                    rt.write(f"Retrying with cookies from {browser}")
                    self._reset_run_state(rt)
                    self._stage(job, f"Retrying with your {browser.capitalize()} sign-in")
                    self._attempt(job, rt, browser)
                else:
                    raise
            self._finish_ok(job, rt)
        except (_Cancelled, DownloadCancelled):
            self._finish_canceled(job, rt)
        except _Failure as failure:
            if rt.cancel.is_set():
                self._finish_canceled(job, rt)
            else:
                self._finish_failed(job, rt, str(failure))
        except Exception as ex:  # a bug or something unforeseen: report it, keep the app alive
            if rt.cancel.is_set():
                self._finish_canceled(job, rt)
            else:
                log.exception("job %s crashed", job.id)
                rt.write(f"Unexpected error: {ex!r}")
                self._finish_failed(job, rt, str(ex) or ex.__class__.__name__)
        finally:
            _tls.rt = None
            remove_after = False
            with self._lock:
                self._rt.pop(job.id, None)
                self._logs[job.id] = rt.log
                if len(self._logs) > 60:
                    for key in list(self._logs)[:-60]:
                        self._logs.pop(key, None)
                remove_after = rt.remove_after
                self._save(job)
            self._emit_job(job)
            if job.status in ("done", "failed"):
                self._emit("finished", {"id": job.id, "status": job.status, "title": job.title})
            if remove_after:
                self.remove([job.id])
            self._pump()

    @staticmethod
    def _reset_run_state(rt: _Runtime) -> None:
        rt.errors.clear()
        rt.plan = []
        rt.parts = {}
        rt.finished_parts = set()
        rt.skipped_live = 0

    def _stage(self, job: Job, text: str) -> None:
        job.stage = text
        self._emit_job(job)

    def _attempt(self, job: Job, rt: _Runtime, browser: str | None) -> None:
        rt.browser = browser
        opts = self._build_opts(job, rt, browser)
        try:
            with _YDL(opts) as ydl:
                rt.ydl = ydl
                ydl.rippr_rt = rt
                ydl.rippr_sub_lang = job.subtitle_lang if (job.subtitles and job.mode == "video") else None
                self._add_postprocessors(ydl, job, rt)
                if job.playlist:
                    self._run_playlist(job, rt, ydl)
                else:
                    self._run_single(job, rt, ydl)
        except _SwitchToPlaylist:
            self._reset_run_state(rt)
            self._attempt(job, rt, browser)
        except CookieLoadError as ex:
            if not browser:
                raise _Failure(str(ex))
            rt.write(f"Couldn't read cookies from {browser}: {ex}")
            cookies.forget()
            self._reset_run_state(rt)
            self._attempt(job, rt, None)
        except (DownloadError, ReExtractInfo) as ex:
            if rt.cancel.is_set():
                raise _Cancelled() from ex
            raise _Failure(str(ex)) from ex
        finally:
            rt.ydl = None
        if rt.cancel.is_set():
            raise _Cancelled()

    def _add_postprocessors(self, ydl: _YDL, job: Job, rt: _Runtime) -> None:
        ydl.add_post_processor(RipprNamePP(ydl, lambda y, info: self._on_item(job, rt, y, info)), when="video")
        ydl.add_post_processor(RipprPlanPP(ydl, lambda info: self._on_plan(job, rt, info)), when="before_dl")
        if not rt.has_ffmpeg:
            return
        if job.mode == "video":
            if job.subtitles:
                ydl.add_post_processor(SafeSubtitlesConvertorPP(ydl, format="srt"), when="before_dl")
            if job.fmt in ("mp4", "mkv"):
                rules = "/".join(f"{src}>{dst}" for src, dst in _REMUX_KEEP.items())
                ydl.add_post_processor(SafeVideoRemuxerPP(ydl, preferedformat=f"{rules}/{job.fmt}"),
                                       when="post_process")
            return
        cover = job.audio_cover and job.fmt in ("mp3", "m4a", "flac", "opus")
        if cover:
            ydl.add_post_processor(SafeThumbnailsConvertorPP(ydl, format="jpg"), when="before_dl")
        ydl.add_post_processor(FFmpegExtractAudioPP(ydl, preferredcodec=job.fmt, preferredquality="0"),
                               when="post_process")
        ydl.add_post_processor(SafeMetadataPP(ydl, add_metadata=True, add_chapters=False),
                               when="post_process")
        if cover:
            ydl.add_post_processor(RipprSafeEmbedThumbnailPP(ydl), when="post_process")

    def _cached_info(self, url: str) -> dict | None:
        with self._lock:
            hit = self._probe_cache.get((url, False))
        if not hit or time.monotonic() - hit[0] > PROBE_TTL:
            return None
        info = hit[1]
        if info.get("_type", "video") != "video" or not info.get("formats"):
            return None
        return info

    def _forget_probe(self, url: str) -> None:
        with self._lock:
            self._probe_cache.pop((url, False), None)

    def _run_single(self, job: Job, rt: _Runtime, ydl: _YDL) -> None:
        cached = self._cached_info(job.url)
        if cached is not None:
            rt.write("Using the details read when the link was pasted")
            try:
                self._process(job, rt, ydl, ydl.sanitize_info(dict(cached), remove_private_keys=True))
                return
            except (DownloadError, ReExtractInfo) as ex:
                if rt.cancel.is_set() or rt.finals or rt.already:
                    raise
                # Format links can go stale; read the page again, like yt-dlp's
                # own --load-info-json does.
                rt.write(f"Saved details didn't work ({ex}); reading the link again")
                self._forget_probe(job.url)
                self._reset_run_state(rt)
        self._stage(job, "Reading link")
        info = ydl.extract_info(job.url, download=False, process=False)
        if rt.cancel.is_set():
            raise _Cancelled()
        if not info:
            raise _Failure(rt.errors[-1] if rt.errors else "Couldn't read this link")
        if info.get("_type") in ("playlist", "multi_video"):
            job.playlist = True
            rt.write("This link is a playlist; downloading every item")
            raise _SwitchToPlaylist()
        self._process(job, rt, ydl, info)

    def _process(self, job: Job, rt: _Runtime, ydl: _YDL, info: dict) -> None:
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            raise _Failure("The stream is live right now")
        ydl.process_ie_result(info, download=True)
        if rt.cancel.is_set():
            raise _Cancelled()
        if not rt.finals and not rt.already:
            if rt.skipped_live:
                raise _Failure("The stream is live right now")
            raise _Failure(rt.errors[-1] if rt.errors else "Nothing was downloaded")

    def _run_playlist(self, job: Job, rt: _Runtime, ydl: _YDL) -> None:
        self._stage(job, "Reading playlist")
        info = ydl.extract_info(job.url, download=True)
        if rt.cancel.is_set():
            raise _Cancelled()
        if info is None:
            raise _Failure(rt.errors[-1] if rt.errors else "Couldn't read this playlist")
        entries = info.get("entries") or []
        try:
            attempted = len(entries)
        except TypeError:
            attempted = 0
        rt.n_entries = max(rt.n_entries, attempted, job.item_count if not attempted else 0)
        if not job.title:
            job.title = info.get("title") or info.get("id") or job.url
        if not rt.finals and not rt.already:
            if rt.skipped_live and not rt.errors:
                raise _Failure("The stream is live right now")
            raise _Failure(rt.errors[-1] if rt.errors else "Nothing in this playlist could be saved")

    # ---- options -------------------------------------------------------------------------------------

    def _build_opts(self, job: Job, rt: _Runtime, browser: str | None) -> dict:
        ff = components.ffmpeg()
        rt.has_ffmpeg = bool(ff.get("available"))
        name = "%(title).150B"
        if job.filename_id:
            name += " [%(id)s]"
        name += "%(rippr_suffix)s"
        if job.playlist:
            tmpl = ("%(playlist_title,playlist_id|Playlist).100B/"
                    "%(playlist_index,playlist_autonumber|0)03d - " + name + ".%(ext)s")
        else:
            tmpl = name + ".%(ext)s"

        opts: dict[str, Any] = {
            "logger": _JobLogger(rt),
            "quiet": True,
            "noprogress": True,
            "color": "never",
            "paths": {"home": job.folder},
            "outtmpl": {"default": tmpl},
            "outtmpl_na_placeholder": "",
            "windowsfilenames": True,
            "updatetime": False,
            "noplaylist": not job.playlist,
            "allow_playlist_files": False,
            "ignoreerrors": "only_download" if job.playlist else False,
            "retries": 10,
            "fragment_retries": 10,
            "extractor_retries": 3,
            "file_access_retries": 5,
            "socket_timeout": 30,
            "concurrent_fragment_downloads": 4,
            "continuedl": True,
            "progress_hooks": [lambda d: self._on_progress(job, rt, d)],
            "postprocessor_hooks": [lambda d: self._on_pp(job, rt, d)],
            "post_hooks": [lambda path: self._on_done_item(job, rt, path)],
            "match_filter": lambda info, *, incomplete=False: self._match(job, rt, info, incomplete),
            "js_runtimes": components.ytdlp_js_runtimes(),
            "cachedir": str(paths.cache_dir()),
        }
        if rt.has_ffmpeg:
            opts["ffmpeg_location"] = ff["dir"]
        if browser:
            opts["cookiesfrombrowser"] = (browser,)
            job.cookies_used = browser

        if job.mode == "video":
            opts["format"], opts["format_sort"] = formats.video_format(job.quality, job.fmt, rt.has_ffmpeg)
            if rt.has_ffmpeg:
                opts["merge_output_format"] = {"mp4": "mp4", "mkv": "mkv", "webm": "webm/mkv"}[job.fmt]
            if job.subtitles:
                opts.update(writesubtitles=True, writeautomaticsub=True,
                            subtitleslangs=["all"], subtitlesformat="srt/vtt/best")
        else:
            if job.fmt == "m4a":
                opts["format_sort"] = ["acodec:aac", "aext:m4a"]
            elif job.fmt == "opus":
                opts["format_sort"] = ["acodec:opus"]
            if rt.has_ffmpeg:
                opts["format"] = "ba/b"
                if job.audio_cover and job.fmt in ("mp3", "m4a", "flac", "opus"):
                    opts["writethumbnail"] = True
            else:
                opts["format"] = {"opus": "ba[acodec=opus]/ba/b"}.get(job.fmt, "ba[ext=m4a]/ba/b")
        return opts

    # ---- hooks --------------------------------------------------------------------------------------

    def _final_ext(self, job: Job, rt: _Runtime, info: dict) -> str:
        """The extension the file will have after every post-processor ran, so
        name clashes are checked against the real final name."""
        ext = (info.get("ext") or "mp4").lower()
        if not rt.has_ffmpeg:
            return ext
        if job.mode == "audio":
            return job.fmt
        if job.fmt in ("mp4", "mkv"):
            return _REMUX_KEEP.get(ext, job.fmt)
        return ext

    def _is_same_video(self, job: Job, path: str, info: dict) -> bool:
        if job.playlist:
            # Numbered files inside a playlist folder: re-running a playlist
            # picks up where it left off instead of duplicating it.
            return True
        norm = _norm(path)
        vid = str(info.get("id") or "")
        ie = info.get("extractor_key") or info.get("ie_key") or ""
        with self._lock:
            for other in self._jobs.values():
                if (other.status == "done" and other.filepath and other.video_id == vid
                        and (not other.ie or not ie or other.ie == ie)
                        and _norm(other.filepath) == norm):
                    return True
        return False

    def _name_chain(self, job: Job, rt: _Runtime, ydl, info: dict) -> tuple[str, str | None, str]:
        """(suffix, existing same-video file or None, final stem)."""
        probe = dict(info)
        probe["rippr_suffix"] = ""
        stem = os.path.splitext(ydl.prepare_filename(probe))[0]
        ext = self._final_ext(job, rt, info)
        for n in range(1, 100):
            suffix = "" if n == 1 else f" ({n})"
            candidate = f"{stem}{suffix}.{ext}"
            if not os.path.exists(candidate):
                return suffix, None, stem + suffix
            if self._is_same_video(job, candidate, info):
                return suffix, candidate, stem + suffix
        suffix = f" ({uuid.uuid4().hex[:6]})"
        return suffix, None, stem + suffix

    def _match(self, job: Job, rt: _Runtime, info: dict, incomplete) -> str | None:
        if rt.cancel.is_set():
            raise DownloadCancelled("Canceled")
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            rt.skipped_live += 1
            return "Skipping a live stream"
        if incomplete:
            return None
        try:
            ydl = _current_ydl(info)
        except Exception:
            ydl = None
        if ydl is None:
            return None
        _, existing, _ = self._name_chain(job, rt, ydl, info)
        if existing:
            self._apply_meta(job, rt, info)
            rt.already.append(existing)
            rt.write(f"Already saved: {existing}")
            if job.playlist:
                self._emit_job(job)
            return "Already downloaded"
        return None

    def _apply_meta(self, job: Job, rt: _Runtime, info: dict) -> None:
        """Copy what we now know about the video onto the job."""
        if job.playlist:
            idx = info.get("playlist_index") or info.get("playlist_autonumber")
            n = info.get("n_entries") or info.get("playlist_count")
            if n:
                rt.n_entries = max(rt.n_entries, int(n))
                job.item_count = rt.n_entries
            if info.get("playlist_autonumber"):
                job.item_index = int(info["playlist_autonumber"])
            elif idx:
                job.item_index = int(idx)
            job.item_title = _clip(info.get("title"), 400)
            if not job.title:
                job.title = _clip(info.get("playlist_title") or info.get("playlist"), 400)
            if not job.thumbnail:
                job.thumbnail = formats.pick_thumbnail(info)
                if job.thumbnail:
                    self._prefetch_thumb(job)
            return
        job.title = _clip(info.get("title") or info.get("id"), 400) or job.title
        thumb = formats.pick_thumbnail(info)
        if thumb and thumb != job.thumbnail:
            job.thumbnail = thumb
            self._prefetch_thumb(job)
        job.uploader = _clip(info.get("uploader") or info.get("channel") or info.get("uploader_id"), 200) or job.uploader
        job.duration = info.get("duration") or job.duration
        job.site = formats.site_name(info) or job.site
        job.video_id = str(info.get("id") or "")
        job.ie = info.get("extractor_key") or info.get("ie_key") or ""
        sides = [formats.frame_side(f) or 0 for f in info.get("formats") or [] if f.get("vcodec") != "none"]
        rt.max_side = max(sides, default=0)

    def _on_item(self, job: Job, rt: _Runtime, ydl, info: dict) -> None:
        """A video is about to be downloaded (once per playlist item)."""
        if rt.cancel.is_set():
            raise DownloadCancelled("Canceled")
        suffix, _, base = self._name_chain(job, rt, ydl, info)
        info["rippr_suffix"] = suffix
        folder, stem = os.path.split(base)
        if not os.path.isdir(folder):
            rt.new_dirs.add(folder)
        else:
            for p in glob.glob(os.path.join(glob.escape(folder), glob.escape(stem) + ".*")):
                # Leftover .part/.fNNN files are an earlier attempt at this same
                # download (yt-dlp resumes them), not the user's files to protect.
                if not _looks_partial(p):
                    rt.preexisting.add(_norm(p))
        rt.bases.add(base)
        rt.plan = []
        rt.parts = {}
        rt.finished_parts = set()

        self._apply_meta(job, rt, info)
        job.status = "running"
        job.stage = "Downloading"
        self._emit_job(job)

    def _on_plan(self, job: Job, rt: _Runtime, info: dict) -> None:
        fmts = info.get("requested_formats") or [info]
        duration = info.get("duration")
        rt.plan = [(str(f.get("format_id")), _est_size(f, duration)) for f in fmts]
        rt.item_vcodec = info.get("vcodec")
        rt.item_duration = info.get("duration")
        rt.item_has_thumbnails = bool(info.get("thumbnails") or info.get("thumbnail"))
        side = formats.frame_side(info) or 0
        if rt.item_vcodec != "none" and side:
            rt.chosen_side = side
            job.resolution = formats.quality_label(formats.snap(side))
        else:
            job.resolution = ""

    def _on_progress(self, job: Job, rt: _Runtime, d: dict) -> None:
        if rt.cancel.is_set():
            raise DownloadCancelled("Canceled")
        info = d.get("info_dict") or {}
        fid = info.get("format_id")
        if not fid:
            return  # subtitles and other side files
        fid = str(fid)
        status = d.get("status")
        if status == "downloading":
            done = int(d.get("downloaded_bytes") or 0)
            total = int(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
            rt.parts[fid] = (done, total)
            job.speed = d.get("speed")
        elif status == "finished":
            total = int(d.get("total_bytes") or d.get("downloaded_bytes") or 0)
            prev = rt.parts.get(fid, (0, 0))
            size = total or prev[1] or prev[0]
            rt.parts[fid] = (size, size)
            rt.finished_parts.add(fid)
        else:
            return

        plan = rt.plan if rt.plan and fid in {p[0] for p in rt.plan} else [(fid, 0)]
        estimates = [est for _, est in plan]
        even = not all(estimates)
        frac = 0.0
        done_sum = total_sum = 0
        for pid, est in plan:
            p_done, p_total = rt.parts.get(pid, (0, 0))
            size = p_total or est
            total_sum += size
            done_sum += p_done
            part = min(1.0, p_done / size) if size else (1.0 if pid in rt.finished_parts else 0.0)
            weight = (1 / len(plan)) if even else est / sum(estimates)
            frac += weight * part
        frac = max(0.0, min(1.0, frac))

        if job.playlist and rt.n_entries:
            completed = len(rt.finals) + len(rt.already)
            job.progress = min(1.0, (completed + frac) / rt.n_entries)
        else:
            job.progress = frac
        job.downloaded = done_sum
        job.total = total_sum
        if job.speed and total_sum > done_sum:
            job.eta = (total_sum - done_sum) / job.speed
        else:
            job.eta = d.get("eta")
        if job.status != "running" or job.stage != "Downloading":
            job.status = "running"
            job.stage = "Downloading"
            self._emit_job(job)
        else:
            self._emit_job(job, force=False)

    def _on_pp(self, job: Job, rt: _Runtime, d: dict) -> None:
        if rt.cancel.is_set():
            raise DownloadCancelled("Canceled")
        if d.get("status") != "started":
            return
        key = d.get("postprocessor") or ""
        label = _stage_label(key, job)
        if not label:
            return
        if key == "VideoRemuxer":
            ext = ((d.get("info_dict") or {}).get("ext") or "").lower()
            if _REMUX_KEEP.get(ext, job.fmt) == ext:
                return  # already the right container: nothing visible happens
        job.stage = label
        if key in _POST_DOWNLOAD_PPS or key.startswith("Fixup"):
            job.status = "processing"
            job.speed = job.eta = None
            if not job.playlist:
                job.progress = 1.0
        self._emit_job(job)

    def _on_done_item(self, job: Job, rt: _Runtime, path: str) -> None:
        if rt.cancel.is_set():
            return
        rt.finals.append(path)
        rt.completed_bases.add(os.path.splitext(path)[0])
        rt.write(f"Saved: {path}")
        if job.playlist:
            completed = len(rt.finals) + len(rt.already)
            if rt.n_entries:
                job.progress = min(1.0, completed / rt.n_entries)
            job.status = "running"
            job.stage = "Downloading"
            self._emit_job(job)

    # ---- outcomes --------------------------------------------------------------------------------------

    def _finish_ok(self, job: Job, rt: _Runtime) -> None:
        notes = []
        job.status = "done"
        job.stage = ""
        job.progress = 1.0
        job.speed = job.eta = None
        job.error = None
        job.finished = _now()
        job.temp_bases = []
        if job.playlist:
            saved = rt.finals + rt.already
            folder = os.path.dirname(saved[0]) if saved else job.folder
            job.filepath = folder
            job.filesize = sum(_size_of(p) for p in rt.finals)
            total = max(rt.n_entries, len(saved))
            job.item_count = total
            job.item_index = total
            job.items_failed = max(0, total - len(saved))
            job.item_title = ""
            job.saved_format = job.fmt.upper() if (rt.has_ffmpeg or job.mode == "video") else ""
            if job.items_failed:
                notes.append(f"{job.items_failed} of {total} couldn't be saved")
            if rt.already and not rt.finals:
                notes.append("Everything was already in your folder")
            elif rt.already:
                notes.append(f"{len(rt.already)} already in your folder")
        else:
            path = rt.finals[-1] if rt.finals else rt.already[-1]
            job.filepath = path
            job.filesize = _size_of(path)
            ext = os.path.splitext(path)[1].lstrip(".").lower()
            job.saved_format = ext.upper()
            if rt.already and not rt.finals:
                job.already = True
                notes.append("Already in your folder")
                if job.mode == "video":
                    side = _video_short_side(path)
                    job.resolution = formats.quality_label(formats.snap(side)) if side else ""
            # The saved file's extension backs up the vcodec check: yt-dlp doesn't
            # always report vcodec for the format it fell back to.
            audio_only = rt.item_vcodec == "none" or f".{ext}" in AUDIO_EXTS
            if job.mode == "video":
                if audio_only:
                    notes.append(_audio_only_note(job.site, rt.item_duration, rt.item_has_thumbnails))
                    job.resolution = ""
                elif ext and ext != job.fmt:
                    reason = f" (FFmpeg is needed for {job.fmt.upper()})" if not rt.has_ffmpeg else ""
                    notes.append(f"Saved as {ext.upper()}{reason}")
                if not rt.has_ffmpeg and not audio_only and rt.max_side and rt.chosen_side and \
                        formats.snap(rt.max_side) > formats.snap(rt.chosen_side):
                    notes.append(f"Install FFmpeg to get {formats.quality_label(formats.snap(rt.max_side))}")
                if job.subtitles and rt.subs_missing:
                    notes.append(f"No {lang_name(job.subtitle_lang)} subtitles")
            elif ext and ext != job.fmt and not job.already:
                if not rt.has_ffmpeg:
                    notes.append(f"Saved as {ext.upper()} (FFmpeg converts audio to {job.fmt.upper()})")
                else:
                    notes.append(f"Saved as {ext.upper()}")
        job.note = " · ".join(notes)

    def _finish_failed(self, job: Job, rt: _Runtime, message: str) -> None:
        rt.write(f"Failed: {message}")
        fe = errors.friendly(message, site=job.site, used_cookies=rt.browser,
                             ffmpeg_missing=not rt.has_ffmpeg)
        job.status = "failed"
        job.stage = ""
        job.speed = job.eta = None
        job.error = fe.to_dict()
        job.finished = _now()
        job.temp_bases = sorted(rt.bases - rt.completed_bases)
        if job.playlist and rt.finals:
            job.filepath = os.path.dirname(rt.finals[0])

    def _finish_canceled(self, job: Job, rt: _Runtime) -> None:
        rt.kill_procs()
        job.speed = job.eta = None
        job.stage = ""
        job.finished = _now()
        if rt.interrupt:
            job.status = "interrupted"
            job.temp_bases = sorted(rt.bases - rt.completed_bases)
            return
        job.status = "canceled"
        job.progress = None
        job.temp_bases = []
        # Give killed processes a moment to let go of their files.
        for proc in rt.procs:
            try:
                proc.wait(timeout=2)
            except Exception:
                pass
        self._delete_partials(rt.bases - rt.completed_bases, rt.preexisting, since=rt.started - 2)
        for folder in sorted(rt.new_dirs, key=len, reverse=True):
            try:
                os.rmdir(folder)
            except OSError:
                pass
        if job.playlist and rt.finals:
            job.note = f"Stopped after {len(rt.finals)} of {rt.n_entries or '?'}"
            job.filepath = os.path.dirname(rt.finals[0])

    @staticmethod
    def _delete_partials(bases, keep: set[str], since: float | None) -> None:
        """Delete the files yt-dlp made for these output stems: .part files,
        .fNNN streams, .temp files, .ytdl state, subtitles and thumbnails."""
        for base in bases:
            folder, stem = os.path.split(base)
            if not folder or not stem:
                continue
            for p in glob.glob(os.path.join(glob.escape(folder), glob.escape(stem) + ".*")):
                if _norm(p) in keep:
                    continue
                try:
                    partial = _looks_partial(p)
                    # Partial files go whenever they're ours; anything else only
                    # if this run made it (a subtitle or thumbnail it wrote).
                    if not partial and (since is None or os.path.getmtime(p) < since):
                        continue
                    os.remove(p)
                except OSError:
                    pass

    # ---- probing -------------------------------------------------------------------------------------

    def probe(self, url: str, playlist: bool = False) -> dict:
        try:
            url = clean_url(url)
        except ValueError:
            fe = errors.friendly("unsupported url")
            return {"ok": False, "error": fe.to_dict()}
        key = (url, bool(playlist))
        with self._lock:
            hit = self._probe_cache.get(key)
        if hit and time.monotonic() - hit[0] < PROBE_TTL:
            info, browser = hit[1], hit[1].get("__rippr_cookies")
        else:
            pref = self._settings.get("cookies_browser") or "auto"
            browser = cookies.browser_for(url, pref) if (pref != "off" and cookies.needs_sign_in(url)) else None
            try:
                info = self._extract(url, playlist, browser)
            except Exception as ex:
                msg = str(ex)
                code = errors.classify(msg)
                if code in SIGN_IN_CODES and browser is None and pref != "off":
                    browser = cookies.browser_for(url, pref)
                    if browser:
                        try:
                            info = self._extract(url, playlist, browser)
                        except Exception as ex2:
                            msg = str(ex2)
                            info = None
                    else:
                        info = None
                else:
                    info = None
                if info is None:
                    fe = errors.friendly(msg, site=cookies.host_of(url), used_cookies=browser)
                    return {"ok": False, "error": fe.to_dict(), "url": url}
            info["__rippr_cookies"] = browser
            with self._lock:
                now = time.monotonic()
                self._probe_cache[key] = (now, info)
                canonical = info.get("webpage_url")
                if canonical and canonical != url:
                    self._probe_cache[(canonical, bool(playlist))] = (now, info)
        container = self._settings.get("video_format") or "mp4"
        out = formats.describe(info, url, container)
        out["cookies"] = browser or ""
        if playlist and out["kind"] == "playlist":
            out["url"] = url if not info.get("webpage_url") else info["webpage_url"]
        if out.get("is_live"):
            out["ok"] = False
            out["error"] = errors.friendly("is live").to_dict()
        return out

    def _extract(self, url: str, playlist: bool, browser: str | None) -> dict:
        logger = _QuietLogger()
        opts = {
            "logger": logger,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "color": "never",
            "skip_download": True,
            "noplaylist": not playlist,
            "extract_flat": "in_playlist",
            "socket_timeout": 20,
            "extractor_retries": 2,
            "js_runtimes": components.ytdlp_js_runtimes(),
            "cachedir": str(paths.cache_dir()),
        }
        ff = components.ffmpeg()
        if ff.get("available"):
            opts["ffmpeg_location"] = ff["dir"]
        if browser:
            opts["cookiesfrombrowser"] = (browser,)
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        if not info:
            raise DownloadError(logger.errors[-1] if logger.errors else "Couldn't read this link")
        return info

    # ---- thumbnails ------------------------------------------------------------------------------------

    def _prefetch_thumb(self, job: Job) -> None:
        url, referer, job_id = job.thumbnail, job.url, job.id

        def work():
            target = paths.thumbs_dir() / f"{job_id}.img"
            if target.exists():
                return
            data = fetch_image(url, referer)
            if data:
                try:
                    target.write_bytes(data)
                except OSError:
                    pass

        threading.Thread(target=work, name="thumb", daemon=True).start()

    def job_thumbnail(self, job_id: str) -> str | None:
        if not isinstance(job_id, str) or not job_id.isalnum():
            return None
        target = paths.thumbs_dir() / f"{job_id}.img"
        try:
            data = target.read_bytes()
            if _mime(data):
                return data_uri(data)
        except OSError:
            pass
        job = self.get(job_id)
        if job is None or not job.thumbnail:
            return None
        data = fetch_image(job.thumbnail, job.url)
        if not data:
            return None
        try:
            target.write_bytes(data)
        except OSError:
            pass
        return data_uri(data)


class _SwitchToPlaylist(Exception):
    pass


def _video_short_side(path: str) -> int:
    """The smaller side of a saved file's video, read with ffprobe; 0 if unknown."""
    ff = components.ffmpeg()
    if not (ff.get("available") and ff.get("ffprobe") and ff.get("dir")):
        return 0
    exe = os.path.join(ff["dir"], "ffprobe.exe" if os.name == "nt" else "ffprobe")
    try:
        out = subprocess.run(
            [exe, "-v", "error", "-select_streams", "v", "-show_entries",
             "stream=width,height:stream_disposition=attached_pic", "-of", "json", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for stream in json.loads(out.stdout or "{}").get("streams", []):
            if (stream.get("disposition") or {}).get("attached_pic"):
                continue  # cover art, not the video
            w, h = int(stream.get("width") or 0), int(stream.get("height") or 0)
            if w and h:
                return max(min(w, h), round(max(w, h) * 9 / 16))  # as formats.frame_side
    except Exception:
        log.debug("ffprobe failed for %s", path, exc_info=True)
    return 0


def _looks_partial(path: str) -> bool:
    name = os.path.basename(path).lower()
    return (name.endswith((".part", ".ytdl", ".temp", ".tmp")) or ".part-frag" in name
            or ".temp." in name or _is_format_stream(name))


def _is_format_stream(name: str) -> bool:
    # "Title.f137.mp4", "Title.f251-9.webm"
    parts = name.rsplit(".", 2)
    return len(parts) == 3 and parts[1].startswith("f") and parts[1][1:2].isdigit()


def _current_ydl(info: dict):
    """The YoutubeDL instance running on this thread (match_filter isn't given it)."""
    rt = getattr(_tls, "rt", None)
    return getattr(rt, "ydl", None)
