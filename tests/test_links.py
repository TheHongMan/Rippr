import pytest

from rippr.links import clean_url, extract_url


@pytest.mark.parametrize("text, expected", [
    ("https://youtu.be/abc123", "https://youtu.be/abc123"),
    ("check this out https://youtu.be/abc123 lol", "https://youtu.be/abc123"),
    ("<https://www.youtube.com/watch?v=abc>", "https://www.youtube.com/watch?v=abc"),
    ('"https://vimeo.com/76979871".', "https://vimeo.com/76979871"),
    ("(see https://example.com/a)", "https://example.com/a"),
    ("https://en.wikipedia.org/wiki/Foo_(bar)", "https://en.wikipedia.org/wiki/Foo_(bar)"),
    ("youtube.com/watch?v=abc", "https://youtube.com/watch?v=abc"),
    ("www.tiktok.com/@user/video/1", "https://www.tiktok.com/@user/video/1"),
    ("  https://x.com/a/status/1?s=20  ", "https://x.com/a/status/1?s=20"),
])
def test_extract_url_finds_the_link(text, expected):
    assert extract_url(text) == expected


@pytest.mark.parametrize("text", ["", "   ", "hello world", "not a link.", None, 42, "ftp://example.com/file", "file:///C:/x"])
def test_extract_url_rejects_non_links(text):
    assert extract_url(text) is None


def test_clean_url_accepts_web_links():
    assert clean_url("go https://www.youtube.com/watch?v=jNQXAC9IVRw now") == "https://www.youtube.com/watch?v=jNQXAC9IVRw"


@pytest.mark.parametrize("text", ["", "nothing here", "javascript:alert(1)", "https://" + "a" * 5000])
def test_clean_url_raises_for_anything_else(text):
    with pytest.raises(ValueError):
        clean_url(text)
