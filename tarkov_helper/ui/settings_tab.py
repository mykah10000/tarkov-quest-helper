"""Settings tab. apply_to()/load_from() round-trip into config.Settings."""
from __future__ import annotations

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from tarkov_helper.config import Settings

HOTKEY_LABELS = {
    "toggle_raid_card": "Toggle raid card",
    "toggle_guide": "Toggle quest guide / map",
    "ocr_profile": "Read the Traders screen (level, money, trader LLs)",
    "ocr_trader": "OCR: read trader Tasks screen",
}
WIPE_META_KEY = "wipe_date"   # stored in db meta (Settings has no wipe field)


class SettingsTab(QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self.log_root = QLineEdit()
        self.log_root.setPlaceholderText("auto-detect")
        self.browse_btn = QPushButton("Browse…")
        self.detect_btn = QPushButton("Auto-detect")
        row = QHBoxLayout()
        row.addWidget(self.log_root, 1)
        row.addWidget(self.browse_btn)
        row.addWidget(self.detect_btn)

        self.hotkeys: dict[str, QLineEdit] = {}
        form = QFormLayout()
        form.addRow("EFT Logs folder", row)
        for name, label in HOTKEY_LABELS.items():
            e = QLineEdit()
            e.setPlaceholderText("e.g. Ctrl+Shift+H")
            self.hotkeys[name] = e
            form.addRow(f"Hotkey — {label}", e)
        self.route_length = QSpinBox()
        self.route_length.setRange(1, 40)
        self.tasks_hours = QSpinBox()
        self.tasks_hours.setRange(1, 24 * 14)
        self.tasks_hours.setSuffix(" h")
        self.prices_min = QSpinBox()
        self.prices_min.setRange(1, 24 * 60)
        self.prices_min.setSuffix(" min")
        self.opacity = QDoubleSpinBox()
        self.opacity.setRange(0.2, 1.0)
        self.opacity.setSingleStep(0.05)
        self.click_through = QCheckBox("Raid card is click-through (mouse passes to the game)")
        self.wipe = QDateEdit()
        self.wipe.setCalendarPopup(True)
        self.wipe.setDisplayFormat("yyyy-MM-dd")
        self.wipe.setDate(QDate.currentDate())
        self.game_screen = QComboBox()
        self.card_screen = QComboBox()
        self.main_screen = QComboBox()
        self.minimize_to_tray = QCheckBox("Closing the window keeps the app running in the tray")
        form.addRow("Game is on screen", self.game_screen)
        form.addRow("Raid card screen", self.card_screen)
        form.addRow("Main window screen", self.main_screen)
        form.addRow("", self.minimize_to_tray)
        self.active_only = QCheckBox("Plan the quests I've accepted first (from the game logs)")
        form.addRow("Route length (raids)", self.route_length)
        form.addRow("", self.active_only)
        form.addRow("Refresh tasks every", self.tasks_hours)
        form.addRow("Refresh prices every", self.prices_min)
        form.addRow("Raid card opacity", self.opacity)
        form.addRow("", self.click_through)
        form.addRow("Wipe date", self.wipe)
        self.tt_token = QLineEdit()
        self.tt_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.tm_key = QLineEdit()
        self.tm_key.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("TarkovTracker token", self.tt_token)
        form.addRow("tarkov-market API key", self.tm_key)
        self.players = QCheckBox("Enable players.tarkov.dev lookup")
        privacy = QLabel("Privacy: when enabled, your account id (read from the logs) is sent to "
                         "players.tarkov.dev to fetch your profile. Off by default; nothing else leaves "
                         "this PC except tarkov.dev / wiki data requests.")
        privacy.setObjectName("dim")
        privacy.setWordWrap(True)
        form.addRow("", self.players)
        form.addRow("", privacy)

        self.save_btn = QPushButton("Save settings")
        self.save_btn.setObjectName("primary")
        self.sync_btn = QPushButton("Sync data now")
        btns = QHBoxLayout()
        btns.addWidget(self.save_btn)
        btns.addWidget(self.sync_btn)
        btns.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addLayout(btns)
        lay.addStretch(1)

        self.browse_btn.clicked.connect(self._browse)
        self.detect_btn.clicked.connect(self.autodetect)
        self.save_btn.clicked.connect(self.save)
        self.sync_btn.clicked.connect(lambda: state.request("sync_now"))
        self.load_from(state.settings)

    # --------------------------------------------------------------- mapping
    def _fill_screens(self, s: Settings) -> None:
        from tarkov_helper.ui import screens
        for combo, current, auto in ((self.game_screen, s.game_screen, "Auto (primary display)"),
                                     (self.card_screen, s.raid_card_screen, "Auto (same as game)"),
                                     (self.main_screen, s.main_window_screen, "Auto (a screen without the game)")):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(auto, "")
            for i, sc in enumerate(screens.screens(), 1):
                combo.addItem(f"Display {i}: {screens.describe(sc)}", sc.name())
            idx = combo.findData(current)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.blockSignals(False)

    def load_from(self, s: Settings) -> None:
        self._fill_screens(s)
        self.minimize_to_tray.setChecked(s.minimize_to_tray)
        self.log_root.setText(s.log_root)
        for name, e in self.hotkeys.items():
            e.setText(s.hotkeys.get(name, ""))
        self.route_length.setValue(s.route_length)
        self.active_only.setChecked(s.route_active_only)
        self.tasks_hours.setValue(s.tasks_refresh_hours)
        self.prices_min.setValue(s.prices_refresh_minutes)
        self.opacity.setValue(s.raid_card_opacity)
        self.click_through.setChecked(s.raid_card_click_through)
        self.tt_token.setText(s.tarkovtracker_token)
        self.tm_key.setText(s.tarkov_market_key)
        self.players.setChecked(s.players_lookup_enabled)
        raw = getattr(s, "wipe_date", "") or ""
        d = QDate.fromString(raw, "yyyy-MM-dd") if raw else QDate()
        if d.isValid():
            self.wipe.setDate(d)

    def apply_to(self, s: Settings) -> Settings:
        s.log_root = self.log_root.text().strip()
        s.hotkeys = {**s.hotkeys, **{n: e.text().strip() for n, e in self.hotkeys.items()}}
        s.route_length = self.route_length.value()
        s.route_active_only = self.active_only.isChecked()
        s.tasks_refresh_hours = self.tasks_hours.value()
        s.prices_refresh_minutes = self.prices_min.value()
        s.raid_card_opacity = round(self.opacity.value(), 2)
        s.raid_card_click_through = self.click_through.isChecked()
        s.tarkovtracker_token = self.tt_token.text().strip()
        s.tarkov_market_key = self.tm_key.text().strip()
        s.players_lookup_enabled = self.players.isChecked()
        s.wipe_date = self.wipe.date().toString("yyyy-MM-dd")
        s.minimize_to_tray = self.minimize_to_tray.isChecked()
        new_game = self.game_screen.currentData() or ""
        new_card = self.card_screen.currentData() or ""
        new_main = self.main_screen.currentData() or ""
        if (new_card, new_game) != (s.raid_card_screen, s.game_screen):
            s.raid_card_geometry = []          # re-place the raid card on its (new) screen
        if (new_main, new_game) != (s.main_window_screen, s.game_screen):
            s.main_window_geometry = []
            self._move_main = True
        s.game_screen, s.raid_card_screen, s.main_window_screen = new_game, new_card, new_main
        return s

    def save(self) -> None:
        old_len = (self.state.settings.route_length, self.state.settings.route_active_only)
        self._move_main = False
        self.apply_to(self.state.settings)
        if self._move_main and hasattr(self.window(), "place_default"):
            self.window().place_default()
        self.state.notify_settings_changed()
        if (self.state.settings.route_length, self.state.settings.route_active_only) != old_len:
            self.state.replan()
        self.state.message.emit("Settings saved")

    # --------------------------------------------------------------- actions
    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select the EFT Logs folder", self.log_root.text())
        if d:
            self.log_root.setText(d)

    def autodetect(self) -> None:
        self.state.detect_log_root_requested.emit()
        hook = self.state.hooks.get("detect_log_root")
        try:
            if hook is not None:
                found = hook()
            else:
                from tarkov_helper.config import detect_log_root
                found = detect_log_root()
        except NotImplementedError:
            self.state.message.emit("Log folder auto-detect is not available yet")
            return
        except Exception as exc:  # noqa: BLE001
            self.state.message.emit(f"Auto-detect failed: {exc}")
            return
        if found:
            self.log_root.setText(str(found))
            self.state.message.emit(f"Found logs at {found}")
        else:
            self.state.message.emit("Could not find the EFT Logs folder; pick it manually")
