"""Main window: tabs + status bar. Owner: UI worker."""
from __future__ import annotations

from PySide6.QtCore import Signal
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

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.close_to_tray = False   # app.py sets True when a tray icon exists
        self.setWindowTitle("Tarkov Quest Helper")
        self.resize(1100, 720)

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

    def closeEvent(self, ev) -> None:
        if self.close_to_tray:
            ev.ignore()
            self.hide()
        else:
            super().closeEvent(ev)
