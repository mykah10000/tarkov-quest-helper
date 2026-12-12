"""Dark theme (QSS) and generated app icon. Owner: UI worker."""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtCore import Qt

ACCENT = "#9a8866"
ACCENT_HI = "#b8a47c"
BG = "#121212"
BG_ALT = "#1a1a1a"
BG_PANEL = "#202020"
BORDER = "#333333"
TEXT = "#d8d4c8"
TEXT_DIM = "#8a867a"
GOOD = "#7fae6a"
BAD = "#c0675a"

QSS = f"""
* {{ font-family: "Segoe UI", "Noto Sans", sans-serif; font-size: 13px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#root {{ background: {BG}; }}
QWidget {{ background: {BG}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; background: {BG}; top: -1px; }}
QTabBar::tab {{ background: {BG_ALT}; padding: 6px 14px; border: 1px solid {BORDER}; border-bottom: none; margin-right: 2px; }}
QTabBar::tab:selected {{ background: {BG_PANEL}; color: {ACCENT_HI}; border-top: 2px solid {ACCENT}; }}
QTabBar::tab:hover {{ background: {BG_PANEL}; }}
QLabel {{ background: transparent; }}
QLabel#title {{ font-size: 16px; font-weight: 600; color: {ACCENT_HI}; }}
QLabel#dim {{ color: {TEXT_DIM}; }}
QPushButton {{ background: {BG_PANEL}; border: 1px solid {BORDER}; padding: 5px 12px; border-radius: 3px; }}
QPushButton:hover {{ border-color: {ACCENT}; color: {ACCENT_HI}; }}
QPushButton:pressed {{ background: {BG_ALT}; }}
QPushButton:disabled {{ color: {TEXT_DIM}; }}
QPushButton#primary {{ background: {ACCENT}; color: #101010; border-color: {ACCENT}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_HI}; color: #101010; }}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit, QTextBrowser {{
    background: {BG_ALT}; border: 1px solid {BORDER}; padding: 3px 5px; border-radius: 3px;
    selection-background-color: {ACCENT}; selection-color: #101010; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {BG_ALT}; selection-background-color: {ACCENT}; selection-color: #101010; }}
QListWidget, QTreeWidget, QTableWidget, QTableView {{
    background: {BG_ALT}; alternate-background-color: #181818; border: 1px solid {BORDER};
    gridline-color: {BORDER}; selection-background-color: #3a3426; selection-color: {TEXT}; }}
QListWidget::item {{ padding: 3px 2px; }}
QListWidget::item:selected, QTreeView::item:selected {{ background: #3a3426; }}
QHeaderView::section {{ background: {BG_PANEL}; color: {ACCENT_HI}; padding: 4px 6px; border: none; border-right: 1px solid {BORDER}; border-bottom: 1px solid {BORDER}; }}
QCheckBox {{ spacing: 6px; background: transparent; }}
QCheckBox::indicator, QListView::indicator {{ width: 14px; height: 14px; border: 1px solid {ACCENT}; background: {BG}; border-radius: 2px; }}
QCheckBox::indicator:checked, QListView::indicator:checked {{ background: {ACCENT}; }}
QGroupBox {{ border: 1px solid {BORDER}; margin-top: 10px; padding-top: 8px; border-radius: 3px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {ACCENT_HI}; }}
QStatusBar {{ background: {BG_PANEL}; border-top: 1px solid {BORDER}; }}
QStatusBar QLabel {{ color: {TEXT_DIM}; padding: 0 8px; }}
QSplitter::handle {{ background: {BORDER}; }}
QScrollBar:vertical {{ background: {BG}; width: 10px; }}
QScrollBar::handle:vertical {{ background: #3c3c3c; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: {ACCENT}; }}
QScrollBar:horizontal {{ background: {BG}; height: 10px; }}
QScrollBar::handle:horizontal {{ background: #3c3c3c; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QToolTip {{ background: {BG_PANEL}; color: {TEXT}; border: 1px solid {ACCENT}; }}
QMenu {{ background: {BG_ALT}; border: 1px solid {BORDER}; }}
QMenu::item:selected {{ background: {ACCENT}; color: #101010; }}
"""


def apply_style(app) -> None:
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)


def make_app_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor(BG))
    p.setPen(QColor(ACCENT))
    p.drawRoundedRect(4, 4, 56, 56, 8, 8)
    f = QFont("Segoe UI", 30, QFont.Weight.Bold)
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "T")
    p.end()
    return QIcon(pm)
