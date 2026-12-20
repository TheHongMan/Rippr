"""Turn yt-dlp's errors into something a person can act on.

yt-dlp reports failures as long, CLI-flavoured strings ("Use --cookies-from-browser
or --cookies for the authentication..."). The UI needs a short title that says what
happened, a hint that says what to do, and optionally an action the app can take.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

# Ordered: the first matching rule wins, so specific patterns come before broad ones.
_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("bot", ("confirm you’re not a bot", "confirm you're not a bot", "confirm you are not a bot")),
    ("age", ("confirm your age", "age-restricted", "age restricted", "inappropriate for some users")),
    ("private", ("private video", "this video is private", "this account is private")),
    ("drm", ("drm protected", "protected by drm", "this video is drm", " drm ")),
    ("live", ("is live", "live event will begin", "premieres in", "this live event",
              "is currently live", "live stream recording is not available")),
    ("geo", ("available in your country", "geo restricted", "geo-restricted",
             "blocked it in your country", "from your location", "not available from your location")),
    # Instagram says "rate-limit reached or login required" when it wants a
    # sign-in; that is caught by the login rule, so match only real throttling.
    ("rate", ("http error 429", "too many requests", "rate limited", "ratelimit exceeded")),
    ("login", ("login required", "requires login", "log in to", "sign in to view", "login to view",
               "logged-in", "authentication", "--cookies", "registered users", "members-only",
               "join this channel", "subscriber-only", "only available to", "you need to log in",
               "this content isn't available", "requested content is not available")),
    ("unavailable", ("video unavailable", "video is unavailable", "is unavailable", "has been removed",
                     "no longer available", "does not exist",
                     "http error 404", "account associated with this video has been terminated",
                     "this video is not available", "content is not available",
                     "post may have been deleted", "this tweet is unavailable", "page not found")),
    ("ffmpeg", ("ffmpeg not found", "ffprobe and ffmpeg not found", "ffmpeg is not installed",
                "ffprobe not found", "merging of multiple formats but ffmpeg")),
    ("disk", ("no space left", "errno 28", "winerror 112", "permission denied", "errno 13",
              "access is denied", "winerror 5]", "read-only file system", "winerror 206",
              "path too long", "filename too long", "cannot find the path", "winerror 3]")),
    ("forbidden", ("http error 403", "forbidden")),
    ("network", ("timed out", "getaddrinfo failed", "failed to resolve", "connection reset",
                 "connection refused", "network is unreachable", "name resolution",
                 "unable to download webpage", "eof occurred", "remote end closed",
                 "http error 5", "incompleteread", "urlopen error", "connection aborted",
                 "ssl:", "certificate verify failed", "max retries exceeded")),
    ("extract", ("unable to extract", "unable to download json metadata", "failed to parse json",
                 "nsig extraction failed", "signature extraction failed",
                 "failed to extract any player response", "universal data for rehydration",
                 "unable to extract uploader", "no video formats found", "requested format is not available")),
    ("unsupported", ("unsupported url", "is not a valid url", "no suitable infoextractor")),
    ("postprocess", ("postprocessing:", "conversion failed", "error opening output", "invalid data found")),
]

_COPY: dict[str, tuple[str, str, str | None]] = {
    # code: (title, hint, action)
    "bot": ("YouTube wants a sign-in first",
            "Sign in to YouTube in Firefox, then retry. Rippr uses that sign-in.", "retry"),
    "age": ("This video is age-restricted",
            "Sign in to the site in Firefox with an adult account, then retry.", "retry"),
    "private": ("This video is private",
                "Only people the owner shared it with can watch it. If that's you, sign in "
                "to the site in Firefox and retry.", "retry"),
    "drm": ("This video is copy-protected",
            "The site encrypts it with DRM, so it can't be saved.", None),
    "live": ("This is a live stream",
             "Rippr can save it after the stream ends.", None),
    "geo": ("Blocked in your region",
            "The site doesn't offer this video where you are.", None),
    "rate": ("The site is slowing down downloads",
             "Wait a few minutes, then retry.", "retry"),
    "login": ("This needs a sign-in",
              "Sign in to the site in Firefox, then retry. Rippr borrows that sign-in.", "retry"),
    "unavailable": ("This video isn't available",
                    "It may have been deleted or made private.", None),
    "ffmpeg": ("FFmpeg is needed for this",
               "Install FFmpeg to merge HD video with its sound and to convert audio.", "install_ffmpeg"),
    "disk": ("Couldn't save the file",
             "Choose another folder, or free up some space, then retry.", "choose_folder"),
    "forbidden": ("The site refused the download",
                  "This often clears up after a download-engine update. Retry in a moment.", "update_engine"),
    "network": ("Couldn't reach the site",
                "Check your internet connection, then retry.", "retry"),
    "extract": ("This site changed how it works",
                "An update to the download engine usually fixes this.", "update_engine"),
    "unsupported": ("Rippr can't read this link",
                    "Check that it opens a video or playlist page, not a search or a home feed.", None),
    "postprocess": ("Couldn't finish converting the file",
                    "Try a different format, or open the log for details.", "retry"),
    "unknown": ("Download failed", "", "retry"),
}

_NOISE = [
    re.compile(r"^\s*ERROR:\s*", re.I),
    re.compile(r"^\s*\[[\w:.\- ]+\]\s*(?:[\w\-]+:\s+)?"),
    re.compile(r";?\s*please report this issue on.*$", re.I | re.S),
    re.compile(r"\s*Use --cookies-from-browser or --cookies.*$", re.I | re.S),
    re.compile(r"\s*Confirm you are on the latest version.*$", re.I | re.S),
    re.compile(r"\s*\(caused by .*$", re.I | re.S),
    re.compile(r"\s*See\s+https?://\S+.*$", re.I | re.S),
]


def clean_message(message: str) -> str:
    text = str(message or "").strip()
    # yt-dlp sometimes nests "ERROR: [site] id: ..." more than once.
    for _ in range(3):
        before = text
        for rx in _NOISE:
            text = rx.sub("", text, count=1).strip()
        if text == before:
            break
    text = text.splitlines()[0].strip() if text else ""
    if len(text) > 180:
        text = text[:177].rstrip() + "…"
    return text


@dataclass
class FriendlyError:
    code: str
    title: str
    hint: str
    action: str | None
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


def classify(message: str) -> str:
    text = f" {str(message or '').lower()} "
    for code, needles in _RULES:
        if any(n in text for n in needles):
            return code
    return "unknown"


def friendly(message: str, *, site: str = "", used_cookies: str | None = None,
             ffmpeg_missing: bool = False) -> FriendlyError:
    code = classify(message)
    if code == "postprocess" and ffmpeg_missing:
        code = "ffmpeg"
    title, hint, action = _COPY.get(code, _COPY["unknown"])
    detail = clean_message(message)

    if code in ("login", "bot", "age", "private") and site:
        hint = hint.replace("the site", site)
    if code in ("login", "bot", "age", "private") and used_cookies:
        browser = used_cookies.capitalize()
        hint = (f"Your {browser} sign-in didn't have access. Check that it plays in "
                f"{browser}, then retry.")
    if code == "unavailable" and "unable to download webpage" in message.lower() and "404" in message:
        # The page itself is missing, which isn't always a video that was taken down.
        title = "Nothing found at this link"
        hint = "The page may have moved or been deleted. Check that the link is complete."
    if code == "unknown":
        hint = detail or "Open the log for details."
    return FriendlyError(code=code, title=title, hint=hint, action=action, detail=detail)
