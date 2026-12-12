"""Route tab: raid chips on top, bring row, then a grid of quest cards. Owner: UI worker."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from tarkov_helper.ui.common import RefreshMixin
from tarkov_helper.ui.style import trader_color, trader_label
from tarkov_helper.ui.task_cards import (
    CardGrid, ClickLabel, FlowLayout, QuestCard, QuestGroup, active_groups, bring_chip, chip_row,
    make_chip, map_display_name, raid_groups,
)

VIEW_RAID = "raid"
VIEW_ALL = "all"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


class RouteTab(QWidget, RefreshMixin):
    show_card_requested = Signal()
    guide_requested = Signal(int)    # raid.steps index of the step to open, or -1
    fir_requested = Signal()         # user clicked the found-in-raid line

    def __init__(self, state, parent=None):
        super().__init__(parent)
        self.state = state
        self._init_refresh()
        self.view_mode = VIEW_RAID
        self.raid_chips: list[QPushButton] = []
        self.cards: list[QuestCard] = []
        self.grids: list[CardGrid] = []

        # ---- raid strip
        self.strip = QWidget()
        self.strip_layout = FlowLayout(self.strip, 6, 6)
        self.chip_group = QButtonGroup(self)
        self.chip_group.setExclusive(True)
        self.prev_btn = QPushButton("◀")
        self.next_btn = QPushButton("▶")
        for b in (self.prev_btn, self.next_btn):
            b.setFixedWidth(30)
        self.prev_btn.setToolTip("Previous raid")
        self.next_btn.setToolTip("Next raid")
        strip_row = QHBoxLayout()
        strip_row.addWidget(self.prev_btn, 0, Qt.AlignmentFlag.AlignTop)
        strip_row.addWidget(self.strip, 1)
        strip_row.addWidget(self.next_btn, 0, Qt.AlignmentFlag.AlignTop)

        # ---- raid header
        self.title = QLabel("No route")
        self.title.setObjectName("bigTitle")
        self.title.setWordWrap(True)
        self.subtitle = QLabel("")
        self.subtitle.setObjectName("dim")
        self.subtitle.setWordWrap(True)
        self.view_this_btn = QPushButton("This raid")
        self.view_all_btn = QPushButton("All active quests")
        self.view_group = QButtonGroup(self)
        for b in (self.view_this_btn, self.view_all_btn):
            b.setObjectName("seg")
            b.setCheckable(True)
            self.view_group.addButton(b)
        self.view_this_btn.setChecked(True)
        self.guide_btn = QPushButton("Guide")
        self.guide_btn.setToolTip("Open the quest guide + map popup on this raid's first quest")
        self.card_btn = QPushButton("Show raid card")
        self.replan_btn = QPushButton("Re-plan")
        self.replan_btn.setObjectName("primary")

        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self.title)
        titles.addWidget(self.subtitle)
        head = QHBoxLayout()
        head.addLayout(titles, 1)
        seg = QHBoxLayout()
        seg.setSpacing(0)
        seg.addWidget(self.view_this_btn)
        seg.addWidget(self.view_all_btn)
        head.addLayout(seg)
        head.addSpacing(8)
        head.addWidget(self.guide_btn)
        head.addWidget(self.card_btn)
        head.addWidget(self.replan_btn)

        # ---- bring row
        self.bring_box = QWidget()
        bl = QHBoxLayout(self.bring_box)
        bl.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel("Bring")
        lbl.setObjectName("sectionTitle")
        bl.addWidget(lbl, 0, Qt.AlignmentFlag.AlignTop)
        self.bring_holder = QVBoxLayout()
        self.bring_holder.setContentsMargins(0, 0, 0, 0)
        bl.addLayout(self.bring_holder, 1)
        self.bring_chips: list[QLabel] = []

        # ---- scrolling body
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 4, 6, 4)
        self.body_layout.setSpacing(10)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(self.body)

        self.empty = QLabel("")
        self.empty.setObjectName("dim")
        self.empty.setWordWrap(True)

        lay = QVBoxLayout(self)
        lay.setSpacing(8)
        lay.addLayout(strip_row)
        lay.addLayout(head)
        lay.addWidget(self.bring_box)
        lay.addWidget(self.empty)
        lay.addWidget(self.scroll, 1)

        self.replan_btn.clicked.connect(self.state.replan)
        self.card_btn.clicked.connect(self.show_card_requested)
        self.guide_btn.clicked.connect(self._open_guide)
        self.prev_btn.clicked.connect(lambda: state.set_current_raid(state.current_raid_index - 1))
        self.next_btn.clicked.connect(lambda: state.set_current_raid(state.current_raid_index + 1))
        self.view_this_btn.clicked.connect(lambda: self.set_view(VIEW_RAID))
        self.view_all_btn.clicked.connect(lambda: self.set_view(VIEW_ALL))
        state.route_changed.connect(self.schedule_refresh)
        state.progress_changed.connect(self.schedule_refresh)
        state.current_raid_changed.connect(self.schedule_refresh)
        self.refresh()

    # ------------------------------------------------------------------ view
    def set_view(self, mode: str) -> None:
        self.view_mode = mode
        (self.view_all_btn if mode == VIEW_ALL else self.view_this_btn).setChecked(True)
        self.refresh()

    def _open_guide(self) -> None:
        raid = self.state.current_raid
        groups = raid_groups(self.state, raid)
        self.guide_requested.emit(groups[0].first_step if groups else -1)

    def _guide_for(self, task_id: str) -> None:
        st = self.state
        cur = st.current_raid
        order = ([st.current_raid_index] if cur else []) + [i for i in range(len(st.route))
                                                          if i != st.current_raid_index]
        for i in order:
            raid = st.route[i]
            for idx, step in enumerate(raid.steps):
                if step.task_id == task_id and step.kind == "objective":
                    if i != st.current_raid_index:
                        st.set_current_raid(i)
                    self.guide_requested.emit(idx)
                    return
        st.message.emit("That quest isn't in the planned route yet, so there's no guide step for it")

    def _on_raid_chip(self, i: int) -> None:
        self.state.set_current_raid(i)

    # --------------------------------------------------------------- refresh
    def refresh(self) -> None:
        st = self.state
        self._rebuild_chips()
        self.prev_btn.setEnabled(st.current_raid_index > 0)
        self.next_btn.setEnabled(st.current_raid_index < len(st.route) - 1)
        self.empty.setText("" if st.route else
                           "No route yet. Sync data and press Re-plan "
                           "(the planner may not be available yet).")
        self.empty.setVisible(not st.route)
        self._rebuild_body()

    def _rebuild_chips(self) -> None:
        st = self.state
        for b in self.raid_chips:
            self.chip_group.removeButton(b)
            self.strip_layout.removeWidget(b)
            b.setParent(None)
            b.deleteLater()
        self.raid_chips = []
        for i, raid in enumerate(st.route):
            n = len({s.task_id for s in raid.steps if s.kind == "objective" and s.task_id}) or len(raid.task_ids)
            b = QPushButton(f"{raid.index} {raid.map_name or 'Anywhere'} · {n}")
            b.setObjectName("chipBtn")
            b.setCheckable(True)
            b.setToolTip(f"Raid {raid.index}: {raid.map_name or 'anywhere'}, {_plural(n, 'quest')}")
            b.setChecked(i == st.current_raid_index)
            b.clicked.connect(lambda _c=False, i=i: self._on_raid_chip(i))
            self.chip_group.addButton(b)
            self.strip_layout.addWidget(b)
            self.raid_chips.append(b)
            b.show()

    def _clear_body(self) -> None:
        self.cards = []
        self.grids = []
        while self.body_layout.count():
            it = self.body_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _clear_bring(self) -> None:
        while self.bring_holder.count():
            it = self.bring_holder.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.bring_chips = []

    def _new_card(self, g: QuestGroup, show_guide: bool = True) -> QuestCard:
        c = QuestCard(g, show_guide)
        c.guide_clicked.connect(self._guide_for)
        self.cards.append(c)
        return c

    def _rebuild_body(self) -> None:
        self._clear_body()
        self._clear_bring()
        st = self.state
        raid = st.current_raid
        all_view = self.view_mode == VIEW_ALL
        self.bring_box.setVisible(not all_view and raid is not None and bool(raid.bring))
        self.guide_btn.setVisible(not all_view)
        self.card_btn.setVisible(not all_view)
        if all_view:
            self._build_all()
        else:
            self._build_raid(raid)
        self.body_layout.addStretch(1)

    def _build_raid(self, raid) -> None:
        if raid is None:
            self.title.setText("No route")
            self.subtitle.setText("")
            return
        st = self.state
        groups = raid_groups(st, raid)
        left = sum(1 for g in groups for r in g.rows if not r.done)
        self.title.setText(f"Raid {raid.index} — {raid.map_name or 'Anywhere'}")
        self.subtitle.setText(f"{_plural(len(groups), 'quest')} · {left} objective{'' if left == 1 else 's'} left")

        if raid.bring:
            self.bring_chips = [bring_chip(b) for b in raid.bring]
            self.bring_holder.addWidget(chip_row(self.bring_chips))

        grid = CardGrid()
        grid.set_cards([self._new_card(g) for g in groups])
        self.grids.append(grid)
        self.body_layout.addWidget(grid)

        # turn-ins, grouped by trader
        tasks = st.snapshot.task_by_id()
        by_trader: dict[str, list[str]] = {}
        loose: list[str] = []
        for s in raid.steps:
            if s.kind != "turnin":
                continue
            t = tasks.get(s.task_id or "")
            if t is not None:
                by_trader.setdefault(t.trader, []).append(s.task_name or t.name)
            else:
                loose.append(s.text)
        chips = [make_chip(f"{trader_label(tr)}: {', '.join(names)}", "trader", color=trader_color(tr))
                 for tr, names in by_trader.items()]
        chips += [make_chip(t, "plain") for t in loose]
        self.turnin_chips = chips
        if chips:
            self._section("Turn in after the raid", chip_row(chips))

        collect = [s.text for s in raid.steps if s.kind == "collect"]
        self.collect_lbl = None
        if collect:
            lbl = ClickLabel("; ".join(collect))
            lbl.setWordWrap(True)
            lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            lbl.setToolTip("Click to open the Found-in-raid items tab")
            lbl.clicked.connect(self.fir_requested)
            self.collect_lbl = lbl
            self._section("Items to hand in (found in raid where marked)", lbl)

        notes = [n if n.upper().startswith(("NOTE", "WARNING")) else f"NOTE: {n}" for n in raid.notes]
        notes += ["NOTE: " + s.text for s in raid.steps if s.kind == "note"]
        self.notes_lbl = None
        if notes:
            lbl = QLabel("\n".join(notes))
            lbl.setObjectName("dim")
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.notes_lbl = lbl
            self.body_layout.addWidget(lbl)

    def _build_all(self) -> None:
        st = self.state
        groups = active_groups(st)
        self.title.setText("All active quests")
        self.subtitle.setText(f"{_plural(len(groups), 'accepted quest')} still to do")
        by_map: dict[str, list[QuestGroup]] = {}
        for g in groups:
            by_map.setdefault(g.map, []).append(g)
        keys = sorted(by_map, key=lambda k: (k == "", -len(by_map[k]), k))
        self.map_headers: list[QLabel] = []
        if not groups:
            lbl = QLabel("No accepted quests in progress. Accept quests in game (or set them on the Quests tab).")
            lbl.setObjectName("dim")
            lbl.setWordWrap(True)
            self.body_layout.addWidget(lbl)
        for k in keys:
            hdr = QLabel(f"{map_display_name(st, k)} ({len(by_map[k])})")
            hdr.setObjectName("mapHeader")
            hdr.setWordWrap(True)
            self.map_headers.append(hdr)
            self.body_layout.addWidget(hdr)
            grid = CardGrid()
            grid.set_cards([self._new_card(g) for g in by_map[k]])
            self.grids.append(grid)
            self.body_layout.addWidget(grid)

    def _section(self, title: str, widget: QWidget) -> None:
        t = QLabel(title)
        t.setObjectName("sectionTitle")
        t.setWordWrap(True)
        self.body_layout.addWidget(t)
        self.body_layout.addWidget(widget)
