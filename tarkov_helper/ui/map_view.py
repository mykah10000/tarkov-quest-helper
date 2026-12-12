"""Interactive map view (wiki interactive-map data). Owner: UI worker.

``MapView`` draws the map image with markers grouped by kind (extract / locked / key / spawn /
loot / other). Markers that mention a key or zone name of the current raid are highlighted with a
pulsing ring and a label, and the view zooms to them. Wheel = zoom, drag = pan.
"""
from __future__ import annotations

import math
import re

import shiboken6

from PySide6.QtCore import QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QGraphicsEllipseItem, QGraphicsItem, QGraphicsPixmapItem, QGraphicsScene,
    QGraphicsSimpleTextItem, QGraphicsView, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from tarkov_helper.ui.guide_view import run_async

GROUPS = ("extract", "locked", "key", "spawn", "loot", "other")
GROUP_LABELS = {"extract": "Extracts", "locked": "Locked doors", "key": "Keys", "spawn": "Spawns",
                "loot": "Loot", "other": "Other"}
GROUP_COLORS = {"extract": "#5fd35f", "locked": "#f0d040", "key": "#40d8e8", "spawn": "#9a9a9a",
                "loot": "#d08848", "other": "#b070d0"}
DEFAULT_VISIBLE = {"extract", "locked", "key", "spawn", "other"}
HIGHLIGHT_COLOR = "#ff4d4d"
MARKER_R = 5.0
_KEY_SUFFIX = re.compile(r"\s+(key|keycard|key card|access card|card)\s*$", re.I)


def match_terms(names: list[str]) -> list[str]:
    """Lower-case search terms for key / zone names (full name plus the name without a trailing 'key')."""
    out: list[str] = []
    for n in names:
        n = (n or "").strip().lower()
        for v in (n, _KEY_SUFFIX.sub("", n).strip()):
            if len(v) >= 3 and v not in out:
                out.append(v)
    return out


class _View(QGraphicsView):
    def __init__(self, scene, parent=None):
        super().__init__(scene, parent)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setBackgroundBrush(QColor("#0c0c0c"))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)

    def wheelEvent(self, ev) -> None:
        factor = 1.2 if ev.angleDelta().y() > 0 else 1 / 1.2
        cur = self.transform().m11()
        if not (0.02 < cur * factor < 40):
            return
        self.scale(factor, factor)
        ev.accept()


class MapView(QWidget):
    def __init__(self, media=None, parent=None):
        super().__init__(parent)
        self.media = media
        self.data = None
        self.map_name = ""
        self.highlight_terms: list[str] = []
        self._token = 0
        self._markers: list[tuple[object, QGraphicsEllipseItem]] = []   # (MapMarker, item)
        self._rings: list[QGraphicsEllipseItem] = []
        self._labels: list[QGraphicsSimpleTextItem] = []
        self._highlighted: list[object] = []
        self._pixmap_item: QGraphicsPixmapItem | None = None
        self._phase = 0.0

        self.scene_ = QGraphicsScene()
        self.view = _View(self.scene_)
        self.scene_.setParent(self.view)   # the view must be destroyed first
        self.status = QLabel("")
        self.status.setObjectName("dim")
        self.status.setWordWrap(True)
        self.fit_btn = QPushButton("Fit")
        self.fit_btn.setToolTip("Zoom to the highlighted places (or the whole map)")
        self.fit_btn.clicked.connect(self.fit)
        self.group_cbs: dict[str, QCheckBox] = {}
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        for g in GROUPS:
            cb = QCheckBox(GROUP_LABELS[g])
            cb.setChecked(g in DEFAULT_VISIBLE)
            cb.setStyleSheet(f"QCheckBox {{ color: {GROUP_COLORS[g]}; }}")
            cb.toggled.connect(self._apply_visibility)
            self.group_cbs[g] = cb
            bar.addWidget(cb)
        bar.addStretch(1)
        bar.addWidget(self.fit_btn)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addLayout(bar)
        lay.addWidget(self.view, 1)
        lay.addWidget(self.status)

        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._pulse)
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(0)
        self._fit_timer.timeout.connect(self.fit)

    # ------------------------------------------------------------ loading
    def set_media(self, media) -> None:
        self.media = media

    def load_map(self, map_name: str) -> None:
        """Fetch map data + image off the GUI thread, then show it."""
        self._token += 1
        token = self._token
        self.map_name = map_name
        self.clear()
        if not map_name:
            self.status.setText("No map")
            return
        if self.media is None:
            self.status.setText("Map not available")
            return
        self.status.setText("Loading map…")
        media = self.media

        def work():
            data = media.map_data(map_name)
            path = media.map_image_path(map_name) if data is not None else None
            # decode (possibly 7000x7000 px, WebP) here; only the QImage -> QPixmap step is on the GUI thread
            img = QImage(str(path)) if path else QImage()
            return data, img

        def done(result, error):
            if token != self._token:
                return
            if error is not None or result is None or result[0] is None:
                self.status.setText("Map not available")
                return
            self.set_data(result[0], result[1])

        run_async(self, work, done)

    def clear(self) -> None:
        self._timer.stop()
        self.scene_.clear()
        self._markers, self._rings, self._labels, self._highlighted = [], [], [], []
        self._pixmap_item = None
        self.data = None

    def set_data(self, data, image) -> None:
        """Build the scene from a MapData and a local image path or a decoded QImage (GUI thread, no network)."""
        self.clear()
        self.data = data
        w, h = data.width, data.height
        if isinstance(image, QImage):
            pm = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
        else:
            pm = QPixmap(str(image)) if image else QPixmap()
        if not pm.isNull():
            self._pixmap_item = self.scene_.addPixmap(pm)
            self._pixmap_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
            # marker coordinates are in the data's pixel space; stretch a differently sized image to it
            if pm.width() and pm.height() and (pm.width(), pm.height()) != (w, h) and w and h:
                self._pixmap_item.setTransform(self._pixmap_item.transform().scale(w / pm.width(), h / pm.height()))
        else:
            self.scene_.addRect(0, 0, max(w, 1), max(h, 1), QPen(QColor("#333333")), QBrush(QColor("#161616")))
        self.scene_.setSceneRect(QRectF(0, 0, max(w, 1), max(h, 1)).adjusted(-50, -50, 50, 50))
        for m in data.markers:
            col = QColor(GROUP_COLORS.get(m.group, GROUP_COLORS["other"]))
            it = QGraphicsEllipseItem(-MARKER_R, -MARKER_R, 2 * MARKER_R, 2 * MARKER_R)
            it.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            it.setPos(m.x, m.y)
            it.setBrush(QBrush(col))
            it.setPen(QPen(QColor(0, 0, 0, 200), 1))
            it.setToolTip(self._tooltip(m))
            it.setZValue(1)
            self.scene_.addItem(it)
            self._markers.append((m, it))
        self._apply_highlights()
        self._apply_visibility()
        self.fit()

    @staticmethod
    def _tooltip(m) -> str:
        t = m.title or m.category
        return f"{t}\n{m.description}" if m.description else t

    # --------------------------------------------------------- highlights
    def set_highlights(self, names: list[str]) -> None:
        """Highlight markers whose title/description mention any of ``names`` (case-insensitive)."""
        self.highlight_terms = match_terms(names)
        if self.data is not None:
            self._apply_highlights()
            self._apply_visibility()
            self.fit()

    def highlighted_markers(self) -> list:
        return list(self._highlighted)

    def _apply_highlights(self) -> None:
        for it in self._rings + self._labels:
            if shiboken6.isValid(it):
                shiboken6.delete(it)   # scene-owned: delete the C++ item (also removes it from the scene)
        self._rings, self._labels, self._highlighted = [], [], []
        terms = self.highlight_terms
        for m, it in self._markers:
            hay = f"{m.title} {m.description}".lower()
            on = bool(terms) and any(t in hay for t in terms)
            it.setData(0, on)
            if not on:
                continue
            self._highlighted.append(m)
            ring = QGraphicsEllipseItem(-14, -14, 28, 28)
            ring.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            ring.setPos(m.x, m.y)
            ring.setPen(QPen(QColor(HIGHLIGHT_COLOR), 3))
            ring.setBrush(QBrush(QColor(255, 77, 77, 50)))
            ring.setZValue(5)
            ring.setToolTip(self._tooltip(m))
            self.scene_.addItem(ring)
            self._rings.append(ring)
            label = QGraphicsSimpleTextItem(m.title or m.category)
            label.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)
            f = QFont(QApplication.font())
            f.setPointSize(10)
            f.setBold(True)
            label.setFont(f)
            label.setBrush(QBrush(QColor("#ffffff")))
            label.setPos(QPointF(m.x + 16, m.y - 26))
            label.setZValue(6)
            self.scene_.addItem(label)
            self._labels.append(label)
        if self._rings and self.isVisible():
            self._timer.start()
        elif not self._rings:
            self._timer.stop()
        n = len(self._highlighted)
        self.status.setText(f"{n} highlighted place{'s' if n != 1 else ''}" if terms else
                            f"{len(self._markers)} markers")

    def _pulse(self) -> None:
        self._phase += 0.25
        s = 1.0 + 0.35 * (0.5 + 0.5 * math.sin(self._phase))
        for ring in self._rings:
            ring.setScale(s)
            ring.setOpacity(0.6 + 0.4 * (0.5 + 0.5 * math.sin(self._phase)))

    def showEvent(self, ev) -> None:
        super().showEvent(ev)
        if self._rings:
            self._timer.start()
        if self.data is not None:
            self._fit_timer.start()

    def hideEvent(self, ev) -> None:
        super().hideEvent(ev)
        self._timer.stop()

    # ---------------------------------------------------------- visibility
    def group_visible(self, group: str) -> bool:
        cb = self.group_cbs.get(group) or self.group_cbs["other"]
        return cb.isChecked()

    def _apply_visibility(self, *_a) -> None:
        for m, it in self._markers:
            it.setVisible(bool(it.data(0)) or self.group_visible(m.group))

    def visible_marker_count(self) -> int:
        return sum(1 for _m, it in self._markers if it.isVisible())

    # ---------------------------------------------------------------- view
    def fit(self) -> None:
        if self.data is None:
            return
        if self._highlighted:
            xs = [m.x for m in self._highlighted]
            ys = [m.y for m in self._highlighted]
            rect = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
            minw, minh = self.data.width * 0.25, self.data.height * 0.25
            cx, cy = rect.center().x(), rect.center().y()
            rect = QRectF(cx - max(rect.width(), minw) / 2 - 40, cy - max(rect.height(), minh) / 2 - 40,
                          max(rect.width(), minw) + 80, max(rect.height(), minh) + 80)
        else:
            rect = QRectF(0, 0, self.data.width, self.data.height)
        self.view.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if self.data is not None and self.isVisible():
            self._fit_timer.start()
