"""Always-on-top overlay card for the current raid. Owner: UI worker.

Only a normal top-most Qt window; it never touches the game process.
Click-through uses WS_EX_TRANSPARENT | WS_EX_LAYERED on the card's own window.
"""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QSizeGrip, QVBoxLayout, QWidget,
)

from tarkov_helper.ui.common import StepListWidget, bring_text, handin_line
from tarkov_helper.ui.style import ACCENT_HI

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x20
WS_EX_LAYERED = 0x80000


def set_click_through_win32(hwnd: int, enabled: bool) -> bool:
    """Toggle WS_EX_TRANSPARENT|WS_EX_LAYERED on hwnd. No-op (False) off Windows."""
    if sys.platform != "win32":
        return False
    user32 = ctypes.windll.user32
    user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
    user32.GetWindowLongW.restype = ctypes.c_long
    user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
    user32.SetWindowLongW.restype = ctypes.c_long
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    style = (style | WS_EX_TRANSPARENT | WS_EX_LAYERED) if enabled else (style & ~WS_EX_TRANSPARENT)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
    return True


class RaidCard(QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._drag_off: QPoint | None = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(260, 200)
        self.setStyleSheet(
            "RaidCard, RaidCard QWidget { background: transparent; }"
            "RaidCard QListWidget { background: rgba(0,0,0,70); border: none; }"
            "RaidCard QPushButton { background: rgba(40,40,40,200); padding: 2px 6px; }")
        self._geom_timer = QTimer(self)
        self._geom_timer.setSingleShot(True)
        self._geom_timer.setInterval(600)
        self._geom_timer.timeout.connect(self.state.save_settings)

        self.header = QWidget()
        self.header.setObjectName("cardHeader")
        self.map_lbl = QLabel("No route")
        self.map_lbl.setObjectName("title")
        self.map_lbl.setWordWrap(True)   # long map names wrap instead of widening the card
        self.prev_btn = QPushButton("◀")
        self.next_btn = QPushButton("▶")
        self.ct_btn = QPushButton("Click-through")
        self.ct_btn.setCheckable(True)
        self.ct_btn.setToolTip("Let mouse clicks pass through the card. Turn off via the tray menu / main window.")
        self.close_btn = QPushButton("×")
        for b in (self.prev_btn, self.next_btn, self.close_btn):
            b.setFixedWidth(28)
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(8, 4, 6, 4)
        hl.addWidget(self.map_lbl, 1)
        hl.addWidget(self.ct_btn)
        hl.addWidget(self.prev_btn)
        hl.addWidget(self.next_btn)
        hl.addWidget(self.close_btn)

        self.bring_lbl = QLabel("")
        self.bring_lbl.setWordWrap(True)
        self.steps = StepListWidget(state, show_tips=False)
        self.handin_lbl = QLabel("")
        self.handin_lbl.setWordWrap(True)
        self.handin_lbl.setObjectName("dim")
        self.grip = QSizeGrip(self)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        lay.addWidget(self.header)
        lay.addWidget(self.bring_lbl)
        lay.addWidget(self.steps, 1)
        lay.addWidget(self.handin_lbl)
        foot = QHBoxLayout()
        foot.addStretch(1)
        foot.addWidget(self.grip)
        lay.addLayout(foot)

        self.prev_btn.clicked.connect(lambda: state.set_current_raid(state.current_raid_index - 1))
        self.next_btn.clicked.connect(lambda: state.set_current_raid(state.current_raid_index + 1))
        self.close_btn.clicked.connect(self.hide)
        self.ct_btn.toggled.connect(self.set_click_through)
        state.route_changed.connect(self.refresh)
        state.progress_changed.connect(self.refresh)
        state.current_raid_changed.connect(self.refresh)
        state.settings_changed.connect(self.apply_settings)

        self.apply_settings()
        self.refresh()

    # -------------------------------------------------------------- settings
    def apply_settings(self) -> None:
        s = self.state.settings
        from tarkov_helper.ui import screens
        g = s.raid_card_geometry
        if g and len(g) == 4 and screens.rect_visible(g):
            self.setGeometry(*g)
        else:
            self.resize(380, 520)
            screens.place_on(self, screens.raid_card_screen(s))
        self.setWindowOpacity(max(0.2, min(1.0, s.raid_card_opacity)))
        self.ct_btn.blockSignals(True)
        self.ct_btn.setChecked(s.raid_card_click_through)
        self.ct_btn.blockSignals(False)
        self._click_through = s.raid_card_click_through
        self._apply_click_through()

    def set_click_through(self, on: bool) -> None:
        self._click_through = on
        self.state.settings.raid_card_click_through = on
        self.ct_btn.blockSignals(True)
        self.ct_btn.setChecked(on)
        self.ct_btn.blockSignals(False)
        self._apply_click_through()
        self.state.save_settings()

    def _apply_click_through(self) -> None:
        if self.isVisible():
            set_click_through_win32(int(self.winId()), self._click_through)

    def remember_geometry(self) -> None:
        g = self.geometry()
        self.state.settings.raid_card_geometry = [g.x(), g.y(), g.width(), g.height()]
        self._geom_timer.start()

    # ------------------------------------------------------------- behaviour
    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show_card()

    def show_card(self) -> None:
        self.show()
        self._apply_click_through()
        self.raise_()

    def refresh(self) -> None:
        st = self.state
        raid = st.current_raid
        n = len(st.route)
        self.steps.set_raid(raid)
        self.prev_btn.setEnabled(st.current_raid_index > 0)
        self.next_btn.setEnabled(st.current_raid_index < n - 1)
        if raid is None:
            self.map_lbl.setText("No route")
            self.bring_lbl.setText("")
            self.handin_lbl.setText("")
            return
        self.map_lbl.setText(f"Raid {raid.index}/{n} — {raid.map_name}")
        if raid.bring:
            self.bring_lbl.setText("<b style='color:%s'>Bring:</b> " % ACCENT_HI
                                   + "; ".join(bring_text(b) for b in raid.bring))
            self.bring_lbl.setTextFormat(Qt.TextFormat.RichText)
        else:
            self.bring_lbl.setText("")
        h = handin_line(raid)
        self.handin_lbl.setText(f"Collect / hand in: {h}" if h else "")

    # ------------------------------------------------------ paint & dragging
    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(14, 14, 14, 225))
        p.setPen(QColor(154, 136, 102, 200))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and self.header.geometry().contains(ev.position().toPoint()):
            self._drag_off = ev.globalPosition().toPoint() - self.frameGeometry().topLeft()
            ev.accept()
        else:
            super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        if self._drag_off is not None:
            self.move(ev.globalPosition().toPoint() - self._drag_off)
            ev.accept()
        else:
            super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:
        if self._drag_off is not None:
            self._drag_off = None
            self.remember_geometry()
        super().mouseReleaseEvent(ev)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if self.isVisible():
            self.remember_geometry()

    def hideEvent(self, ev) -> None:
        super().hideEvent(ev)
        self.remember_geometry()
