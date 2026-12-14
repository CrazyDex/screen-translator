import json

from screen_translator import config, paths


def test_defaults_roundtrip():
    s = config.Settings()
    config.save(s)
    s2 = config.load()
    assert s2 == s


def test_bad_values_are_clamped():
    p = paths.settings_file()
    p.write_text(json.dumps({"mode": "weird", "interval_ms": 5, "font_scale": "x", "region": [1, 2, 3],
                             "glossaries": {"battle_brothers": False}, "unknown": 1}), "utf-8")
    s = config.load()
    assert s.mode == "auto" and s.interval_ms == 300 and s.font_scale == 1.0 and s.region is None
    assert s.glossaries == {"general": True, "battle_brothers": False}


def test_broken_file_falls_back_to_defaults():
    p = paths.settings_file()
    p.write_text("{не json", "utf-8")
    assert config.load() == config.Settings()
    assert p.with_suffix(".bad").exists()
