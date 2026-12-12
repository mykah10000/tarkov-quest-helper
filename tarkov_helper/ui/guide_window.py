"""Hotkey popup: current raid steps + wiki guide + interactive map. Owner: UI worker.

A normal always-on-top Qt window (own title bar, drag + resize grip). It is shown WITHOUT
activating, so the game keeps keyboard focus until the user clicks the popup. It never sends
input to the game.
"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSizeGrip, QSplitter,
    QTabWidget, QVBoxLayout, QWidget,
)

from tarkov_helper.ui.guide_view import GuideView, prefetch_pool, run_async
from tarkov_helper.ui.map_view import MapView, match_terms
from tarkov_helper.ui.style import ACCENT_HI, TEXT_DIM

PREFETCH_RAIDS = 3          # the current raid and the next two
KEY_REASONS = ("key",)


class GuideWindow(QWidget):
    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._drag_off: QPoint | None = None
        self._guard = False
        self._step_indices: list[int] = []     # list row -> raid.steps index
        self._prefetching = False
        self._prefetch_again = False
        self._last_prefetch_key = None
        self.setObjectName("guideWindow")
        self.setWindowTitle("Quest guide")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMinimumSize(420, 320)
        self.setStyleSheet(
            "GuideWindow QWidget#guideBody { background: transparent; }"
            "GuideWindow QListWidget { background: rgba(10,10,10,200); }")
        self._geom_timer = QTimer(self)
        self._geom_timer.setSingleShot(True)
        self._geom_timer.setInterval(600)
        self._geom_timer.timeout.connect(self.state.save_settings)
        self._prefetch_timer = QTimer(self)
        self._prefetch_timer.setSingleShot(True)
        self._prefetch_timer.setInterval(400)
        self._prefetch_timer.timeout.connect(self.prefetch_now)

        # ---- title bar
        self.header = QWidget()
        self.header.setObjectName("guideHeader")
        self.title_lbl = QLabel("No route")
        self.title_lbl.setObjectName("title")
        self.prev_btn = QPushButton("◀")
        self.next_btn = QPushButton("▶")
        self.close_btn = QPushButton("×")
        for b in (self.prev_btn, self.next_btn, self.close_btn):
            b.setFixedWidth(28)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.prev_btn.setToolTip("Previous raid")
        self.next_btn.setToolTip("Next raid")
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(8, 4, 6, 4)
        hl.addWidget(self.title_lbl, 1)
        hl.addWidget(self.prev_btn)
        hl.addWidget(self.next_btn)
        hl.addWidget(self.close_btn)

        # ---- body
        self.steps = QListWidget()
        self.steps.setWordWrap(True)
        self.steps.setMinimumWidth(150)
        self.guide_view = GuideView(state.media)
        self.map_view = MapView(state.media)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.guide_view, "Guide")
        self.tabs.addTab(self.map_view, "Map")
        self.hint = QLabel("Esc closes · Up/Down changes step")
        self.hint.setObjectName("dim")
        self.hint.setWordWrap(True)
        self.grip = QSizeGrip(self)

        split = QSplitter()
        split.addWidget(self.steps)
        split.addWidget(self.tabs)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        split.setSizes([220, 520])
        self.split = split

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(4)
        lay.addWidget(self.header)
        lay.addWidget(split, 1)
        foot = QHBoxLayout()
        foot.addWidget(self.hint)
        foot.addStretch(1)
        foot.addWidget(self.grip)
        lay.addLayout(foot)

        self.prev_btn.clicked.connect(lambda: state.set_current_raid(state.current_raid_index - 1))
        self.next_btn.clicked.connect(lambda: state.set_current_raid(state.current_raid_index + 1))
        self.close_btn.clicked.connect(self.hide)
        self.steps.currentRowChanged.connect(self._on_row)
        state.route_changed.connect(self.refresh)
        state.current_raid_changed.connect(self.refresh)
        state.progress_changed.connect(self._refresh_marks)
        state.settings_changed.connect(self.apply_settings)

        self._loaded_map: tuple[int, str] | None = None
        self.apply_settings()
        self.refresh()

    # ----------------------------------------------------------- settings
    @property
    def media(self):
        return self.state.media

    def apply_settings(self) -> None:
        from tarkov_helper.ui import screens
        s = self.state.settings
        g = s.guide_geometry
        if g and len(g) == 4 and screens.rect_visible(g):
            self.setGeometry(*g)
        else:
            self.place_default()
        self.setWindowOpacity(max(0.3, min(1.0, s.guide_opacity)))

    def place_default(self) -> None:
        """Right ~45% of the game screen."""
        from tarkov_helper.ui import screens
        avail = screens.game_screen(self.state.settings).availableGeometry()
        margin = 24
        w = max(self.minimumWidth(), int(avail.width() * 0.45) - margin)
        h = max(self.minimumHeight(), avail.height() - 2 * margin)
        self.setGeometry(avail.right() - w - margin + 1, avail.y() + margin, w, h)

    def remember_geometry(self) -> None:
        g = self.geometry()
        self.state.settings.guide_geometry = [g.x(), g.y(), g.width(), g.height()]
        self._geom_timer.start()

    # ---------------------------------------------------------- behaviour
    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show_guide()

    def show_guide(self, step_index: int | None = None) -> None:
        """Show without taking keyboard focus from the game. ``step_index`` = index into raid.steps."""
        self.refresh()
        if step_index is not None and step_index >= 0:
            self.select_step(step_index)
        self.show()
        self.raise_()

    def select_step(self, step_index: int) -> None:
        if step_index in self._step_indices:
            self.steps.setCurrentRow(self._step_indices.index(step_index))

    def current_step_index(self) -> int | None:
        row = self.steps.currentRow()
        return self._step_indices[row] if 0 <= row < len(self._step_indices) else None

    # ------------------------------------------------------------ content
    def _step_label(self, raid, idx: int) -> str:
        st = raid.steps[idx]
        mark = "✓ " if self.state.step_is_done(raid, idx) else ""
        txt = f"{mark}{st.text}"
        if st.kind == "objective" and st.task_name:
            txt += f"  [{st.task_name}]"
        if st.zone:
            txt += f"\n   @ {st.zone}"
        return txt

    def _ordered_steps(self, raid) -> list[int]:
        obj = [i for i, s in enumerate(raid.steps) if s.kind == "objective"]
        rest = [i for i, s in enumerate(raid.steps) if s.kind != "objective"]
        return obj + rest

    def refresh(self) -> None:
        st = self.state
        raid = st.current_raid
        n = len(st.route)
        self.prev_btn.setEnabled(st.current_raid_index > 0)
        self.next_btn.setEnabled(st.current_raid_index < n - 1)
        prev_idx = self.current_step_index()
        prev_raid = getattr(self, "_raid_index", None)
        self._guard = True
        try:
            self.steps.clear()
            self._step_indices = []
            if raid is None:
                self.title_lbl.setText("No route")
            else:
                self.title_lbl.setText(f"Raid {raid.index}/{n} — {raid.map_name}")
                for idx in self._ordered_steps(raid):
                    step = raid.steps[idx]
                    item = QListWidgetItem(self._step_label(raid, idx))
                    if step.kind != "objective":
                        item.setForeground(QColor(TEXT_DIM))
                    self.steps.addItem(item)
                    self._step_indices.append(idx)
        finally:
            self._guard = False
        self._raid_index = raid.index if raid else None
        if raid is not None and self._step_indices:
            keep = prev_idx if (prev_idx in self._step_indices and prev_raid == self._raid_index) else None
            self.steps.setCurrentRow(self._step_indices.index(keep) if keep is not None else 0)
        else:
            self._on_row(-1)
        self._prefetch_timer.start()

    def _refresh_marks(self) -> None:
        raid = self.state.current_raid
        if raid is None or len(self._step_indices) != len(raid.steps):
            return
        self._guard = True
        try:
            for row, idx in enumerate(self._step_indices):
                self.steps.item(row).setText(self._step_label(raid, idx))
        finally:
            self._guard = False

    def key_names(self, raid) -> list[str]:
        """Names of keys the raid needs (bring list reason 'key', plus objective required keys)."""
        names = [b.item.name for b in raid.bring if b.reason in KEY_REASONS]
        tasks = self.state.snapshot.task_by_id()
        for step in raid.steps:
            t = tasks.get(step.task_id or "")
            if t is None:
                continue
            for o in t.objectives:
                if step.objective_id and o.id != step.objective_id:
                    continue
                for group in o.required_keys:
                    names += [r.name for r in group]
        return list(dict.fromkeys(n for n in names if n))

    def zone_names(self, raid, step_index: int | None) -> list[str]:
        """Zones of the selected step (or of all objective steps if none is selected)."""
        tasks = self.state.snapshot.task_by_id()
        steps = [raid.steps[step_index]] if step_index is not None else \
            [s for s in raid.steps if s.kind == "objective"]
        out: list[str] = []
        for step in steps:
            if step.zone:
                out.append(step.zone)
            t = tasks.get(step.task_id or "")
            if t is not None:
                for o in t.objectives:
                    if step.objective_id and o.id != step.objective_id:
                        continue
                    out += o.zones
        return list(dict.fromkeys(z for z in out if z))

    def _on_row(self, row: int) -> None:
        if self._guard:
            return
        st = self.state
        raid = st.current_raid
        idx = self._step_indices[row] if 0 <= row < len(self._step_indices) else None
        if self.guide_view.media is not st.media:
            self.guide_view.set_media(st.media)
            self.map_view.set_media(st.media)
            self._loaded_map = None
        if raid is None:
            self.guide_view.set_intro("")
            self.guide_view.set_task(None)
            self.map_view.clear()
            self._loaded_map = None
            return
        # ---- map
        names = self.key_names(raid) + self.zone_names(raid, idx)
        want = (raid.index, raid.map)
        if self._loaded_map != want:
            self._loaded_map = want
            self.map_view.highlight_terms = match_terms(names)
            self.map_view.load_map(raid.map)
        else:
            self.map_view.set_highlights(names)
        # ---- guide
        if idx is None:
            self.guide_view.set_intro("")
            self.guide_view.set_task(None)
            return
        step = raid.steps[idx]
        intro = f"<b style='font-size:15px'>{_esc(step.text)}</b>"
        if step.zone:
            intro += f"<br><span style='color:{ACCENT_HI}'>Zone: {_esc(step.zone)}</span>"
        if step.tip:
            intro += f"<br><span style='color:{TEXT_DIM}'>{_esc(step.tip)}</span>"
        self.guide_view.set_intro(intro)
        task = st.snapshot.task_by_id().get(step.task_id or "")
        if task is None:
            self.guide_view.set_task(None)
            self.guide_view.browser.setHtml(
                f"<p style='color:{TEXT_DIM}'>This step is not tied to a quest, so there is no wiki guide.</p>")
            return
        w = st.wiki.get(task.id)
        self.guide_view.set_task(task.id, (w.title if w and w.title else task.name), task=task,
                                 objective_id=step.objective_id, wiki_url=task.wiki_link or (w.url if w else ""))

    # ----------------------------------------------------------- prefetch
    def prefetch_targets(self) -> tuple[list[tuple[str, str]], list[str]]:
        st = self.state
        quests: list[tuple[str, str]] = []
        maps: list[str] = []
        tasks = st.snapshot.task_by_id()
        for raid in st.route[st.current_raid_index: st.current_raid_index + PREFETCH_RAIDS]:
            if raid.map and raid.map not in maps:
                maps.append(raid.map)
            for tid in raid.task_ids:
                t = tasks.get(tid)
                if t is None:
                    continue
                w = st.wiki.get(tid)
                pair = (tid, w.title if w and w.title else t.name)
                if pair not in quests:
                    quests.append(pair)
        return quests, maps

    def prefetch_now(self) -> None:
        """Warm the media cache for the next raids on a low-priority thread (one at a time)."""
        media = self.state.media
        if media is None or not self.state.route:
            return
        if self._prefetching:
            self._prefetch_again = True
            return
        quests, maps = self.prefetch_targets()
        key = (tuple(quests), tuple(maps))
        if key == self._last_prefetch_key or not (quests or maps):
            return
        self._last_prefetch_key = key
        self._prefetching = True

        def done(_result, _error):
            self._prefetching = False
            if self._prefetch_again:
                self._prefetch_again = False
                self._prefetch_timer.start()

        run_async(self, lambda: media.prefetch(quests, maps), done, pool=prefetch_pool())

    # ------------------------------------------------------ keys, painting
    def keyPressEvent(self, ev) -> None:
        k = ev.key()
        if k == Qt.Key.Key_Escape:
            self.hide()
        elif k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            row = self.steps.currentRow() + (1 if k == Qt.Key.Key_Down else -1)
            if 0 <= row < self.steps.count():
                self.steps.setCurrentRow(row)
        else:
            super().keyPressEvent(ev)
            return
        ev.accept()

    def paintEvent(self, _ev) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(14, 14, 14, 240))
        p.setPen(QColor(154, 136, 102, 220))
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


def _esc(text: str) -> str:
    import html
    return html.escape(text or "")
