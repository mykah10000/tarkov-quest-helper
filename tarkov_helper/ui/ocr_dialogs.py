"""PySide6 dialogs for OCR: region calibration and result confirmation. Self-contained."""
from __future__ import annotations

from typing import Any

import numpy as np
from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

DEFAULT_REGION_NAMES = ["level", "roubles", "trader_tasks"]


def to_qimage(img: Any) -> QImage:
    """QImage or BGR/RGB(A) numpy array -> QImage (deep copy). Arrays are treated as BGR."""
    if isinstance(img, QImage):
        return img
    arr = np.ascontiguousarray(img)
    h, w = arr.shape[:2]
    if arr.ndim == 2:
        qi = QImage(arr.data, w, h, w, QImage.Format.Format_Grayscale8)
    elif arr.shape[2] == 4:
        qi = QImage(arr.data, w, h, w * 4, QImage.Format.Format_ARGB32)
    else:
        qi = QImage(arr.data, w, h, w * 3, QImage.Format.Format_BGR888)
    return qi.copy()


class _RegionCanvas(QWidget):
    def __init__(self, image: QImage, owner: "RegionCalibrationDialog"):
        super().__init__()
        self.image = image
        self.owner = owner
        self._drag_start: QPoint | None = None
        self._drag_now: QPoint | None = None
        self.setMouseTracking(False)
        self.setMinimumSize(320, 180)

    # geometry: image is scaled to fit and centered
    def _scale(self) -> float:
        iw, ih = max(1, self.image.width()), max(1, self.image.height())
        return min(self.width() / iw, self.height() / ih)

    def _origin(self) -> tuple[float, float]:
        s = self._scale()
        return ((self.width() - self.image.width() * s) / 2, (self.height() - self.image.height() * s) / 2)

    def widget_to_image(self, p: QPoint) -> tuple[int, int]:
        s, (ox, oy) = self._scale(), self._origin()
        x = min(max(int(round((p.x() - ox) / s)), 0), self.image.width())
        y = min(max(int(round((p.y() - oy) / s)), 0), self.image.height())
        return x, y

    def image_to_widget_rect(self, r: list[int]) -> QRect:
        s, (ox, oy) = self._scale(), self._origin()
        return QRect(int(ox + r[0] * s), int(oy + r[1] * s), int(r[2] * s), int(r[3] * s))

    def mousePressEvent(self, e):
        self._drag_start = self._drag_now = e.position().toPoint()

    def mouseMoveEvent(self, e):
        if self._drag_start is not None:
            self._drag_now = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):
        if self._drag_start is None:
            return
        a = self.widget_to_image(self._drag_start)
        b = self.widget_to_image(e.position().toPoint())
        self._drag_start = self._drag_now = None
        x, y = min(a[0], b[0]), min(a[1], b[1])
        w, h = abs(a[0] - b[0]), abs(a[1] - b[1])
        if w >= 2 and h >= 2:
            self.owner.set_region(self.owner.current_name(), [x, y, w, h])
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        s, (ox, oy) = self._scale(), self._origin()
        p.drawImage(QRect(int(ox), int(oy), int(self.image.width() * s), int(self.image.height() * s)), self.image)
        colors = [QColor("#ff5050"), QColor("#50ff50"), QColor("#50a0ff"), QColor("#ffd050")]
        for i, (name, r) in enumerate(self.owner.regions.items()):
            p.setPen(QPen(colors[i % len(colors)], 2))
            rect = self.image_to_widget_rect(r)
            p.drawRect(rect)
            p.drawText(rect.topLeft() + QPoint(3, 13), name)
        if self._drag_start is not None and self._drag_now is not None:
            p.setPen(QPen(QColor("white"), 1, Qt.PenStyle.DashLine))
            p.drawRect(QRect(self._drag_start, self._drag_now).normalized())


class RegionCalibrationDialog(QDialog):
    """Drag a rectangle per named region on a screenshot.

    ``regions()`` returns name -> [x, y, w, h] in ORIGINAL screenshot pixels.
    Screenshot pixel coordinates equal screen pixels only for a full-monitor
    capture of monitor 1 (origin 0,0); callers add the monitor offset otherwise.
    """

    def __init__(self, screenshot: Any, region_names: list[str] | None = None,
                 initial: dict[str, list[int]] | None = None, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Calibrate OCR regions")
        self.image = to_qimage(screenshot)
        self.names = list(region_names or DEFAULT_REGION_NAMES)
        self.regions: dict[str, list[int]] = {k: list(v) for k, v in (initial or {}).items() if k in self.names}
        self.combo = QComboBox()
        self.combo.addItems(self.names)
        self.canvas = _RegionCanvas(self.image, self)
        self.info = QLabel("Pick a region, then drag a rectangle on the screenshot.")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        top = QHBoxLayout()
        top.addWidget(QLabel("Region:"))
        top.addWidget(self.combo)
        top.addWidget(self.info, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.canvas, 1)
        lay.addWidget(buttons)
        self.resize(QSize(900, 560))
        self._refresh_info()

    def current_name(self) -> str:
        return self.combo.currentText()

    def set_region(self, name: str, rect: list[int]) -> None:
        self.regions[name] = [int(v) for v in rect]
        self._refresh_info()
        self.canvas.update()

    def _refresh_info(self) -> None:
        done = ", ".join(f"{k}={v}" for k, v in self.regions.items())
        self.info.setText(done or "No regions set yet.")

    def get_regions(self) -> dict[str, list[int]]:
        return {k: list(v) for k, v in self.regions.items()}


class OcrConfirmDialog(QDialog):
    """Confirm OCR results before applying them.

    Profile mode: ``OcrConfirmDialog.for_profile(level, roubles)`` -> ``result()``
    returns {"level": int, "roubles": int}.
    Matches mode: ``OcrConfirmDialog.for_matches(matches, snapshot=None)`` ->
    ``result()`` returns the list of checked ObjectiveMatch (edited counts applied).
    """

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Confirm OCR results")
        self._mode = ""
        self._lay = QVBoxLayout(self)
        self._buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)

    @classmethod
    def for_profile(cls, level: int | None, roubles: int | None, parent: QWidget | None = None) -> "OcrConfirmDialog":
        d = cls(parent)
        d._mode = "profile"
        d.level_spin = QSpinBox()
        d.level_spin.setRange(1, 79)
        d.level_spin.setValue(level or 1)
        d.roubles_spin = QSpinBox()
        d.roubles_spin.setRange(0, 2_000_000_000)
        d.roubles_spin.setGroupSeparatorShown(True)
        d.roubles_spin.setValue(roubles or 0)
        form = QFormLayout()
        form.addRow("Level" + ("" if level else " (not read)"), d.level_spin)
        form.addRow("Roubles" + ("" if roubles is not None else " (not read)"), d.roubles_spin)
        d._lay.addLayout(form)
        d._lay.addWidget(d._buttons)
        return d

    @classmethod
    def for_matches(cls, matches: list, snapshot: Any = None, parent: QWidget | None = None) -> "OcrConfirmDialog":
        d = cls(parent)
        d._mode = "matches"
        d._matches = list(matches)
        tasks = snapshot.task_by_id() if snapshot is not None else {}
        objs = {o.id: o for t in snapshot.tasks for o in t.objectives} if snapshot is not None else {}
        headers = ["Apply", "OCR line", "Objective", "Task", "Current", "Total", "Score"]
        d.table = QTableWidget(len(matches), len(headers))
        d.table.setHorizontalHeaderLabels(headers)
        d._checks: list[QCheckBox] = []
        d._spins: list[QSpinBox] = []
        for r, m in enumerate(matches):
            chk = QCheckBox()
            chk.setChecked(True)
            d._checks.append(chk)
            d.table.setCellWidget(r, 0, chk)
            obj = objs.get(m.objective_id)
            task = tasks.get(m.task_id)
            d.table.setItem(r, 1, QTableWidgetItem(m.line))
            d.table.setItem(r, 2, QTableWidgetItem(obj.description if obj else (getattr(m, "description", "") or m.objective_id)))
            d.table.setItem(r, 3, QTableWidgetItem(task.name if task else m.task_id))
            spin = QSpinBox()
            spin.setRange(0, max(m.total, 1))
            spin.setValue(m.current)
            d._spins.append(spin)
            d.table.setCellWidget(r, 4, spin)
            d.table.setItem(r, 5, QTableWidgetItem(str(m.total)))
            d.table.setItem(r, 6, QTableWidgetItem(f"{m.score:.2f}"))
        d.table.resizeColumnsToContents()
        d._lay.addWidget(d.table)
        d._lay.addWidget(d._buttons)
        d.resize(900, 360)
        return d

    def result_values(self) -> Any:
        if self._mode == "profile":
            return {"level": self.level_spin.value(), "roubles": self.roubles_spin.value()}
        out = []
        for chk, spin, m in zip(self._checks, self._spins, self._matches):
            if chk.isChecked():
                out.append(type(m)(**{**m.__dict__, "current": spin.value()}))
        return out


# --------------------------------------------------------------------------- #
# Traders screen confirmation
# --------------------------------------------------------------------------- #
def qimage_to_array(img: QImage) -> np.ndarray:
    """QImage -> contiguous BGR uint8 array (same channel order as capture_screen)."""
    q = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h, bpl = q.width(), q.height(), q.bytesPerLine()
    buf = np.frombuffer(q.constBits(), np.uint8, count=bpl * h).reshape(h, bpl)
    rgb = buf[:, : w * 3].reshape(h, w, 3)
    return np.ascontiguousarray(rgb[:, :, ::-1])


class TradersScreenDialog(QDialog):
    """Confirm what was read from the Traders screen.

    One row each for Level / Roubles / Dollars / Euros and one per trader
    (loyalty level + locked state). Every value has a checkbox (ticked when
    the OCR confidence is high enough), the value read (editable) and the
    value currently saved. ``result_values()`` returns only the ticked items:
    ``{"level": int, "roubles": int, "dollars": int, "euros": int,
    "trader_levels": {trader: ll}, "locked": {trader: bool}}``.
    """

    COLS = ["Item", "Apply", "Read", "Saved now", "Apply", "Read", "Saved now"]
    MONEY = (("level", "Level", 1, 79), ("roubles", "Roubles", 0, 2_000_000_000),
             ("dollars", "Dollars", 0, 2_000_000_000), ("euros", "Euros", 0, 2_000_000_000))

    def __init__(self, read, profile, image: Any = None, parent: QWidget | None = None):
        super().__init__(parent)
        from tarkov_helper.tracking.trader_screen import TICK_CONFIDENCE, TRADERS
        self.setWindowTitle("Confirm Traders screen read")
        self.read, self.profile = read, profile
        self._tick = TICK_CONFIDENCE
        self.checks: dict[str, QCheckBox] = {}
        self.spins: dict[str, QSpinBox] = {}
        self.state_combos: dict[str, QComboBox] = {}

        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels(["Item", "Apply", "Read", "Saved now",
                                              "Apply state", "Read state", "Saved state"])
        self.table.verticalHeader().setVisible(False)

        for key, label, lo, hi in self.MONEY:
            value = getattr(read, key)
            conf = read.confidence.get(key, 0.0)
            row = self._new_row(label if value is not None else f"{label} (not read)")
            chk, spin = self._value_cell(row, key, value, lo, hi, getattr(profile, key), conf)
        for trader in TRADERS:
            tr = read.traders.get(trader)
            name = trader.capitalize() + ("" if tr else " (not found)")
            row = self._new_row(name)
            ll = tr.ll if tr else None
            self._value_cell(row, f"ll:{trader}", ll, 1, 4, profile.trader_level(trader),
                             tr.ll_confidence if tr else 0.0, saved_col=3, chk_col=1, read_col=2)
            combo = QComboBox()
            combo.addItems(["Unlocked", "Locked", "(not read)"])
            unlocked = tr.unlocked if tr else None
            combo.setCurrentIndex(2 if unlocked is None else (0 if unlocked else 1))
            chk = QCheckBox()
            chk.setChecked(unlocked is not None and tr.unlocked_confidence >= self._tick)
            self.checks[f"lock:{trader}"] = chk
            self.state_combos[trader] = combo
            self.table.setCellWidget(row, 4, chk)
            self.table.setCellWidget(row, 5, combo)
            self.table.setItem(row, 6, self._ro("Locked" if trader in profile.locked_traders else "Unlocked"))
        self.table.resizeColumnsToContents()

        self.thumb = QLabel()
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        if image is not None:
            self.thumb.setPixmap(self._thumbnail(image, 520))
        notes = QLabel("\n".join(read.warnings[:6]) or "Untick anything that looks wrong. "
                       "Values with low OCR confidence start unticked.")
        notes.setWordWrap(True)
        notes.setObjectName("dim")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Apply ticked")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        left = QVBoxLayout()
        left.addWidget(self.thumb)
        left.addWidget(notes)
        left.addStretch(1)
        top = QHBoxLayout()
        top.addLayout(left)
        top.addWidget(self.table, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(buttons)
        self.resize(1240, 720)

    # ------------------------------------------------------------- building
    @staticmethod
    def _ro(text: str) -> QTableWidgetItem:
        it = QTableWidgetItem(text)
        it.setFlags(Qt.ItemFlag.ItemIsEnabled)
        return it

    def _new_row(self, label: str) -> int:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, self._ro(label))
        return row

    def _value_cell(self, row: int, key: str, value, lo: int, hi: int, saved, conf: float,
                    saved_col: int = 3, chk_col: int = 1, read_col: int = 2):
        chk = QCheckBox()
        chk.setChecked(value is not None and conf >= self._tick)
        spin = QSpinBox()
        spin.setRange(lo, hi)
        spin.setGroupSeparatorShown(True)
        spin.setValue(int(value if value is not None else saved))
        self.checks[key] = chk
        self.spins[key] = spin
        self.table.setCellWidget(row, chk_col, chk)
        self.table.setCellWidget(row, read_col, spin)
        self.table.setItem(row, saved_col, self._ro(f"{int(saved):,}"))
        if value is None:
            spin.setEnabled(False)
        return chk, spin

    def _thumbnail(self, image: Any, width: int) -> QPixmap:
        qi = to_qimage(image)
        scale = width / max(1, qi.width())
        pm = QPixmap.fromImage(qi).scaled(width, max(1, int(qi.height() * scale)),
                                          Qt.AspectRatioMode.IgnoreAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation)
        p = QPainter(pm)
        def draw(box, color: str):
            if not box:
                return
            p.setPen(QPen(QColor(color), 2))
            p.drawRect(QRect(int(box[0] * scale), int(box[1] * scale),
                             int((box[2] - box[0]) * scale), int((box[3] - box[1]) * scale)))
        for key, box in self.read.boxes.items():
            draw(box, "#50ff50" if self.read.confidence.get(key, 0) >= self._tick else "#ffb040")
        for tr in self.read.traders.values():
            draw(tr.box, "#50a0ff")
            for kind, box in tr.boxes.items():
                conf = {"ll": tr.ll_confidence, "unlocked": tr.unlocked_confidence,
                        "standing": tr.standing_confidence}.get(kind, 0)
                draw(box, "#50ff50" if conf >= self._tick else "#ffb040")
        p.end()
        return pm

    # --------------------------------------------------------------- result
    def result_values(self) -> dict:
        out: dict = {"trader_levels": {}, "locked": {}}
        for key, *_ in self.MONEY:
            if self.checks[key].isChecked():
                out[key] = self.spins[key].value()
        for trader in self.read.traders.keys() | set(self.state_combos):
            if (c := self.checks.get(f"ll:{trader}")) is not None and c.isChecked():
                out["trader_levels"][trader] = self.spins[f"ll:{trader}"].value()
            c = self.checks.get(f"lock:{trader}")
            idx = self.state_combos[trader].currentIndex() if trader in self.state_combos else 2
            if c is not None and c.isChecked() and idx in (0, 1):
                out["locked"][trader] = idx == 1
        return out


def apply_traders_read(state, values: dict) -> None:
    """Write confirmed Traders-screen values into the profile (saves + replans)."""
    fields: dict = {k: values[k] for k in ("level", "roubles", "dollars", "euros") if k in values}
    if values.get("trader_levels"):
        levels = dict(state.profile.trader_levels)
        levels.update(values["trader_levels"])
        fields["trader_levels"] = levels
    if values.get("locked"):
        locked = set(state.profile.locked_traders)
        for trader, is_locked in values["locked"].items():
            (locked.add if is_locked else locked.discard)(trader)
        fields["locked_traders"] = locked
    if fields:
        state.update_profile(**fields)
