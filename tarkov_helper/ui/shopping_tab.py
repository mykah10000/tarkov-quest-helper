"""Shopping tab: lines grouped by bucket with price columns and totals."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QLabel, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from tarkov_helper.ui.common import RefreshMixin, fmt_rub
from tarkov_helper.ui.style import ACCENT_HI, BAD, GOOD

BUCKETS = [
    ("buy_now", "Buy now"),
    ("buy_later", "Buy later"),
    ("find_in_raid", "Find in raid"),
    ("dont_sell", "Don't sell (keep)"),
]
COLUMNS = ["Item", "Qty", "Unit", "Total", "Best source", "Flea", "Trader", "First raid", "Why"]


class ShoppingTab(QWidget, RefreshMixin):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._init_refresh()
        self.tree = QTreeWidget()
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setAlternatingRowColors(True)
        self.tree.setColumnWidth(0, 230)
        self.total_lbl = QLabel("")
        self.total_lbl.setObjectName("title")
        lay = QVBoxLayout(self)
        lay.addWidget(self.tree, 1)
        lay.addWidget(self.total_lbl)
        state.data_changed.connect(self.schedule_refresh)
        state.progress_changed.connect(self.schedule_refresh)
        self.refresh()

    def buy_now_total(self) -> int:
        return sum(l.total if l.total is not None else (l.unit_price or 0) * l.count
                   for l in self.state.shopping if l.bucket == "buy_now")

    def refresh(self) -> None:
        self.tree.clear()
        bold = QFont()
        bold.setBold(True)
        known = {k for k, _ in BUCKETS}
        for key, label in BUCKETS + [("other", "Other")]:
            lines = [l for l in self.state.shopping
                     if l.bucket == key or (key == "other" and l.bucket not in known)]
            if not lines:
                continue
            sub = sum(l.total or 0 for l in lines)
            head = QTreeWidgetItem([f"{label} ({len(lines)})", "", "", fmt_rub(sub) if sub else ""])
            for c in range(len(COLUMNS)):
                head.setFont(c, bold)
                head.setForeground(c, QColor(ACCENT_HI))
            self.tree.addTopLevelItem(head)
            for l in lines:
                total = l.total if l.total is not None else (
                    l.unit_price * l.count if l.unit_price is not None else None)
                child = QTreeWidgetItem([
                    l.item.name, str(l.count), fmt_rub(l.unit_price), fmt_rub(total), l.source,
                    fmt_rub(l.flea_price), (f"{fmt_rub(l.trader_price)} {l.trader}".strip()
                                            if l.trader_price is not None else "-"),
                    str(l.first_raid) if l.first_raid else "", l.reason,
                ])
                for c in (1, 2, 3, 5, 6, 7):
                    child.setTextAlignment(c, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                head.addChild(child)
            head.setExpanded(True)
        total = self.buy_now_total()
        have = self.state.profile.roubles
        if not self.state.shopping:
            self.total_lbl.setText("Nothing to buy (or the market advisor is not available yet).")
            return
        short = total - have
        verdict = (f"<span style='color:{BAD}'>short by {fmt_rub(short)}</span>" if short > 0
                   else f"<span style='color:{GOOD}'>affordable</span>")
        self.total_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.total_lbl.setText(f"Buy now: {fmt_rub(total)} — you have {fmt_rub(have)} — {verdict}")
