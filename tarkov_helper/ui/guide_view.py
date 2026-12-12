"""Wiki quest guide renderer + background-work helper. Owner: UI worker.

``GuideView`` shows a ``media.QuestGuide`` (headings, paragraphs, bullets, screenshots) in a
QTextBrowser, plus a strip of item thumbnails (what to pick up / use). Every MediaStore call
(they may hit the network) runs on a worker thread via ``run_async``; the GUI thread only
touches local files that the store already downloaded.
"""
from __future__ import annotations

import html
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, QUrl, Qt, Signal, Slot
from PySide6.QtGui import QDesktopServices, QImage, QPixmap, QTextDocument
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QScrollArea, QTextBrowser, QVBoxLayout, QWidget,
)

from tarkov_helper.ui.style import ACCENT_HI, TEXT_DIM

MAX_IMAGE_WIDTH = 760
MAX_STRIP_ITEMS = 12
THUMB = 56


def open_url(url: str) -> bool:
    """Indirection so tests can stub it out."""
    return QDesktopServices.openUrl(QUrl(url))


# --------------------------------------------------------------------------- #
# Background work
# --------------------------------------------------------------------------- #
class _Bridge(QObject):
    """Lives in the GUI thread; receives the worker's result through a queued signal."""
    finished = Signal(object, object)   # result, error

    def __init__(self, callback: Callable, parent: QObject | None):
        super().__init__(parent)
        self._callback = callback
        self.finished.connect(self._on_finished)

    @Slot(object, object)
    def _on_finished(self, result, error) -> None:
        try:
            self._callback(result, error)
        finally:
            self.deleteLater()


class _Job(QRunnable):
    def __init__(self, fn: Callable, bridge: _Bridge):
        super().__init__()
        self.fn = fn
        self.bridge = bridge

    def run(self) -> None:
        result = error = None
        try:
            result = self.fn()
        except BaseException as exc:  # noqa: BLE001 - includes NotImplementedError from the stub store
            error = exc
        try:
            self.bridge.finished.emit(result, error)
        except RuntimeError:   # owner was destroyed while we were working
            pass


_prefetch_pool: QThreadPool | None = None


def prefetch_pool() -> QThreadPool:
    """A single-thread pool so background warming never competes with interactive loads."""
    global _prefetch_pool
    if _prefetch_pool is None:
        _prefetch_pool = QThreadPool()
        _prefetch_pool.setMaxThreadCount(1)
    return _prefetch_pool


def run_async(owner: QObject, fn: Callable, callback: Callable[[object, BaseException | None], None],
              pool: QThreadPool | None = None) -> None:
    """Run ``fn()`` on a pool thread, then ``callback(result, error)`` on the GUI thread."""
    bridge = _Bridge(callback, owner)
    (pool or QThreadPool.globalInstance()).start(_Job(fn, bridge))


def wait_for_background(timeout_ms: int = 5000) -> None:
    QThreadPool.globalInstance().waitForDone(timeout_ms)
    prefetch_pool().waitForDone(timeout_ms)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def objective_item_names(task, objective_id: str | None = None) -> list[str]:
    """Names of items the user must pick up / use / unlock for a task (or one objective)."""
    if task is None:
        return []
    names: list[str] = []
    for o in task.objectives:
        if objective_id and o.id != objective_id:
            continue
        refs = list(o.items)
        refs += [r for group in o.required_keys for r in group]
        refs += [r for r in (o.quest_item, o.marker_item) if r is not None]
        for r in refs:
            if r.name and r.name not in names:
                names.append(r.name)
    return names[:MAX_STRIP_ITEMS]


def _image_name(url: str) -> str:
    return "eftimg://" + url


class GuideView(QWidget):
    """Renders the wiki guide of one quest. Call ``set_task``."""

    def __init__(self, media=None, parent=None):
        super().__init__(parent)
        self.media = media
        self._token = 0
        self._guide = None                      # QuestGuide | None
        self._state = "empty"                   # empty|loading|ready|none|error
        self._wiki_url = ""
        self._title = ""
        self._originals: dict[str, QImage] = {}  # image url -> full-size image
        self._cache: dict[str, tuple] = {}       # task id -> (guide, {url: path})
        self._item_cache: dict[tuple, dict] = {}
        self._pending_paths: dict[str, object] = {}
        self._rendered_width = 0

        self.intro = QLabel("")
        self.intro.setWordWrap(True)
        self.intro.setTextFormat(Qt.TextFormat.RichText)
        self.intro.setVisible(False)

        self.strip_host = QWidget()
        self.strip_layout = QHBoxLayout(self.strip_host)
        self.strip_layout.setContentsMargins(2, 2, 2, 2)
        self.strip_layout.setSpacing(8)
        self.strip_layout.addStretch(1)
        self.strip = QScrollArea()
        self.strip.setWidget(self.strip_host)
        self.strip.setWidgetResizable(True)
        self.strip.setFixedHeight(THUMB + 44)
        self.strip.setVisible(False)
        self._strip_labels: dict[str, QLabel] = {}

        self.browser = QTextBrowser()
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        self.browser.anchorClicked.connect(lambda u: open_url(u.toString()))

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        lay.addWidget(self.intro)
        lay.addWidget(self.strip)
        lay.addWidget(self.browser, 1)

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(150)
        self._resize_timer.timeout.connect(self._render)

    # ------------------------------------------------------------------ API
    def set_media(self, media) -> None:
        self.media = media
        self._cache.clear()

    def set_intro(self, html_text: str) -> None:
        self.intro.setText(html_text)
        self.intro.setVisible(bool(html_text))

    def clear(self) -> None:
        self._token += 1
        self._guide = None
        self._state = "empty"
        self._set_strip([], {})
        self.browser.setHtml("")

    def set_task(self, task_id: str | None, title: str = "", task=None, objective_id: str | None = None,
                 wiki_url: str = "") -> None:
        """Show the guide for ``task_id`` (wiki page ``title``). ``task`` (models.Task) feeds the item strip."""
        self._token += 1
        token = self._token
        if not task_id:
            self.clear()
            self._state = "empty"
            self.browser.setHtml(self._msg("Select a quest step to see its guide."))
            return
        self._title = title
        self._wiki_url = wiki_url
        names = objective_item_names(task, objective_id)
        self._load_items(names, token)
        if self.media is None:
            self._guide, self._state = None, "error"
            self._render()
            return
        cached = self._cache.get(task_id)
        if cached is not None:
            self._guide, paths = cached
            self._state = "ready" if self._guide else "none"
            self._pending_paths = dict(paths)
            self._load_originals()
            self._render()
            return
        self._guide, self._state = None, "loading"
        self._originals.clear()
        self._render()
        media = self.media

        def work():
            guide = media.guide(task_id, title)
            paths = {}
            if guide is not None:
                for b in guide.blocks:
                    if b.kind == "image" and b.image_url and b.image_url not in paths:
                        paths[b.image_url] = media.image_path(b.image_url)
            return guide, paths

        def done(result, error):
            if token != self._token:
                return
            if error is not None or result is None:
                self._guide, self._state = None, "error"
                self._render()
                return
            guide, paths = result
            self._cache[task_id] = (guide, paths)
            self._guide = guide
            self._state = "ready" if guide else "none"
            self._pending_paths = dict(paths)
            self._load_originals()
            self._render()

        run_async(self, work, done)

    # ----------------------------------------------------------- item strip
    def _load_items(self, names: list[str], token: int) -> None:
        if not names or self.media is None:
            self._set_strip([], {})
            return
        key = tuple(names)
        if key in self._item_cache:
            self._set_strip(names, self._item_cache[key])
            return
        self._set_strip(names, {})   # names first, thumbnails fill in
        media = self.media

        def done(result, error):
            if token != self._token:
                return
            paths = result if error is None and isinstance(result, dict) else {}
            self._item_cache[key] = paths
            self._set_strip(names, paths)

        run_async(self, lambda: media.item_images(names), done)

    def _set_strip(self, names: list[str], paths: dict) -> None:
        while self.strip_layout.count() > 1:
            it = self.strip_layout.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._strip_labels = {}
        self.strip.setVisible(bool(names))
        for n in names:
            cell = QWidget()
            cl = QVBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(2)
            pic = QLabel()
            pic.setFixedSize(THUMB, THUMB)
            pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pic.setStyleSheet("border: 1px solid #333333; background: #1a1a1a;")
            p = paths.get(n)
            if p:
                pm = QPixmap(str(p))
                if not pm.isNull():
                    pic.setPixmap(pm.scaled(THUMB - 4, THUMB - 4, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
                    pic.setProperty("has_image", True)
            pic.setToolTip(n)
            name = QLabel(n)
            name.setWordWrap(True)
            name.setFixedWidth(max(THUMB + 20, 76))
            name.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            name.setStyleSheet(f"font-size: 11px; color: {TEXT_DIM};")
            cl.addWidget(pic)
            cl.addWidget(name)
            self.strip_layout.insertWidget(self.strip_layout.count() - 1, cell)
            self._strip_labels[n] = pic

    def strip_items(self) -> dict[str, bool]:
        """name -> has a thumbnail (for tests / introspection)."""
        return {n: bool(l.property("has_image")) for n, l in self._strip_labels.items()}

    # ------------------------------------------------------------ rendering
    def _load_originals(self) -> None:
        self._originals = {}
        for url, path in self._pending_paths.items():
            if not path:
                continue
            img = QImage(str(path))
            if not img.isNull():
                self._originals[url] = img

    def _content_width(self) -> int:
        w = self.browser.viewport().width() - 24
        return max(120, min(MAX_IMAGE_WIDTH, w))

    @staticmethod
    def _msg(text: str, link: str = "", link_text: str = "") -> str:
        out = f"<p style='color:{TEXT_DIM}; font-size:14px'>{html.escape(text)}</p>"
        if link:
            out += f"<p><a href='{html.escape(link)}'>{html.escape(link_text)}</a></p>"
        return out

    def _render(self) -> None:
        bar = self.browser.verticalScrollBar()
        pos = bar.value()
        doc = self.browser.document()
        if self._state == "loading":
            self.browser.setHtml(self._msg("Loading guide…"))
            return
        if self._state == "error":
            self.browser.setHtml(self._msg("Guide not available"))
            return
        if self._state == "none":
            self.browser.setHtml(self._msg("No guide on the wiki for this quest",
                                           self._wiki_url, "Open on wiki" if self._wiki_url else ""))
            return
        if self._state != "ready" or self._guide is None:
            return
        width = self._content_width()
        self._rendered_width = width
        parts: list[str] = []
        for b in self._guide.blocks:
            text = html.escape(b.text)
            if b.kind == "heading":
                parts.append(f"<h3 style='color:{ACCENT_HI}'>{text}</h3>")
            elif b.kind == "bullet":
                parts.append(f"<ul><li>{text}</li></ul>")
            elif b.kind == "image":
                img = self._originals.get(b.image_url)
                if img is None:
                    parts.append(f"<p style='color:{TEXT_DIM}'>[image: {html.escape(b.caption or b.text or 'unavailable')}]</p>")
                    continue
                scaled_w = min(width, img.width())
                name = _image_name(b.image_url)
                scaled = img.scaledToWidth(scaled_w, Qt.TransformationMode.SmoothTransformation) \
                    if img.width() != scaled_w else img
                doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), scaled)
                cap = f"<br><i style='color:{TEXT_DIM}'>{html.escape(b.caption)}</i>" if b.caption else ""
                parts.append(f"<p><img src='{html.escape(name)}' width='{scaled.width()}'>{cap}</p>")
            else:
                parts.append(f"<p>{text}</p>")
        footer = ""
        url = self._guide.url or self._wiki_url
        if url:
            footer = f"<p><a href='{html.escape(url)}'>Open on wiki</a></p>"
        self.browser.setHtml("".join(parts) + footer)
        # setHtml may drop resources added before it; add again and force a re-layout.
        for b in self._guide.blocks:
            if b.kind == "image" and b.image_url in self._originals:
                img = self._originals[b.image_url]
                scaled_w = min(width, img.width())
                scaled = img.scaledToWidth(scaled_w, Qt.TransformationMode.SmoothTransformation) \
                    if img.width() != scaled_w else img
                doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(_image_name(b.image_url)), scaled)
        doc.markContentsDirty(0, doc.characterCount())
        bar.setValue(pos)

    def has_image_resource(self, url: str) -> bool:
        img = self.browser.document().resource(QTextDocument.ResourceType.ImageResource, QUrl(_image_name(url)))
        return isinstance(img, QImage) and not img.isNull()

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if self._state == "ready" and abs(self._content_width() - self._rendered_width) > 8:
            self._resize_timer.start()
