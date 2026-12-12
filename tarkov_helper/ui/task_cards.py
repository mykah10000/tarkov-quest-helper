"""Quest cards, flow layout and chips used by the Route tab and the raid card. Owner: UI worker.

``QuestGroup`` is a plain description of one quest (what to show); the widgets
are built from it. Ticking a row goes through AppState (same path as before),
so every view stays in sync.
"""
from __future__ import annotations

import html
from dataclasses import dataclass, field
from typing import Callable

from PySide6.QtCore import QMargins, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from tarkov_helper.models import BringItem, RaidPlan
from tarkov_helper.ui.style import TEXT_DIM, chip_style, trader_color, trader_label

MIN_COL_WIDTH = 340
MAX_COLUMNS = 4
CHIP_MAX_WIDTH = 360


# --------------------------------------------------------------------------- #
# Layout / small widgets
# --------------------------------------------------------------------------- #
class FlowLayout(QLayout):
    """Left-to-right layout that wraps onto new lines (height-for-width)."""

    def __init__(self, parent=None, h_spacing: int = 6, v_spacing: int = 6):
        super().__init__(parent)
        self._items: list = []
        self._h = h_spacing
        self._v = v_spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return self._do_layout(QRect(0, 0, w, 0), True)

    def setGeometry(self, rect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect: QRect, test_only: bool) -> int:
        m = self.contentsMargins()
        r = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = r.x(), r.y(), 0
        for it in self._items:
            if it.widget() is not None and it.widget().isHidden():
                continue
            sh = it.sizeHint()
            if x + sh.width() > r.right() + 1 and line_h > 0:
                x = r.x()
                y += line_h + self._v
                line_h = 0
            if not test_only:
                it.setGeometry(QRect(QPoint(x, y), sh))
            x += sh.width() + self._h
            line_h = max(line_h, sh.height())
        return y + line_h - rect.y() + m.top() + m.bottom()


def make_chip(text: str, kind: str = "item", tooltip: str = "", color: str | None = None) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet(chip_style(kind, color))
    if lbl.fontMetrics().horizontalAdvance(text) * 1.15 + 34 > CHIP_MAX_WIDTH:
        lbl.setWordWrap(True)      # very long names wrap instead of widening the window
        lbl.setFixedWidth(CHIP_MAX_WIDTH)
    lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    if tooltip:
        lbl.setToolTip(tooltip)
    return lbl


def chip_row(chips: list[QLabel]) -> QWidget:
    w = QWidget()
    fl = FlowLayout(w)
    for c in chips:
        fl.addWidget(c)
    return w


class ClickLabel(QLabel):
    clicked = Signal()

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(ev)


def bring_chip(b: BringItem) -> QLabel:
    name = f"{b.count}× {b.item.name}" if b.count != 1 else b.item.name
    if b.reason == "key":
        if b.owned:
            return make_chip("🔑 " + name, "key", "You own this key")
        return make_chip("⚠ " + name, "key", "You don't own this key yet. Buy or find it before the raid")
    return make_chip(name, "item", b.reason or "")


# --------------------------------------------------------------------------- #
# Data model for one quest card
# --------------------------------------------------------------------------- #
@dataclass
class RowSpec:
    text: str
    zone: str = ""
    done: bool = False
    progress: str = ""                 # "2/4"
    tick: Callable[[bool], None] | None = None


@dataclass
class QuestGroup:
    task_id: str
    name: str
    trader: str = ""
    status: str = "new"                # accepted | new | ready
    rows: list[RowSpec] = field(default_factory=list)
    keys: list[BringItem] = field(default_factory=list)
    tip: str = ""
    first_step: int | None = None      # raid.steps index of the first objective (for the guide)
    map: str = ""

    @property
    def done(self) -> bool:
        return bool(self.rows) and all(r.done for r in self.rows)


def status_for(state, task_id: str, ready: bool = False) -> str:
    if task_id in state.progress.started:
        return "ready" if ready else "accepted"
    return "new"


def status_text(g: QuestGroup) -> str:
    t = trader_label(g.trader)
    return {"accepted": "Accepted", "ready": f"Ready: turn in at {t}",
            "new": f"New — accept at {t}"}[g.status]


def _progress_text(state, obj) -> str:
    if obj is None or obj.count <= 1:
        return ""
    have = state.progress.objective_counts.get(obj.id)
    if have is None and obj.type != "shoot":
        return ""
    return f"{min(have or 0, obj.count)}/{obj.count}"


def raid_groups(state, raid: RaidPlan | None) -> list[QuestGroup]:
    """One group per quest that has objective steps in this raid (order of first appearance)."""
    if raid is None:
        return []
    tasks = state.snapshot.task_by_id()
    objs = {o.id: o for t in state.snapshot.tasks for o in t.objectives}
    groups: dict[str, QuestGroup] = {}
    for idx, step in enumerate(raid.steps):
        if step.kind != "objective" or not step.task_id:
            continue
        task = tasks.get(step.task_id)
        g = groups.get(step.task_id)
        if g is None:
            g = groups[step.task_id] = QuestGroup(
                step.task_id, step.task_name or (task.name if task else step.task_id),
                task.trader if task else "", status_for(state, step.task_id),
                first_step=idx, map=raid.map)
            g.keys = [b for b in raid.bring if b.reason == "key" and step.task_id in b.task_ids]
        if step.tip and not g.tip:
            g.tip = step.tip
        obj = objs.get(step.objective_id or "")
        g.rows.append(RowSpec(
            step.text, step.zone, state.step_is_done(raid, idx), _progress_text(state, obj),
            lambda checked, r=raid, i=idx: state.toggle_step(r, i, checked)))
    return list(groups.values())


def active_groups(state) -> list[QuestGroup]:
    """Every accepted, not completed/failed quest with all its remaining objectives."""
    p = state.progress
    maps = state.snapshot.map_by_name()
    out: list[QuestGroup] = []
    for task in state.snapshot.tasks:
        if task.id not in p.started or task.id in p.completed or task.id in p.failed:
            continue
        g = QuestGroup(task.id, task.name, task.trader, "accepted")
        counts: dict[str, int] = {}
        for o in task.objectives:
            if o.id in p.objectives_done:
                continue
            zone = ", ".join(o.zones)
            omaps = [maps[m].name if m in maps else m.replace("-", " ").title() for m in o.maps]
            where = zone or ", ".join(omaps)
            text = o.description + (" (optional)" if o.optional else "")
            g.rows.append(RowSpec(text, where, False, _progress_text(state, o),
                                  lambda checked, oid=o.id: state.set_objective_done(oid, checked)))
            for m in o.maps:
                counts[m] = counts.get(m, 0) + 1
        if not g.rows:
            g.status = "ready"
        primary = task.map or (max(counts, key=counts.get) if counts else "")
        g.map = primary if g.rows else ""
        out.append(g)
    return out


def map_display_name(state, key: str) -> str:
    if not key:
        return "Hand-ins / anywhere"
    m = state.snapshot.map_by_name().get(key)
    return m.name if m else key.replace("-", " ").title()


# --------------------------------------------------------------------------- #
# Widgets
# --------------------------------------------------------------------------- #
class ObjectiveRow(QWidget):
    """Checkbox + wrapped text (+ dim zone, kill progress)."""

    toggled = Signal(bool)

    def __init__(self, spec: RowSpec, parent=None):
        super().__init__(parent)
        self.spec = spec
        self.check = QCheckBox()
        self.check.setChecked(spec.done)
        self.check.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.label = ClickLabel()
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setText(self._html(spec))
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 1, 0, 1)
        lay.setSpacing(6)
        lay.addWidget(self.check, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.label, 1)
        self.label.clicked.connect(self.check.toggle)
        self.check.toggled.connect(self._on_toggled)

    @staticmethod
    def _html(spec: RowSpec) -> str:
        txt = html.escape(spec.text)
        if spec.progress:
            txt += f" <b>{html.escape(spec.progress)}</b>"
        if spec.done:
            txt = f"<span style='color:{TEXT_DIM}'><s>{txt}</s></span>"
        if spec.zone:
            txt += f" <span style='color:{TEXT_DIM}'>· {html.escape(spec.zone)}</span>"
        return txt

    def _on_toggled(self, checked: bool) -> None:
        self.toggled.emit(checked)
        if self.spec.tick:
            self.spec.tick(checked)


class QuestCard(QFrame):
    guide_clicked = Signal(str)       # task id

    def __init__(self, group: QuestGroup, show_guide: bool = True, parent=None):
        super().__init__(parent)
        self.group = group
        self.setObjectName("questCard")
        self.setProperty("done", "true" if group.done else "false")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        col = trader_color(group.trader)

        strip = QFrame()
        strip.setFixedWidth(5)
        strip.setStyleSheet(f"background: {col}; border-top-left-radius: 8px; border-bottom-left-radius: 8px;")

        body = QVBoxLayout()
        body.setContentsMargins(10, 8, 10, 8)
        body.setSpacing(5)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.trader_lbl = QLabel(trader_label(group.trader).upper())
        self.trader_lbl.setStyleSheet(f"color: {col}; font-size: 12px; font-weight: 700;")
        self.status_lbl = QLabel(status_text(group))
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        accent = {"accepted": "#7fae6a", "ready": "#e0c060", "new": "#f0b070"}[group.status]
        self.status_lbl.setStyleSheet(f"color: {accent}; font-size: 12px; font-weight: 600;")
        head.addWidget(self.trader_lbl, 0)
        head.addWidget(self.status_lbl, 1)
        body.addLayout(head)

        self.title_lbl = QLabel(group.name)
        self.title_lbl.setObjectName("cardTitle")
        self.title_lbl.setProperty("done", "true" if group.done else "false")
        self.title_lbl.setWordWrap(True)
        body.addWidget(self.title_lbl)

        self.rows: list[ObjectiveRow] = []
        for spec in group.rows:
            r = ObjectiveRow(spec)
            self.rows.append(r)
            body.addWidget(r)
        if not group.rows:
            none = QLabel("Nothing left here. Turn it in.")
            none.setObjectName("dim")
            none.setWordWrap(True)
            body.addWidget(none)

        self.key_chips: list[QLabel] = []
        if group.keys:
            self.key_chips = [bring_chip(b) for b in group.keys]
            body.addWidget(chip_row(self.key_chips))

        foot = QHBoxLayout()
        foot.setSpacing(6)
        self.tip_lbl = QLabel(group.tip)
        self.tip_lbl.setWordWrap(True)
        self.tip_lbl.setObjectName("dim")
        self.tip_lbl.setVisible(False)
        self.tip_btn: QPushButton | None = None
        if group.tip:
            self.tip_btn = QPushButton("Tip ▾")
            self.tip_btn.setObjectName("mini")
            self.tip_btn.setCheckable(True)
            self.tip_btn.setToolTip(group.tip)
            self.tip_btn.toggled.connect(self._toggle_tip)
            foot.addWidget(self.tip_btn)
        foot.addStretch(1)
        self.guide_btn = QPushButton("Guide")
        self.guide_btn.setObjectName("mini")
        self.guide_btn.setToolTip("Open the quest guide + map popup on this quest")
        self.guide_btn.setVisible(show_guide)
        self.guide_btn.clicked.connect(lambda: self.guide_clicked.emit(group.task_id))
        foot.addWidget(self.guide_btn)
        body.addLayout(foot)
        body.addWidget(self.tip_lbl)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(strip)
        outer.addLayout(body, 1)

    def _toggle_tip(self, on: bool) -> None:
        self.tip_lbl.setVisible(on)
        if self.tip_btn is not None:
            self.tip_btn.setText("Tip ▴" if on else "Tip ▾")


class CardGrid(QWidget):
    """Responsive grid of cards: 1-4 columns depending on the available width."""

    def __init__(self, parent=None, min_col_width: int = MIN_COL_WIDTH, max_cols: int = MAX_COLUMNS):
        super().__init__(parent)
        self.min_col_width = min_col_width
        self.max_cols = max_cols
        self._cards: list[QWidget] = []
        self._cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(10)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)

    @property
    def columns(self) -> int:
        return self._cols

    def columns_for_width(self, w: int) -> int:
        return max(1, min(self.max_cols, (w + 10) // (self.min_col_width + 10)))

    def cards(self) -> list[QWidget]:
        return list(self._cards)

    def set_cards(self, cards: list[QWidget]) -> None:
        for c in self._cards:
            self._grid.removeWidget(c)
            c.setParent(None)
            c.deleteLater()
        self._cards = list(cards)
        self._cols = 0
        self._reflow()

    def _reflow(self) -> None:
        cols = self.columns_for_width(self.width() if self.width() > 50 else 700)
        if cols == self._cols:
            return
        self._cols = cols
        for c in self._cards:
            self._grid.removeWidget(c)
        for i in range(max(self._grid.columnCount(), cols)):
            self._grid.setColumnStretch(i, 1 if i < cols else 0)
        for n, c in enumerate(self._cards):
            self._grid.addWidget(c, n // cols, n % cols, Qt.AlignmentFlag.AlignTop)
            c.show()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._reflow()
