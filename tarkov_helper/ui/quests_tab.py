"""Quests tab: filterable task table with detail pane."""
from __future__ import annotations

from PySide6.QtCore import QTimer, QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPlainTextEdit, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from tarkov_helper.ui.common import RefreshMixin
from tarkov_helper.ui.guide_view import GuideView
from tarkov_helper.ui.style import ACCENT_HI, BAD, GOOD, TEXT_DIM

EFT_MONSTER_URL = "https://eft.monster/quest-tree"
COLUMNS = ["Quest", "Trader", "Lvl", "Map", "Status", "Tags"]
STATUS_LABELS = {"none": "not started", "active": "active", "complete": "complete", "failed": "failed"}


def open_url(url: str) -> bool:
    """Indirection so tests can stub it out."""
    return QDesktopServices.openUrl(QUrl(url))


class QuestsTab(QWidget, RefreshMixin):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._init_refresh()
        self._selected: str | None = None
        self._guard = False

        self.trader_cb = QComboBox()
        self.status_cb = QComboBox()
        self.status_cb.addItem("All statuses", "")
        for key, label in STATUS_LABELS.items():
            self.status_cb.addItem(label, key)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search quests…")
        self.search.setClearButtonEnabled(True)
        self.kappa_cb = QCheckBox("Kappa")
        self.lk_cb = QCheckBox("Lightkeeper")
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("dim")
        self.count_lbl.setWordWrap(True)

        top = QHBoxLayout()
        for w in (self.trader_cb, self.status_cb, self.search, self.kappa_cb, self.lk_cb, self.count_lbl):
            top.addWidget(w)
        top.setStretch(2, 1)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setColumnWidth(0, 230)

        self.d_title = QLabel("Select a quest")
        self.d_title.setObjectName("title")
        self.d_title.setWordWrap(True)
        self.d_info = QLabel("")
        self.d_info.setObjectName("dim")
        self.d_info.setWordWrap(True)
        self.d_objs = QListWidget()
        self.d_objs.setWordWrap(True)
        self.d_guide = QPlainTextEdit()
        self.d_guide.setReadOnly(True)
        self.d_guide.setPlaceholderText("No wiki guide text available for this quest.")
        self.btn_done = QPushButton("Mark complete")
        self.btn_active = QPushButton("Mark active")
        self.btn_reset = QPushButton("Reset")
        self.btn_wiki = QPushButton("Open wiki")
        self.btn_tree = QPushButton("Quest tree (eft.monster)")
        row1 = QHBoxLayout()
        for b in (self.btn_done, self.btn_active, self.btn_reset):
            row1.addWidget(b)
        row2 = QHBoxLayout()
        row2.addWidget(self.btn_wiki)
        row2.addWidget(self.btn_tree)

        detail = QWidget()
        dl = QVBoxLayout(detail)
        dl.setContentsMargins(8, 0, 0, 0)
        dl.addWidget(self.d_title)
        dl.addWidget(self.d_info)
        dl.addWidget(QLabel("Objectives"))
        dl.addWidget(self.d_objs, 2)
        self.guide_view = GuideView(getattr(state, "media", None))
        self.guide_tabs = QTabWidget()
        self.guide_tabs.addTab(self.guide_view, "Guide (pictures)")
        self.guide_tabs.addTab(self.d_guide, "Wiki text")
        dl.addWidget(self.guide_tabs, 3)
        dl.addLayout(row1)
        dl.addLayout(row2)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addLayout(top)
        ll.addWidget(self.table, 1)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay = QVBoxLayout(self)
        lay.addWidget(split)

        self.trader_cb.currentIndexChanged.connect(self.schedule_refresh)
        self.status_cb.currentIndexChanged.connect(self.schedule_refresh)
        self.search.textChanged.connect(self.schedule_refresh)
        self.kappa_cb.toggled.connect(self.schedule_refresh)
        self.lk_cb.toggled.connect(self.schedule_refresh)
        self.table.itemSelectionChanged.connect(self._on_select)
        self.d_objs.itemChanged.connect(self._on_obj_changed)
        self.btn_done.clicked.connect(lambda: self._set_status("complete"))
        self.btn_active.clicked.connect(lambda: self._set_status("active"))
        self.btn_reset.clicked.connect(lambda: self._set_status("none"))
        self.btn_wiki.clicked.connect(self._open_wiki)
        self.btn_tree.clicked.connect(lambda: open_url(EFT_MONSTER_URL))
        state.data_changed.connect(self.schedule_refresh)
        state.progress_changed.connect(self.schedule_refresh)
        self._guide_timer = QTimer(self)
        self._guide_timer.setSingleShot(True)
        self._guide_timer.setInterval(150)
        self._guide_timer.timeout.connect(self._load_guide)
        self._guide_for: str | None = None
        self.refresh()

    # ----------------------------------------------------------------- table
    def _rebuild_traders(self, tasks) -> None:
        traders = sorted({t.trader for t in tasks})
        current = self.trader_cb.currentData()
        have = [self.trader_cb.itemData(i) for i in range(self.trader_cb.count())]
        if have == [""] + traders:
            return
        self.trader_cb.blockSignals(True)
        self.trader_cb.clear()
        self.trader_cb.addItem("All traders", "")
        for t in traders:
            self.trader_cb.addItem(t.capitalize(), t)
        idx = self.trader_cb.findData(current)
        self.trader_cb.setCurrentIndex(max(0, idx))
        self.trader_cb.blockSignals(False)

    def visible_tasks(self):
        tasks = self.state.snapshot.tasks
        trader = self.trader_cb.currentData() or ""
        status = self.status_cb.currentData() or ""
        q = self.search.text().strip().lower()
        out = []
        for t in tasks:
            if trader and t.trader != trader:
                continue
            if status and self.state.progress.task_status(t.id) != status:
                continue
            if self.kappa_cb.isChecked() and not t.kappa_required:
                continue
            if self.lk_cb.isChecked() and not t.lightkeeper_required:
                continue
            if q and q not in t.name.lower():
                continue
            out.append(t)
        out.sort(key=lambda t: (t.min_level, t.name))
        return out

    def refresh(self) -> None:
        st = self.state
        self._rebuild_traders(st.snapshot.tasks)
        tasks = self.visible_tasks()
        self._guard = True
        try:
            self.table.setRowCount(len(tasks))
            sel_row = -1
            for r, t in enumerate(tasks):
                status = st.progress.task_status(t.id)
                tags = " ".join(x for x, on in (("Kappa", t.kappa_required), ("LK", t.lightkeeper_required)) if on)
                vals = [t.name, t.trader.capitalize(), str(t.min_level), t.map or "any/multiple",
                        STATUS_LABELS[status], tags]
                for c, v in enumerate(vals):
                    it = QTableWidgetItem(v)
                    if c == 0:
                        it.setData(Qt.ItemDataRole.UserRole, t.id)
                    if c == 4:
                        col = {"complete": GOOD, "failed": BAD, "active": ACCENT_HI}.get(status, TEXT_DIM)
                        it.setForeground(QColor(col))
                    if c == 5 and tags:
                        it.setForeground(QColor(ACCENT_HI))
                    self.table.setItem(r, c, it)
                if t.id == self._selected:
                    sel_row = r
            if sel_row >= 0:
                self.table.selectRow(sel_row)
        finally:
            self._guard = False
        self.count_lbl.setText(f"{len(tasks)} / {len(st.snapshot.tasks)}")
        self._show_detail()

    def _on_select(self) -> None:
        if self._guard:
            return
        rows = self.table.selectionModel().selectedRows()
        if rows:
            it = self.table.item(rows[0].row(), 0)
            self._selected = it.data(Qt.ItemDataRole.UserRole) if it else None
        self._show_detail()

    # ---------------------------------------------------------------- detail
    def _task(self):
        return self.state.snapshot.task_by_id().get(self._selected) if self._selected else None

    def _show_detail(self) -> None:
        t = self._task()
        for b in (self.btn_done, self.btn_active, self.btn_reset, self.btn_wiki):
            b.setEnabled(t is not None)
        self._guard = True
        try:
            self.d_objs.clear()
            if t is None:
                self.d_title.setText("Select a quest")
                self.d_info.setText("")
                self.d_guide.setPlainText("")
                self._guide_for = None
                self.guide_view.set_task(None)
                return
            st = self.state
            self.d_title.setText(t.name)
            status = st.progress.task_status(t.id)
            bits = [t.trader.capitalize(), f"level {t.min_level}", t.map or "any map", STATUS_LABELS[status]]
            if t.kappa_required:
                bits.append("Kappa")
            if t.lightkeeper_required:
                bits.append("Lightkeeper")
            self.d_info.setText(" · ".join(bits))
            for o in t.objectives:
                it = QListWidgetItem(o.description + ("  (optional)" if o.optional else ""))
                it.setData(Qt.ItemDataRole.UserRole, o.id)
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(Qt.CheckState.Checked if o.id in st.progress.objectives_done
                                 else Qt.CheckState.Unchecked)
                self.d_objs.addItem(it)
            w = st.wiki.get(t.id)
            self.d_guide.setPlainText(w.guide if w and w.guide else "")
            if self._guide_for != t.id:     # progress refreshes keep the rendered guide
                self._guide_for = t.id
                self._guide_timer.start()
        finally:
            self._guard = False

    def _load_guide(self) -> None:
        t = self._task()
        if t is None:
            return
        view = self.guide_view
        if view.media is not self.state.media:
            view.set_media(self.state.media)
        w = self.state.wiki.get(t.id)
        view.set_task(t.id, w.title if w and w.title else t.name, task=t,
                      wiki_url=t.wiki_link or (w.url if w else ""))

    def _on_obj_changed(self, item: QListWidgetItem) -> None:
        if self._guard:
            return
        self.state.set_objective_done(item.data(Qt.ItemDataRole.UserRole),
                                      item.checkState() == Qt.CheckState.Checked)

    def _set_status(self, status: str) -> None:
        if self._selected:
            self.state.set_task_status(self._selected, status)

    def _open_wiki(self) -> None:
        t = self._task()
        if t is None:
            return
        w = self.state.wiki.get(t.id)
        url = t.wiki_link or (w.url if w else "")
        if url:
            open_url(url)
        else:
            self.state.message.emit("No wiki link for this quest")
