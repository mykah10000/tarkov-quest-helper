import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")  # offscreen has no fonts otherwise

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from tarkov_helper.config import Settings
from tarkov_helper.data.db import Database
from tarkov_helper.models import LogEvent
from tarkov_helper.ui.main_window import MainWindow
from tarkov_helper.ui.raid_card import RaidCard
from tarkov_helper.ui.state import AppState
from tarkov_helper.ui.style import apply_style
from tests.ui_fakes import make_state

ARTIFACTS = Path(__file__).parent / "_artifacts"


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    apply_style(app)
    return app


def pump(app):
    for _ in range(3):
        app.processEvents()


def test_main_window_with_stub_planners(qapp, snapshot):
    def boom(*a, **k):
        raise NotImplementedError
    db = Database(":memory:")
    db.save_snapshot(snapshot)
    st = AppState(db, Settings(), plan_route=boom, build_fir=boom, build_shopping=boom)
    st.load()
    w = MainWindow(st)
    w.show()
    pump(qapp)
    assert w.tabs.count() == 6
    assert w.quests_tab.table.rowCount() == len(snapshot.tasks)
    assert w.route_tab.raid_list.count() == 0
    card = RaidCard(st)
    card.show_card()
    card.toggle()
    assert not card.isVisible()
    w.close()


def test_main_window_data_and_ticking(qapp, snapshot):
    st = make_state(snapshot)
    w = MainWindow(st)
    w.show()
    pump(qapp)
    rt = w.route_tab
    assert rt.raid_list.item(0).text() == "Raid 1 — Customs"
    assert rt.steps.count() == 5 and rt.bring_list.count() == 2
    rt.steps.item(0).setCheckState(Qt.CheckState.Checked)
    pump(qapp)
    assert "t_debut_o1" in st.progress.objectives_done
    assert rt.steps.item(0).checkState() == Qt.CheckState.Checked
    assert w.fir_tab.table.rowCount() == 2
    w.fir_tab.missing_only.setChecked(True)
    pump(qapp)
    assert w.fir_tab.table.rowCount() == 1
    w.fir_tab.table.cellWidget(0, 2).setValue(3)
    pump(qapp)
    assert st.progress.item_have["i_salewa"] == 3
    assert w.shopping_tab.buy_now_total() == 300_000
    assert "Buy now" in w.shopping_tab.total_lbl.text()
    # quests filter
    qt = w.quests_tab
    qt.search.setText("debut")
    pump(qapp)
    assert qt.table.rowCount() == 1
    qt.table.selectRow(0)
    pump(qapp)
    assert qt.d_title.text() == "Debut" and qt.d_objs.count() == 1
    qt.btn_done.click()
    pump(qapp)
    assert st.progress.task_status("t_debut") == "complete"
    w.close()


def test_profile_and_settings_roundtrip(qapp, snapshot, tmp_path):
    st = make_state(snapshot)
    w = MainWindow(st)
    p = w.profile_tab
    p.level.setValue(22)
    p.traders["prapor"].setValue(3)
    p.apply()
    assert st.profile.level == 22 and st.profile.trader_levels["prapor"] == 3
    p.key_combo.setEditText("kiba")
    p.add_key_btn.click()
    assert "i_kiba" in st.profile.owned_keys
    pump(qapp)
    assert p.keys_list.count() == 1
    msgs = []
    st.message.connect(msgs.append)
    p.ocr_cal_btn.click()
    assert msgs

    s = w.settings_tab
    s.route_length.setValue(7)
    s.hotkeys["toggle_raid_card"].setText("Ctrl+Alt+K")
    s.tm_key.setText("secret")
    s.players.setChecked(True)
    s.log_root.setText("C:/x/Logs")
    out = s.apply_to(Settings())
    assert out.route_length == 7 and out.hotkeys["toggle_raid_card"] == "Ctrl+Alt+K"
    assert out.hotkeys["ocr_profile"] == "Ctrl+Shift+P"
    assert out.tarkov_market_key == "secret" and out.players_lookup_enabled and out.log_root == "C:/x/Logs"
    from PySide6.QtWidgets import QLineEdit
    assert s.tm_key.echoMode() == QLineEdit.EchoMode.Password
    s2 = Settings(route_length=4, raid_card_opacity=0.5)
    s.load_from(s2)
    assert s.route_length.value() == 4 and abs(s.opacity.value() - 0.5) < 1e-6
    s.save_btn.click()
    assert st.settings.route_length == 4
    w.close()


def test_raid_card(qapp, snapshot):
    st = make_state(snapshot)
    card = RaidCard(st)
    assert not card.isVisible()
    card.toggle()
    assert card.isVisible()
    assert card.steps.count() == 5
    assert "Customs" in card.map_lbl.text()
    assert "Collect / hand in" in card.handin_lbl.text()
    card.steps.item(1).setCheckState(Qt.CheckState.Checked)
    pump(qapp)
    assert "t_checking_o1" in st.progress.objectives_done
    card.next_btn.click()
    pump(qapp)
    assert "Woods" in card.map_lbl.text() and not card.next_btn.isEnabled()
    st.handle_log_event(LogEvent("map_loaded", "t", {"map": "customs"}))
    pump(qapp)
    assert "Customs" in card.map_lbl.text()
    card.toggle()
    assert not card.isVisible()
    assert st.settings.raid_card_geometry


def test_screenshots(qapp, snapshot):
    ARTIFACTS.mkdir(exist_ok=True)
    st = make_state(snapshot)
    st.update_profile(level=22, roubles=250_000)
    w = MainWindow(st)
    w.resize(1100, 720)
    w.show()
    pump(qapp)
    for i, name in enumerate(["route", "quests", "fir", "shopping", "profile", "settings"]):
        w.tabs.setCurrentIndex(i)
        pump(qapp)
        assert w.grab().save(str(ARTIFACTS / f"main_{name}.png"))
    card = RaidCard(st)
    card.show_card()
    pump(qapp)
    assert card.grab().save(str(ARTIFACTS / "raid_card.png"))


def test_window_placement_and_screen_settings(tmp_path):
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from tarkov_helper.config import Settings
    from tarkov_helper.data.db import Database
    from tarkov_helper.ui import screens
    from tarkov_helper.ui.main_window import MainWindow
    from tarkov_helper.ui.raid_card import RaidCard
    from tarkov_helper.ui.state import AppState
    st = AppState(Database(":memory:"), Settings(), tmp_path / "s.json")
    w = MainWindow(st)
    card = RaidCard(st)
    avail = screens.main_window_screen(st.settings).availableGeometry()
    assert avail.intersects(w.geometry())
    assert screens.raid_card_screen(st.settings).availableGeometry().contains(card.geometry().topLeft())
    # off-screen saved geometry (monitor unplugged) falls back to a visible spot
    st.settings.raid_card_geometry = [-50000, -50000, 380, 520]
    card.apply_settings()
    assert screens.rect_visible(card.geometry())
    # settings tab shows Auto + one entry per screen
    combo = w.settings_tab.game_screen
    assert combo.count() == 1 + len(screens.screens())
    # closing the window (not minimize-to-tray) asks the app to quit
    fired = []
    w.quit_requested.connect(lambda: fired.append(1))
    w.close_to_tray = True
    w.show()
    w.close()
    assert fired


def test_long_text_does_not_widen_windows(tmp_path):
    """Regression: a long unwrapped label made the main window span all monitors."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel
    app = QApplication.instance() or QApplication([])
    from tarkov_helper.config import Settings
    from tarkov_helper.data.db import Database
    from tarkov_helper.ui.main_window import MainWindow
    from tarkov_helper.ui.raid_card import RaidCard
    from tarkov_helper.ui.state import AppState
    st = AppState(Database(":memory:"), Settings(), tmp_path / "s.json")
    w = MainWindow(st)
    card = RaidCard(st)
    long_text = ", ".join(f"Some Very Long Quest Name Number {i}" for i in range(80))
    for top in (w, card):
        for lbl in top.findChildren(QLabel):
            if lbl.wordWrap() or not lbl.text():
                lbl.setText(long_text)
    for lbl in (w.route_tab.subtitle, card.map_lbl):
        lbl.setText(long_text)
    w.show()          # layouts only account for children once shown (offscreen platform)
    card.show()
    app.processEvents()
    try:
        assert w.minimumSizeHint().width() < 1000
        assert card.minimumSizeHint().width() <= 400
        # a saved geometry spanning several monitors is not restored
        st.settings.main_window_geometry = [-1000, 100, 4000, 700]
        w.restore_placement()
        assert w.width() <= 1920
    finally:
        w.close_to_tray = True
        w.hide()
        card.hide()
