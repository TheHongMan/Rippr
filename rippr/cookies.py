"""Borrow the user's browser sign-in for sites that refuse anonymous downloads.

Instagram, X and Facebook need a logged-in session; YouTube sometimes asks for
one ("confirm you're not a bot"). yt-dlp can read cookies straight from a
browser profile. On Windows, Chrome and Edge seal their cookie stores with
App-Bound Encryption that third-party apps cannot decrypt (yt-dlp issue
#10927), so Firefox is tried first and is usually the one that works.
"""

from __future__ import annotations

import threading
import time
from urllib.parse import urlparse

# Sites that are pointless to try without a sign-in.
ALWAYS_SIGNED_IN = {
    "instagram.com", "x.com", "twitter.com", "facebook.com", "fb.watch",
    "threads.net", "threads.com",
}

AUTO_ORDER = ("firefox", "chrome", "edge", "brave", "opera", "vivaldi", "chromium")

_CACHE_TTL = 600  # seconds; a fresh sign-in is picked up within ten minutes
_cache: dict[tuple[str, str], tuple[float, str | None]] = {}
_lock = threading.Lock()


class _Quiet:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def host_of(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _registrable(host: str) -> str:
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def needs_sign_in(url: str) -> bool:
    host = host_of(url)
    return any(host == d or host.endswith("." + d) for d in ALWAYS_SIGNED_IN)


def _browser_has_cookies(browser: str, domain: str) -> bool:
    from yt_dlp.cookies import extract_cookies_from_browser
    jar = extract_cookies_from_browser(browser, logger=_Quiet())
    domain = domain.lstrip(".")
    for cookie in jar:
        cd = (cookie.domain or "").lstrip(".")
        if cd == domain or cd.endswith("." + domain):
            return True
    return False


def browser_for(url: str, preference: str = "auto") -> str | None:
    """Name of a browser whose cookie store opens and holds cookies for `url`'s
    site, or None. `preference` is the user's setting: 'auto', 'off', or a browser."""
    if preference == "off":
        return None
    domain = _registrable(host_of(url))
    if not domain:
        return None
    key = (preference, domain)
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < _CACHE_TTL:
            return hit[1]

    candidates = AUTO_ORDER if preference == "auto" else (preference,)
    found = None
    for name in candidates:
        try:
            if _browser_has_cookies(name, domain):
                found = name
                break
        except Exception:
            continue
    with _lock:
        _cache[key] = (now, found)
    return found


def forget() -> None:
    with _lock:
        _cache.clear()
