import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")  # offscreen has no fonts otherwise

import pytest

from tarkov_helper.ui.hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, parse_hotkey


def test_parse_basic():
    assert parse_hotkey("Ctrl+Shift+H") == (MOD_CONTROL | MOD_SHIFT, ord("H"))
    assert parse_hotkey("alt+f5") == (MOD_ALT, 0x74)
    assert parse_hotkey("Ctrl+Alt+7") == (MOD_CONTROL | MOD_ALT, ord("7"))
    assert parse_hotkey("Win+F12") == (MOD_WIN, 0x7B)
    assert parse_hotkey("Ctrl + Space") == (MOD_CONTROL, 0x20)


@pytest.mark.parametrize("bad", ["", "H", "Ctrl+", "Foo+H", "Ctrl+Shift+Banana", "Ctrl+F99"])
def test_parse_bad(bad):
    with pytest.raises(ValueError):
        parse_hotkey(bad)


def test_register_failure_reports_not_crashes():
    from PySide6.QtWidgets import QApplication
    from tarkov_helper.ui.hotkeys import GlobalHotkeys
    QApplication.instance() or QApplication([])
    hk = GlobalHotkeys()
    fails = []
    hk.registration_failed.connect(lambda *a: fails.append(a))
    assert hk.register("x", "nonsense") is False
    assert fails
    hk._ids[1] = "toggle_raid_card"
    got = []
    hk.triggered.connect(got.append)
    hk._dispatch(1)
    assert got == ["toggle_raid_card"]
