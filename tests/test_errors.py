import pytest

from rippr import errors


@pytest.mark.parametrize("message, code", [
    ("ERROR: [youtube] x: Sign in to confirm you’re not a bot. Use --cookies-from-browser", "bot"),
    ("ERROR: [youtube] x: Sign in to confirm your age. This video may be inappropriate", "age"),
    ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", "private"),
    ("ERROR: [instagram] x: Requested content is not available, rate-limit reached or login required", "login"),
    ("ERROR: [youtube] x: Video unavailable. This video has been removed by the uploader", "unavailable"),
    ("ERROR: [generic] Unable to download webpage: HTTP Error 404: Not Found", "unavailable"),
    ("ERROR: [youtube] x: The uploader has not made this video available in your country", "geo"),
    ("ERROR: Unable to download video: HTTP Error 429: Too Many Requests", "rate"),
    ("ERROR: You have requested merging of multiple formats but ffmpeg is not installed", "ffmpeg"),
    ("ERROR: unable to write data: [Errno 28] No space left on device", "disk"),
    ("ERROR: [download] Got error: HTTP Error 403: Forbidden", "forbidden"),
    ("ERROR: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>", "network"),
    ("ERROR: Unsupported URL: https://example.com/", "unsupported"),
    ("ERROR: [youtube] x: This live event will begin in 3 hours", "live"),
    ("something nobody has seen before", "unknown"),
])
def test_classify(message, code):
    assert errors.classify(message) == code


def test_friendly_has_title_hint_and_keeps_the_detail():
    fe = errors.friendly("ERROR: [youtube] abc: Video unavailable. This video is private")
    d = fe.to_dict()
    assert d["title"] and d["hint"]
    assert "Video unavailable" in d["detail"]
    assert set(d) >= {"code", "title", "hint", "action", "detail"}


def test_missing_page_reads_differently_from_a_removed_video():
    page = errors.friendly("ERROR: [generic] Unable to download webpage: HTTP Error 404: Not Found")
    video = errors.friendly("ERROR: [youtube] abc: Video unavailable. This video has been removed by the uploader")
    assert page.code == video.code == "unavailable"
    assert page.title != video.title
    assert "Nothing found" in page.title


def test_sign_in_hint_names_the_site_and_the_browser():
    fe = errors.friendly("login required", site="Instagram")
    assert "Instagram" in fe.hint
    fe = errors.friendly("login required", site="Instagram", used_cookies="firefox")
    assert "Firefox" in fe.hint


def test_postprocess_failure_without_ffmpeg_points_to_ffmpeg():
    fe = errors.friendly("ERROR: Postprocessing: Conversion failed!", ffmpeg_missing=True)
    assert fe.code == "ffmpeg"
    assert fe.action == "install_ffmpeg"
