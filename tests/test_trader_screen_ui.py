"""Traders-screen confirm dialog, apply, and the three input sources (offscreen, no real capture)."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

import numpy as np
import pytest
from PySide6.QtGui import QColor, QGuiApplication, QImage
from PySide6.QtWidgets import QApplication

from tarkov_helper.models import Profile
from tarkov_helper.tracking.trader_screen import TraderRead, TraderScreenRead
from tarkov_helper.ui.ocr_dialogs import TradersScreenDialog, apply_traders_read, qimage_to_array
from tests.trader_screen_draw import draw_traders_screen
from tests.ui_fakes import make_state

ART = Path(__file__).parent / "_artifacts"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def canned_read() -> TraderScreenRead:
    r = TraderScreenRead(level=23, roubles=1_234_567, dollars=1250, euros=300,
                         confidence={"level": 0.9, "roubles": 0.8, "dollars": 0.85, "euros": 0.3},
                         boxes={"level": (40, 20, 200, 52), "roubles": (1000, 20, 1200, 52),
                                "dollars": (1300, 20, 1420, 52), "euros": (1600, 20, 1690, 52)},
                         image_size=(1920, 1080), warnings=["Peacekeeper not found on the screen."])
    r.traders = {
        "prapor": TraderRead(ll=3, unlocked=True, standing=0.45, confidence=1, ll_confidence=0.9,
                             unlocked_confidence=0.9, box=(80, 175, 240, 209), boxes={"ll": (80, 230, 110, 264)}),
        "therapist": TraderRead(ll=2, unlocked=True, ll_confidence=0.2, unlocked_confidence=0.2,
                                confidence=1, box=(450, 175, 610, 209)),
        "jaeger": TraderRead(unlocked=False, unlocked_confidence=0.8, confidence=1, box=(820, 610, 980, 644),
                             boxes={"unlocked": (820, 672, 920, 706)}),
        "skier": TraderRead(confidence=1, box=(1190, 175, 1300, 209)),
    }
    return r


def test_dialog_rows_default_ticks_and_result(app):
    profile = Profile(level=20, roubles=5, trader_levels={"prapor": 2})
    d = TradersScreenDialog(canned_read(), profile, draw_traders_screen())
    # level, roubles, dollars, euros + 10 traders
    assert d.table.rowCount() == 14
    labels = [d.table.item(r, 0).text() for r in range(d.table.rowCount())]
    assert labels[:4] == ["Level", "Roubles", "Dollars", "Euros"]
    assert "Peacekeeper (not found)" in labels and "Prapor" in labels
    ticks = {k: c.isChecked() for k, c in d.checks.items()}
    assert ticks["level"] and ticks["roubles"] and ticks["dollars"]
    assert not ticks["euros"]                       # confidence 0.3 -> unticked
    assert ticks["ll:prapor"] and not ticks["ll:therapist"]
    assert ticks["lock:jaeger"] and not ticks["lock:skier"] and not ticks["ll:skier"]
    assert d.table.item(1, 3).text() == "5"          # saved roubles shown
    assert d.table.item(4, 3).text() == "2"          # saved prapor LL
    d.spins["level"].setValue(24)                    # user fixes a value
    d.checks["euros"].setChecked(True)
    out = d.result_values()
    assert out["level"] == 24 and out["roubles"] == 1_234_567 and out["dollars"] == 1250 and out["euros"] == 300
    assert out["trader_levels"] == {"prapor": 3}
    assert out["locked"] == {"jaeger": True, "prapor": False}   # prapor inferred unlocked from its badge


def test_dialog_screenshots(app):
    ART.mkdir(exist_ok=True)
    img = draw_traders_screen()
    d = TradersScreenDialog(canned_read(), Profile(level=20), img)
    d.show()
    app.processEvents()
    assert d.grab().save(str(ART / "traders_dialog.png"))
    assert d.thumb.pixmap() is not None and d.thumb.pixmap().width() == 520


def test_apply_updates_profile_and_replans(app, snapshot):
    st = make_state(snapshot)
    replans = []
    st.route_changed.connect(lambda: replans.append(1))
    apply_traders_read(st, {"level": 30, "roubles": 9, "trader_levels": {"prapor": 3},
                            "locked": {"jaeger": True, "ref": True}})
    p = st.profile
    assert p.level == 30 and p.roubles == 9 and p.trader_levels["prapor"] == 3
    assert p.locked_traders == {"jaeger", "ref"} and p.dollars == 0
    apply_traders_read(st, {"locked": {"ref": False}})
    assert st.profile.locked_traders == {"jaeger"}
    apply_traders_read(st, {"trader_levels": {}, "locked": {}})        # no-op
    # persisted
    assert st.db.load_profile().locked_traders == {"jaeger"}


def test_profile_roundtrip_with_and_without_locked_traders():
    p = Profile(level=5, locked_traders={"ref"})
    assert Profile.from_dict(p.to_dict()).locked_traders == {"ref"}
    old = p.to_dict()
    del old["locked_traders"]
    assert Profile.from_dict(old).locked_traders == set()


def test_qimage_to_array_is_bgr(app):
    q = QImage(4, 3, QImage.Format.Format_RGB32)
    q.fill(QColor(255, 0, 0))                                    # red
    arr = qimage_to_array(q)
    assert arr.shape == (3, 4, 3) and tuple(arr[0, 0]) == (0, 0, 255)


# ---- services: the three sources -------------------------------------------
@pytest.fixture
def services(tmp_path, snapshot, monkeypatch):
    from tarkov_helper.config import Settings, save_settings
    from tarkov_helper.data.db import Database
    db_path = tmp_path / "t.db"
    db = Database(db_path)
    db.save_snapshot(snapshot)
    db.close()
    settings_path = tmp_path / "settings.json"
    save_settings(Settings(), settings_path)
    from tarkov_helper.ui.app import build_gui
    from tarkov_helper.ui.integration import wire
    ctx = build_gui(str(db_path), str(settings_path), register_hotkeys=False, with_tray=False)
    svc = wire(ctx, start=False)
    import tarkov_helper.tracking.trader_screen as ts
    import tarkov_helper.ui.ocr_dialogs as dialogs
    seen = {}

    def fake_read(image, engine=None):
        seen["shape"] = np.asarray(image).shape
        return canned_read()
    monkeypatch.setattr(ts, "read_traders_screen", fake_read)
    monkeypatch.setattr(dialogs.TradersScreenDialog, "exec", lambda self: 1)
    yield svc, ctx, seen
    ctx.card.hide()
    ctx.window.close_to_tray = False
    ctx.window.close()
    ctx.state.db.close()


def test_hotkey_and_screen_source_use_game_screen_grab(app, services):
    svc, ctx, seen = services
    grabs = []
    svc._grab = lambda region=None: grabs.append(region) or draw_traders_screen(size=(640, 360))
    ctx.state.request("ocr_profile")                      # Ctrl+Shift+P path
    assert grabs == [None]                                # None = the game screen rect
    assert seen["shape"] == (360, 640, 3)
    p = ctx.state.profile
    assert p.level == 23 and p.roubles == 1_234_567 and p.dollars == 1250 and p.euros == 0
    assert p.trader_levels["prapor"] == 3 and "jaeger" in p.locked_traders


def test_file_and_clipboard_sources_and_profile_buttons(app, services, tmp_path):
    from PIL import Image
    svc, ctx, seen = services
    png = tmp_path / "shot.png"
    Image.fromarray(draw_traders_screen(size=(800, 450))).save(png)
    ctx.state.hooks["ocr_traders_file"] = lambda: svc.ocr_traders_file(str(png))
    ctx.window.profile_tab.ocr_file_btn.click()
    assert seen["shape"] == (450, 800, 3)

    seen.clear()
    QGuiApplication.clipboard().setImage(QImage(str(png)))
    ctx.window.profile_tab.ocr_clip_btn.click()
    assert seen["shape"] == (450, 800, 3)

    # empty clipboard -> message, no OCR
    seen.clear()
    QGuiApplication.clipboard().clear()
    msgs = []
    ctx.state.message.connect(msgs.append)
    svc.ocr_traders_clipboard()
    assert not seen and any("clipboard" in m for m in msgs)

    # calibrated fallback button is wired to the old reader
    called = []
    ctx.state.hooks["ocr_profile_calibrated"] = lambda: called.append(1)
    ctx.window.profile_tab.ocr_calibrated_btn.click()
    assert called


def test_default_screenshot_dir_prefers_game_folder(app, monkeypatch, tmp_path):
    from tarkov_helper.ui import integration
    shots = tmp_path / "Documents" / "Escape From Tarkov" / "Screenshots"
    shots.mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert integration._screenshots_dir().exists()
