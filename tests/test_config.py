import json
from pathlib import Path

from tarkov_helper.config import REGISTRY_SUBKEYS, Settings, detect_log_root, load_settings, save_settings


def test_roundtrip(tmp_path):
    p = tmp_path / "sub" / "settings.json"
    s = Settings(log_root="X:/logs", route_length=7, wipe_date="2026-01-01")
    save_settings(s, p)
    assert load_settings(p) == s


def test_missing_and_unknown_keys(tmp_path):
    p = tmp_path / "s.json"
    assert load_settings(p) == Settings()
    p.write_text(json.dumps({"route_length": 3, "bogus": 1}), encoding="utf-8")
    s = load_settings(p)
    assert s.route_length == 3 and s.wipe_date == "2025-11-15" and s.game_mode == "regular"
    p.write_text("not json", encoding="utf-8")
    assert load_settings(p) == Settings()


def test_detect_log_root_order_and_layouts(tmp_path):
    a = tmp_path / "a"
    (a / "Logs").mkdir(parents=True)
    b = tmp_path / "b"
    (b / "build" / "Logs").mkdir(parents=True)

    def reader_for(mapping):
        return lambda key: mapping.get(key)

    assert detect_log_root(reader_for({REGISTRY_SUBKEYS[0]: str(a)})) == a / "Logs"
    assert detect_log_root(reader_for({REGISTRY_SUBKEYS[1]: str(b)})) == b / "build" / "Logs"
    assert detect_log_root(reader_for({REGISTRY_SUBKEYS[2]: str(b)})) == b / "build" / "Logs"
    # first key points at a dir without Logs -> falls through
    assert detect_log_root(reader_for({REGISTRY_SUBKEYS[0]: str(tmp_path / "nope"), REGISTRY_SUBKEYS[3]: str(a)})) == a / "Logs"
    assert detect_log_root(reader_for({})) is None
    assert "Steam App 3932890" in REGISTRY_SUBKEYS[2]
