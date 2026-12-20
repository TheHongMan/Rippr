from rippr import formats


def fmt(fid, w, h, vcodec="avc1.640028", acodec="none", fps=30, tbr=1000, ext="mp4", size=None):
    return {"format_id": fid, "width": w, "height": h, "vcodec": vcodec, "acodec": acodec,
            "fps": fps, "tbr": tbr, "ext": ext, "filesize": size}


def audio(fid, acodec="mp4a.40.2", abr=128, size=None):
    return {"format_id": fid, "vcodec": "none", "acodec": acodec, "abr": abr, "ext": "m4a", "filesize": size}


def test_snap_and_labels():
    assert formats.snap(1080) == 1080
    assert formats.snap(1088) == 1080        # within 8%
    assert formats.snap(1036) == 1080        # 1920x1036 letterboxed: still "1080p"
    assert formats.snap(900) == 900          # no tier nearby: keep the real size
    assert formats.quality_label(2160) == "4K"
    assert formats.quality_label(4320) == "8K"
    assert formats.quality_label(720) == "720p"


def test_short_side_uses_the_smaller_dimension():
    assert formats.short_side({"width": 1080, "height": 1920}) == 1080  # portrait
    assert formats.short_side({"height": 720}) == 720
    assert formats.short_side({}) is None


def test_curate_groups_by_tier_and_values_are_tiers():
    info = {"duration": 100, "formats": [
        fmt("137", 1920, 1080, size=50_000_000),
        fmt("248", 1920, 1080, vcodec="vp9", ext="webm", size=40_000_000),
        fmt("136", 1280, 720, size=20_000_000),
        fmt("399", 1920, 1036, vcodec="av01", size=30_000_000),   # letterboxed, same tier
        fmt("160", 256, 144),
        audio("140", size=1_000_000),
    ]}
    out = formats.curate(info, "mp4")
    tiers = [q["tier"] for q in out["qualities"]]
    assert tiers == [1080, 720, 144]
    assert all(q["value"] == str(q["tier"]) for q in out["qualities"])
    top = out["qualities"][0]
    assert top["label"] == "1080p"
    assert top["size"] == 50_000_000 + 1_000_000  # avc1 wins for mp4, plus the audio
    assert out["has_video"] and out["has_audio"]


def test_curate_audio_only_site():
    out = formats.curate({"formats": [audio("hls_mp3", acodec="mp3")]}, "mp4")
    assert out["qualities"] == []
    assert out["has_audio"] and not out["has_video"]


def test_list_param_detection():
    assert formats.has_list_param("https://www.youtube.com/watch?v=abc&list=PL123")
    assert not formats.has_list_param("https://www.youtube.com/watch?v=abc")


def test_widescreen_and_portrait_tiers_match_site_labels():
    side = lambda w, h: formats.snap(formats.frame_side({"width": w, "height": h}))
    assert side(2048, 858) == 1080   # YouTube calls these 1080p / 480p too
    assert side(854, 358) == 480
    assert side(1080, 1920) == 1080  # portrait
    assert side(640, 480) == 480     # 4:3


def test_curate_widescreen_film():
    info = {"duration": 100, "formats": [
        fmt("271", 2048, 858, vcodec="vp9"), fmt("137", 1920, 804), fmt("136", 1280, 536),
        fmt("135", 854, 358), fmt("133", 426, 178)]}
    assert [q["label"] for q in formats.curate(info)["qualities"]] == ["1080p", "720p", "480p", "240p"]


def test_video_format_caps_the_long_side():
    spec, sort = formats.video_format("1080", "mp4", True)
    assert sort[:2] == ["res:1166", "fps"] and "vcodec:h264" in sort
    assert spec == "bv*[width<=?2073][height<=?2073]+ba/b[width<=?2073][height<=?2073]/bv*+ba/b/b*"
    assert formats.video_format("best", "mkv", False) == ("b/b*", ["res", "fps"])


def test_real_selector_keeps_a_wider_film_out_of_a_lower_tier():
    import yt_dlp
    spec, sort = formats.video_format("1080", "mp4", True)
    fs = [dict(fmt(i, w, h), url=f"https://example.com/{i}", protocol="https")
          for i, w, h in (("400", 2560, 1072), ("271", 2048, 858), ("137", 1920, 804), ("136", 1280, 536))]
    fs.append(dict(audio("140"), url="https://example.com/a", protocol="https"))
    with yt_dlp.YoutubeDL({"quiet": True, "format_sort": sort}) as ydl:
        info = {"id": "x", "formats": fs, "_format_sort_fields": sort}
        ydl.sort_formats(info)
        chosen = list(ydl.build_format_selector(spec)(
            {"formats": info["formats"], "has_merged_format": False, "incomplete_formats": False}))
    assert chosen and chosen[0]["requested_formats"][0]["format_id"] == "271"
