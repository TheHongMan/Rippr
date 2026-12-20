import json

from rippr.settings import History, Settings, _validate


def test_defaults_and_bad_values_ignored(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"mode": "audio", "quality": "banana", "concurrency": 99, "theme": "light"}))
    s = Settings(path)
    assert s.get("mode") == "audio"
    assert s.get("theme") == "light"
    assert s.get("quality") != "banana"
    assert 1 <= s.get("concurrency") <= 4


def test_update_validates_saves_and_tracks_recent_folders(tmp_path):
    path = tmp_path / "settings.json"
    s = Settings(path)
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    s.update({"folder": a})
    out = s.update({"folder": b, "quality": "720", "mode": "nonsense"})
    assert out["folder"] == b
    assert out["recent_folders"][:2] == [b, a]
    assert out["quality"] == "720"
    assert out["mode"] in ("video", "audio")
    assert json.loads(path.read_text())["folder"] == b


def test_recent_folders_capped_and_unique(tmp_path):
    s = Settings(tmp_path / "settings.json")
    for i in range(10):
        s.update({"folder": str(tmp_path / f"f{i % 7}")})
    recents = s.get("recent_folders")
    assert len(recents) <= 6
    assert len(set(recents)) == len(recents)


def test_validators():
    assert _validate("quality", "best") == (True, "best")
    assert _validate("quality", "1080") == (True, "1080")
    assert _validate("quality", "99")[0] is False
    assert _validate("subtitle_lang", "pt-BR") == (True, "pt-br")
    assert _validate("subtitle_lang", "../etc")[0] is False
    assert _validate("window", {"width": "980", "height": 720, "x": -5, "y": 10})[1]["width"] == 980
    assert _validate("folder", "a\x00b")[0] is False
    assert _validate("no_such_key", 1)[0] is False


def test_corrupt_files_fall_back_to_defaults(tmp_path):
    bad = tmp_path / "settings.json"
    bad.write_text("{not json")
    assert Settings(bad).get("mode") in ("video", "audio")
    hist = tmp_path / "history.json"
    hist.write_text("[1, 2, {\"no\": \"id\"}]")
    assert History(hist).items() == []


def test_history_newest_first_and_remove(tmp_path):
    h = History(tmp_path / "history.json")
    h.put({"id": "a", "title": "A"})
    h.put({"id": "b", "title": "B"})
    h.put({"id": "a", "title": "A2"})
    assert [i["id"] for i in h.items()] == ["a", "b"]
    assert h.items()[0]["title"] == "A2"
    h.remove({"a"})
    assert [i["id"] for i in History(tmp_path / "history.json").items()] == ["b"]
