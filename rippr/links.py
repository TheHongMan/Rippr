"""Pull a usable link out of whatever the user pasted or dropped.

People paste "check this out https://youtu.be/abc", links wrapped in <angle
brackets> or quotes, or a bare "youtube.com/watch?v=..." without a scheme.
Only http(s) links ever reach yt-dlp.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

_URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.I)
_BARE_RE = re.compile(r"^(?:www\.)?[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9-]+)+(?:/\S*)?$", re.I)
_TRAILING = ".,;:!?'\"]}>"


def extract_url(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    text = text.strip()[:8192]
    if not text:
        return None
    m = _URL_RE.search(text)
    if m:
        url = m.group(0).rstrip(_TRAILING)
        # "(see https://example.com/a)" should not keep the closing bracket.
        while url.endswith(")") and url.count("(") < url.count(")"):
            url = url[:-1]
        return url or None
    first = text.split()[0]
    if _BARE_RE.match(first) and "." in first.split("/")[0]:
        return "https://" + first.rstrip(_TRAILING)
    return None


def clean_url(text: object) -> str:
    """Return a normalised http(s) URL or raise ValueError."""
    url = extract_url(text)
    if not url or len(url) > 4096:
        raise ValueError("not a link")
    try:
        parsed = urlparse(url)
    except ValueError as ex:
        raise ValueError("not a link") from ex
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("not a web link")
    return url
