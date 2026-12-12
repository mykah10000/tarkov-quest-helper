"""Main window: tabs + status bar. Owner: UI worker."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QLabel, QMainWindow, QTabWidget

from tarkov_helper.ui.fir_tab import FirTab
from tarkov_helper.ui.profile_tab import ProfileTab
from tarkov_helper.ui.quests_tab import QuestsTab
from tarkov_helper.ui.route_tab import RouteTab
from tarkov_helper.ui.settings_tab import SettingsTab
from tarkov_helper.ui.shopping_tab import ShoppingTab


def _short_ts(ts: str | None) -> str:
    if not ts:
        return "never"
    return ts.replace("T", " ")[:16]


class MainWindow(QMainWindow):
    raid_card_requested = Signal()
    quit_requested = Signal()
    guide_requested = Signal(int)   # raid step index to open in the guide popup (-1 = none)

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.close_to_tray = False   # app.py sets True when a tray icon exists
        self.setWindowTitle("Tarkov Quest Helper")
        self.resize(1100, 720)
        self._geom_timer = QTimer(self)
        self._geom_timer.setSingleShot(True)
        self._geom_timer.setInterval(600)
        self._geom_timer.timeout.connect(self._save_geometry)
        self.restore_placement()

        self.tabs = QTabWidget()
        self.route_tab = RouteTab(state)
        self.quests_tab = QuestsTab(state)
        self.fir_tab = FirTab(state)
        self.shopping_tab = ShoppingTab(state)
        self.profile_tab = ProfileTab(state)
        self.settings_tab = SettingsTab(state)
        for w, name in ((self.route_tab, "Route"), (self.quests_tab, "Quests"), (self.fir_tab, "FIR items"),
                        (self.shopping_tab, "Shopping"), (self.profile_tab, "Profile"),
                        (self.settings_tab, "Settings")):
            self.tabs.addTab(w, name)
        self.setCentralWidget(self.tabs)

        self.fresh_lbl = QLabel("")
        self.map_lbl = QLabel("")
        self.log_lbl = QLabel(state.log_status)
        sb = self.statusBar()
        sb.addWidget(self.fresh_lbl)
        sb.addPermanentWidget(self.map_lbl)
        sb.addPermanentWidget(self.log_lbl)

        self.route_tab.show_card_requested.connect(self.raid_card_requested)
        self.route_tab.guide_requested.connect(self.guide_requested)
        self.route_tab.fir_requested.connect(lambda: self.tabs.setCurrentWidget(self.fir_tab))
        state.message.connect(lambda m: sb.showMessage(m, 8000))
        state.data_changed.connect(self.update_status)
        state.map_changed.connect(self.update_status)
        state.log_status_changed.connect(self.update_status)
        self.update_status()

    def update_status(self, *_a) -> None:
        db = self.state.db
        try:
            tasks = _short_ts(db.get_meta("fetched"))
            prices = _short_ts(db.get_meta("prices_updated"))
        except Exception:
            tasks = prices = "?"
        self.fresh_lbl.setText(f"Data: tasks {tasks} · prices {prices}")
        self.map_lbl.setText(f"Map: {self.state.current_map or '-'}")
        self.log_lbl.setText(self.state.log_status)

    def show_and_raise(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------- placement
    def restore_placement(self) -> None:
        from tarkov_helper.ui import screens
        g = self.state.settings.main_window_geometry
        fits = False
        if g and len(g) == 4 and screens.rect_visible(g):
            from PySide6.QtCore import QPoint
            from PySide6.QtGui import QGuiApplication
            sc = QGuiApplication.screenAt(QPoint(g[0] + g[2] // 2, g[1] + 10)) or screens.primary()
            avail = sc.availableGeometry()
            fits = g[2] <= avail.width() + 16 and g[3] <= avail.height() + 16   # never restore a window wider than its screen
        if fits:
            self.setGeometry(*g)
        else:
            self.place_default()

    def place_default(self) -> None:
        from tarkov_helper.ui import screens
        self.resize(1100, 720)
        screens.place_on(self, screens.main_window_screen(self.state.settings), center=True)

    def move_to_screen(self, screen) -> None:
        from tarkov_helper.ui import screens
        if self.isMaximized():
            self.showNormal()
        screens.place_on(self, screen, center=True)
        self._save_geometry()

    def _save_geometry(self) -> None:
        if self.isMaximized() or self.isMinimized():
            return
        g = self.geometry()
        self.state.settings.main_window_geometry = [g.x(), g.y(), g.width(), g.height()]
        self.state.save_settings()

    def moveEvent(self, ev) -> None:
        super().moveEvent(ev)
        if self.isVisible():
            self._geom_timer.start()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if self.isVisible():
            self._geom_timer.start()

    def closeEvent(self, ev) -> None:
        if self.close_to_tray and self.state.settings.minimize_to_tray:
            ev.ignore()
            self.hide()
            self.state.message.emit("Still running in the tray. Right-click the tray icon → Quit to exit.")
        else:
            self._save_geometry()
            super().closeEvent(ev)
            self.quit_requested.emit()
