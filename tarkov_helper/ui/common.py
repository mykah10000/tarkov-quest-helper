"""Small shared widgets/helpers for the UI. Owner: UI worker."""
from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QListWidget, QListWidgetItem

from tarkov_helper.models import BringItem, RaidPlan, RaidStep
from tarkov_helper.ui.style import TEXT_DIM


def fmt_rub(n: int | None) -> str:
    return "-" if n is None else f"{n:,} ₽".replace(",", " ")


class RefreshMixin:
    """Coalesces refresh requests into one deferred call (safe to trigger from
    inside signal handlers of widgets that refresh() would destroy)."""

    def _init_refresh(self) -> None:
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(0)
        self._refresh_timer.timeout.connect(self.refresh)

    def schedule_refresh(self, *_args) -> None:
        self._refresh_timer.start()

    def refresh(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError


def bring_text(b: BringItem) -> str:
    txt = f"{b.count}× {b.item.name}" if b.count != 1 else b.item.name
    if b.reason:
        txt += f"  ({b.reason})"
    if b.owned:
        txt += "  ✓ owned"
    return txt


def step_text(step: RaidStep, number: int | None = None) -> str:
    txt = step.text
    if step.task_name:
        txt += f"  [{step.task_name}]"
    return f"{number}. {txt}" if number is not None else txt


def handin_line(raid: RaidPlan) -> str:
    """Short 'collect / hand in' summary built from collect/turnin steps."""
    parts = [s.text for s in raid.steps if s.kind in ("collect", "turnin")]
    return "; ".join(parts)


class StepListWidget(QListWidget):
    """Checkable list of a raid's steps, wired to AppState."""

    def __init__(self, state, show_tips: bool = True, parent=None):
        super().__init__(parent)
        self.state = state
        self.show_tips = show_tips
        self._raid: RaidPlan | None = None
        self._guard = False
        self.setWordWrap(True)
        self.setAlternatingRowColors(True)
        self.itemChanged.connect(self._on_item_changed)

    def set_raid(self, raid: RaidPlan | None) -> None:
        self._guard = True
        try:
            self.clear()
            self._raid = raid
            if raid is None:
                return
            n = 0
            for idx, step in enumerate(raid.steps):
                if step.kind != "note":
                    n += 1
                text = step_text(step, n if step.kind != "note" else None)
                if step.kind == "note":
                    text = "NOTE: " + step.text
                if self.show_tips and step.tip:
                    text += f"\n   tip: {step.tip}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, idx)
                if step.tip:
                    item.setToolTip(step.tip)
                if step.kind == "note":
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsUserCheckable)
                    item.setForeground(QColor(TEXT_DIM))
                else:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    done = self.state.step_is_done(raid, idx)
                    item.setCheckState(Qt.CheckState.Checked if done else Qt.CheckState.Unchecked)
                    if done:
                        item.setForeground(QColor(TEXT_DIM))
                self.addItem(item)
        finally:
            self._guard = False

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._guard or self._raid is None:
            return
        idx = item.data(Qt.ItemDataRole.UserRole)
        if idx is None or self._raid.steps[idx].kind == "note":
            return
        self.state.toggle_step(self._raid, idx, item.checkState() == Qt.CheckState.Checked)
