"""FIR / hand-in items tab."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QHBoxLayout, QLabel, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from tarkov_helper.ui.common import RefreshMixin

COLUMNS = ["Item", "Need", "Have", "FIR?", "For quests", "Status"]


class FirTab(QWidget, RefreshMixin):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._init_refresh()
        self.missing_only = QCheckBox("Only missing")
        self.summary = QLabel("")
        self.summary.setObjectName("dim")
        self.summary.setWordWrap(True)
        top = QHBoxLayout()
        top.addWidget(self.missing_only)
        top.addStretch(1)
        top.addWidget(self.summary)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 240)
        self.table.setColumnWidth(1, 50)
        self.table.setColumnWidth(2, 80)
        self.table.setColumnWidth(3, 50)
        self.table.setColumnWidth(4, 260)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table)
        self.missing_only.toggled.connect(self.schedule_refresh)
        state.data_changed.connect(self.schedule_refresh)
        state.progress_changed.connect(self.schedule_refresh)
        self.refresh()

    def refresh(self) -> None:
        lines = [l for l in self.state.fir if not self.missing_only.isChecked() or l.missing > 0]
        self.table.setRowCount(len(lines))
        for r, l in enumerate(lines):
            vals = [l.item.name, str(l.need), None, "FIR" if l.found_in_raid else "any",
                    ", ".join(l.task_names or [self.state.task_name(t) for t in l.task_ids]), l.status]
            for c, v in enumerate(vals):
                if v is None:
                    continue
                it = QTableWidgetItem(v)
                if c in (1, 3):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(r, c, it)
            spin = QSpinBox()
            spin.setRange(0, 9999)
            spin.setValue(l.have)
            spin.valueChanged.connect(lambda v, iid=l.item.id: self.state.set_item_have(iid, v))
            self.table.setCellWidget(r, 2, spin)
        missing = sum(1 for l in self.state.fir if l.missing > 0)
        self.summary.setText(f"{len(self.state.fir)} items, {missing} still missing")
