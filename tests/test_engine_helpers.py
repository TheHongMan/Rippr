import os
import time

from rippr import engine


def test_pick_subtitle_prefers_the_uploaders_track():
    normal = {"en-GB": [{}], "fr": [{}]}
    auto = {"en": [{}], "en-orig": [{}]}
    assert engine.pick_subtitle("en", normal, auto) == ("en-GB", "normal")
    assert engine.pick_subtitle("fr", normal, auto) == ("fr", "normal")
    assert engine.pick_subtitle("en", {}, auto) == ("en", "auto")
    assert engine.pick_subtitle("en", {}, {"en-orig": [{}]}) == ("en-orig", "auto")
    assert engine.pick_subtitle("de", normal, auto) == (None, None)


def test_partial_file_detection():
    for name in ["Title.mp4.part", "Title.f137.mp4", "Title.f251-9.webm", "Title.temp.mp4",
                 "Title.mp4.ytdl", "Title.mp4.part-Frag12", "x.tmp"]:
        assert engine._looks_partial(name), name
    for name in ["Title.mp4", "Title.mp3", "Title.en.vtt", "Title.webp", "f1.mp4", "Title (2).mkv"]:
        assert not engine._looks_partial(name), name


def test_delete_partials_spares_the_users_files(tmp_path):
    base = str(tmp_path / "Clip")
    keep_final = tmp_path / "Clip.mp4"           # the user's existing file
    partial = tmp_path / "Clip.f137.mp4.part"    # from an earlier, interrupted run
    stream = tmp_path / "Clip.f251.webm"         # a finished stream, never merged
    sub = tmp_path / "Clip.en.vtt"               # written by this run
    old_sub = tmp_path / "Clip.fr.vtt"           # older than this run
    for p in (keep_final, partial, stream, sub, old_sub):
        p.write_text("x")
    long_ago = time.time() - 3600
    os.utime(old_sub, (long_ago, long_ago))
    os.utime(partial, (long_ago, long_ago))
    os.utime(stream, (long_ago, long_ago))
    started = time.time() - 60

    engine.DownloadManager._delete_partials({base}, {engine._norm(str(keep_final))}, since=started)

    assert keep_final.exists()
    assert old_sub.exists()
    assert not partial.exists()
    assert not stream.exists()
    assert not sub.exists()


def test_delete_partials_without_since_only_removes_partials(tmp_path):
    base = str(tmp_path / "Clip")
    final = tmp_path / "Clip.mp4"
    part = tmp_path / "Clip.mp4.part"
    final.write_text("x")
    part.write_text("x")
    engine.DownloadManager._delete_partials({base}, set(), since=None)
    assert final.exists() and not part.exists()


def test_lang_names():
    assert engine.lang_name("en") == "English"
    assert engine.lang_name("pt-BR") in ("Portuguese", "Portuguese (Brazil)")
    assert engine.lang_name("xx") == "XX"
