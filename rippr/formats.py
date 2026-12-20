"""Read a link's metadata and boil yt-dlp's format list down to honest choices.

A YouTube video can expose 30+ formats. People choose a resolution, so the
picker shows one row per distinct resolution with an estimated size, labelled
the way sites label them: by the height a 16:9 frame of the same size would
have. A 1080x1920 Short is 1080p, and so is a 1920x804 widescreen film.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlparse

TIERS = (4320, 2160, 1440, 1080, 720, 480, 360, 240, 144)

SITE_NAMES = {
    "youtube": "YouTube", "youtubetab": "YouTube", "youtubeclip": "YouTube",
    "tiktok": "TikTok", "tiktokuser": "TikTok", "tiktokvm": "TikTok",
    "instagram": "Instagram", "instagramstory": "Instagram", "instagramuser": "Instagram",
    "twitter": "X", "twitterbroadcast": "X", "twittercard": "X",
    "facebook": "Facebook", "facebookreel": "Facebook",
    "reddit": "Reddit", "vimeo": "Vimeo", "soundcloud": "SoundCloud", "soundcloudset": "SoundCloud",
    "twitch": "Twitch", "twitchvod": "Twitch", "twitchclips": "Twitch",
    "dailymotion": "Dailymotion", "bilibili": "Bilibili", "bandcamp": "Bandcamp",
    "pinterest": "Pinterest", "tumblr": "Tumblr", "threads": "Threads", "bluesky": "Bluesky",
    "generic": "",
}


def site_name(info: dict) -> str:
    key = (info.get("extractor_key") or info.get("ie_key") or "").lower()
    if key in SITE_NAMES:
        name = SITE_NAMES[key]
    else:
        name = info.get("extractor_key") or ""
    if not name:
        host = (urlparse(info.get("webpage_url") or info.get("url") or "").hostname or "")
        name = host[4:] if host.startswith("www.") else host
    return name


def has_list_param(url: str) -> bool:
    """A YouTube watch link that is also inside a playlist (…&list=…)."""
    try:
        q = parse_qs(urlparse(url).query)
    except ValueError:
        return False
    lst = (q.get("list") or [""])[0]
    # Radio "mixes" (RD…) are endless and personal; don't offer them as a playlist.
    return bool(lst) and not lst.startswith(("RD", "UL", "LL"))


def short_side(f: dict) -> int | None:
    w, h = f.get("width"), f.get("height")
    if w and h:
        return int(min(w, h))
    return int(h) if h else None


def frame_side(f: dict) -> int | None:
    """The height a 16:9 frame of this size would have; how "1080p" is meant."""
    w, h = f.get("width"), f.get("height")
    if w and h:
        return int(max(min(w, h), round(max(w, h) * 9 / 16)))
    return int(h) if h else None


def video_format(quality: str, container: str, has_ffmpeg: bool) -> tuple[str, list[str]]:
    """yt-dlp's format spec and sort order for a video job.

    For a chosen tier T the short side is capped softly (res:T*1.08, so a video
    that only exists bigger still downloads) and the long side hard at
    T*1.08*16/9, which keeps a 2560x1072 film out of "1080p"."""
    cap = ""
    if str(quality).isdigit():
        t = int(quality) * 1.08
        long_max = int(t * 16 / 9)
        sort = [f"res:{int(t)}", "fps"]
        cap = f"[width<=?{long_max}][height<=?{long_max}]"
    else:
        sort = ["res", "fps"]
    if container == "mp4":
        sort += ["vcodec:h264", "acodec:aac", "ext:mp4:m4a"]
    elif container == "webm":
        sort += ["vcodec:vp9", "acodec:opus", "ext:webm:webm"]
    if has_ffmpeg:
        spec = f"bv*{cap}+ba/b{cap}/bv*+ba/b/b*" if cap else "bv*+ba/b/b*"
    else:
        spec = f"b{cap}/b/b*" if cap else "b/b*"
    return spec, sort


def snap(side: int) -> int:
    for t in TIERS:
        if abs(side - t) / t <= 0.08:
            return t
    return side


def quality_label(tier: int) -> str:
    if tier >= 4000:
        return "8K"
    if tier >= 2000:
        return "4K"
    return f"{tier}p"


def _size(f: dict, duration: float | None) -> int | None:
    size = f.get("filesize") or f.get("filesize_approx")
    if size:
        return int(size)
    tbr = f.get("tbr")
    if tbr and duration:
        return int(tbr * 1000 / 8 * duration)
    return None


def _is_video(f: dict) -> bool:
    vc = f.get("vcodec")
    if vc == "none":
        return False
    return bool(f.get("height") or f.get("width") or (vc and vc != "none"))


def _is_audio_only(f: dict) -> bool:
    return f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")


def _codec_rank(f: dict, container: str) -> int:
    vc = (f.get("vcodec") or "").lower()
    if container == "mp4":
        return 2 if vc.startswith(("avc", "h264")) else 1
    if container == "webm":
        return 2 if vc.startswith(("vp9", "vp09")) else 1
    return 1


def curate(info: dict, container: str = "mp4") -> dict[str, Any]:
    """Return {'qualities': [...], 'audio_size', 'has_video', 'has_audio'}."""
    formats = info.get("formats") or ([info] if info.get("url") else [])
    duration = info.get("duration")

    audio_only = [f for f in formats if _is_audio_only(f)]
    best_audio = None
    if audio_only:
        def arank(f):
            ac = (f.get("acodec") or "").lower()
            pref = 1
            if container == "mp4" and ac.startswith(("mp4a", "aac")):
                pref = 2
            elif container == "webm" and ac.startswith("opus"):
                pref = 2
            return (pref, f.get("abr") or f.get("tbr") or 0)
        best_audio = max(audio_only, key=arank)
    audio_size = _size(best_audio, duration) if best_audio else None

    groups: dict[int, dict] = {}
    for f in formats:
        if not _is_video(f):
            continue
        side = frame_side(f)
        if not side or side < 100:
            continue
        tier = snap(side)
        # Ranked the way the engine's sort picks within a tier, so the size shown
        # is the size of what gets downloaded.
        rank = (short_side(f) or 0, f.get("fps") or 0, _codec_rank(f, container), f.get("tbr") or 0)
        cur = groups.get(tier)
        if cur is None or rank > cur["rank"]:
            muxed = f.get("acodec") not in (None, "none")
            vsize = _size(f, duration)
            size = None
            if vsize:
                size = vsize if muxed else (vsize + audio_size if audio_size else None)
            groups[tier] = {
                "rank": rank,
                # The engine asks for "res <= value * 1.08", which takes in every
                # size that snap() puts in this tier.
                "value": str(tier),
                "max_side": max(side, (cur or {}).get("max_side", 0)),
                "label": quality_label(tier),
                "size": size,
                "fps": int(f["fps"]) if f.get("fps") else None,
                "hdr": (f.get("dynamic_range") or "SDR") != "SDR",
            }
        else:
            cur["max_side"] = max(cur["max_side"], side)

    qualities = []
    for tier in sorted(groups, reverse=True):
        g = groups[tier]
        qualities.append({k: g[k] for k in ("value", "label", "size", "fps", "hdr")} | {"tier": tier})

    has_video = bool(qualities) or any(_is_video(f) for f in formats)
    has_audio = bool(audio_only) or any(f.get("acodec") not in (None, "none") for f in formats)
    if not formats and info.get("url"):
        has_video = has_audio = True
    return {"qualities": qualities, "audio_size": audio_size,
            "has_video": has_video, "has_audio": has_audio}


def pick_thumbnail(info: dict) -> str:
    """A small 16:9 thumbnail when the site offers one (fast to load in a list),
    else whatever yt-dlp picked."""
    best = None
    for t in info.get("thumbnails") or []:
        url, w, h = t.get("url"), t.get("width"), t.get("height")
        if not url or not w or not h:
            continue
        if url.endswith(".webp") and best:
            continue
        ratio = w / h
        if 1.6 <= ratio <= 1.9 and w >= 300:
            if best is None or w < best[0]:
                best = (w, url)
    if best:
        return best[1]
    thumb = info.get("thumbnail") or ""
    if not thumb:
        thumbs = [t.get("url") for t in info.get("thumbnails") or [] if t.get("url")]
        thumb = thumbs[-1] if thumbs else ""
    return thumb


def describe(info: dict, url: str, container: str = "mp4") -> dict[str, Any]:
    """Summarise an extracted info dict for the UI."""
    kind = "playlist" if info.get("_type") in ("playlist", "multi_video") else "video"
    out: dict[str, Any] = {
        "ok": True,
        "kind": kind,
        "url": info.get("webpage_url") or info.get("original_url") or url,
        "id": info.get("id") or "",
        "title": info.get("title") or info.get("id") or url,
        "uploader": info.get("uploader") or info.get("channel") or info.get("uploader_id") or "",
        "duration": info.get("duration"),
        "site": site_name(info),
        "is_live": bool(info.get("is_live")),
        "thumbnail": pick_thumbnail(info),
        "playlist_hint": False,
    }
    if kind == "playlist":
        entries = [e for e in (info.get("entries") or []) if e]
        out["count"] = info.get("playlist_count") or len(entries)
        out["entries"] = [
            (e.get("title") or e.get("id") or "") for e in entries[:4]
        ]
        if not out["thumbnail"] and entries:
            out["thumbnail"] = pick_thumbnail(entries[0])
        out.update({"qualities": [], "audio_size": None, "has_video": True, "has_audio": True})
    else:
        out.update(curate(info, container))
        out["playlist_hint"] = has_list_param(url)
    return out
