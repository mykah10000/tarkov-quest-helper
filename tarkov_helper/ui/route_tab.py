"""Route tab: raid list on the left, bring list / steps / notes on the right."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from tarkov_helper.ui.common import RefreshMixin, StepListWidget, bring_text


class RouteTab(QWidget, RefreshMixin):
    show_card_requested = Signal()
    guide_requested = Signal(int)   # raid.steps index of the selected step, or -1

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._init_refresh()
        self._guard = False

        self.raid_list = QListWidget()
        self.raid_list.setMaximumWidth(280)
        self.title = QLabel("No route")
        self.title.setObjectName("title")
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("dim")
        self.subtitle.setWordWrap(True)
        self.bring_list = QListWidget()
        self.bring_list.setMaximumHeight(130)
        self.steps = StepListWidget(state)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setObjectName("dim")
        self.empty = QLabel("")
        self.empty.setObjectName("dim")
        self.empty.setWordWrap(True)

        self.replan_btn = QPushButton("Re-plan")
        self.replan_btn.setObjectName("primary")
        self.card_btn = QPushButton("Show raid card")
        self.guide_btn = QPushButton("Guide")
        self.guide_btn.setToolTip("Open the quest guide + map popup on the selected step")

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 0, 0, 0)
        rl.addWidget(self.title)
        rl.addWidget(self.subtitle)
        rl.addWidget(QLabel("Bring"))
        rl.addWidget(self.bring_list)
        rl.addWidget(QLabel("Steps"))
        rl.addWidget(self.steps, 1)
        rl.addWidget(self.notes)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 8, 0)
        ll.addWidget(QLabel("Route"))
        ll.addWidget(self.raid_list, 1)
        ll.addWidget(self.empty)
        btns = QHBoxLayout()
        btns.addWidget(self.replan_btn)
        btns.addWidget(self.card_btn)
        btns.addWidget(self.guide_btn)
        ll.addLayout(btns)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        lay = QVBoxLayout(self)
        lay.addWidget(split)

        self.replan_btn.clicked.connect(self.state.replan)
        self.card_btn.clicked.connect(self.show_card_requested)
        self.guide_btn.clicked.connect(self._open_guide)
        self.raid_list.currentRowChanged.connect(self._on_row)
        state.route_changed.connect(self.schedule_refresh)
        state.progress_changed.connect(self.schedule_refresh)
        state.current_raid_changed.connect(self.schedule_refresh)
        self.refresh()

    def _open_guide(self) -> None:
        it = self.steps.currentItem()
        idx = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        self.guide_requested.emit(-1 if idx is None else int(idx))

    def _on_row(self, row: int) -> None:
        if self._guard or row < 0:
            return
        self.state.set_current_raid(row)
        self._show_raid()

    def refresh(self) -> None:
        st = self.state
        self._guard = True
        try:
            self.raid_list.clear()
            for raid in st.route:
                self.raid_list.addItem(QListWidgetItem(f"Raid {raid.index} — {raid.map_name}"))
            if st.route:
                self.raid_list.setCurrentRow(st.current_raid_index)
        finally:
            self._guard = False
        self.empty.setText("" if st.route else
                           "No route yet. Sync data and press Re-plan "
                           "(the planner may not be available yet).")
        self._show_raid()

    def _show_raid(self) -> None:
        raid = self.state.current_raid
        self.steps.set_raid(raid)
        self.bring_list.clear()
        if raid is None:
            self.title.setText("No route")
            self.subtitle.setText("")
            self.notes.setText("")
            return
        self.title.setText(f"Raid {raid.index} — {raid.map_name}")
        names = [self.state.task_name(t) for t in raid.task_ids]
        self.subtitle.setText(", ".join(names))
        for b in raid.bring:
            it = QListWidgetItem(bring_text(b))
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if b.owned else Qt.CheckState.Unchecked)
            self.bring_list.addItem(it)
        self.notes.setText("\n".join(
            n if n.upper().startswith(("NOTE", "WARNING")) else f"NOTE: {n}" for n in raid.notes))
