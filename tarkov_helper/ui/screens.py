"""Multi-monitor helpers: list screens, pick defaults, place windows, map a screen to an mss capture rect.

Screens are identified by QScreen.name() (e.g. "\\\\.\\DISPLAY1"), stable across runs.
"""
from __future__ import annotations

from PySide6.QtCore import QRect
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtWidgets import QWidget


def screens() -> list[QScreen]:
    """Screens ordered left-to-right, then top-to-bottom."""
    return sorted(QGuiApplication.screens(), key=lambda s: (s.geometry().x(), s.geometry().y()))


def primary() -> QScreen:
    return QGuiApplication.primaryScreen()


def describe(s: QScreen) -> str:
    g = s.geometry()
    side = "primary" if s == primary() else ("left" if g.x() < primary().geometry().x() else "right")
    orient = "portrait" if g.height() > g.width() else "landscape"
    w, h = round(g.width() * s.devicePixelRatio()), round(g.height() * s.devicePixelRatio())
    model = s.model() or s.name()
    return f"{model} ({side}, {w}×{h} {orient})"


def by_name(name: str) -> QScreen | None:
    for s in QGuiApplication.screens():
        if s.name() == name:
            return s
    return None


def game_screen(settings) -> QScreen:
    return by_name(settings.game_screen) or primary()


def raid_card_screen(settings) -> QScreen:
    return by_name(settings.raid_card_screen) or game_screen(settings)


def main_window_screen(settings) -> QScreen:
    s = by_name(settings.main_window_screen)
    if s:
        return s
    game = game_screen(settings)
    others = [x for x in screens() if x != game]
    # prefer a landscape second monitor, then any other, else the game screen
    landscape = [x for x in others if x.geometry().width() >= x.geometry().height()]
    return (landscape or others or [game])[0]


def rect_visible(rect: list[int] | QRect) -> bool:
    r = rect if isinstance(rect, QRect) else QRect(*rect)
    return any(s.availableGeometry().intersects(r) and
               s.availableGeometry().intersected(r).width() >= 80 for s in QGuiApplication.screens())


def place_on(widget: QWidget, screen: QScreen, center: bool = False, margin: int = 40) -> None:
    avail = screen.availableGeometry()
    w = min(widget.width(), avail.width() - 2 * margin)
    h = min(widget.height(), avail.height() - 2 * margin)
    widget.resize(w, h)
    if center:
        x = avail.x() + (avail.width() - w) // 2
        y = avail.y() + (avail.height() - h) // 2
    else:
        x, y = avail.x() + margin, avail.y() + margin
    widget.move(x, y)


def mss_rect(screen: QScreen) -> list[int]:
    """Physical-pixel [left, top, width, height] of the screen for mss capture."""
    import mss
    dpr = screen.devicePixelRatio()
    g = screen.geometry()
    want_w, want_h = round(g.width() * dpr), round(g.height() * dpr)
    is_primary = screen == primary()
    with mss.MSS() if hasattr(mss, "MSS") else mss.mss() as sct:
        mons = sct.monitors[1:]
    cands = [m for m in mons if m["width"] == want_w and m["height"] == want_h] or mons
    if is_primary:
        prim = [m for m in cands if m.get("is_primary") or (m["left"] == 0 and m["top"] == 0)]
        cands = prim or cands
    best = min(cands, key=lambda m: abs(m["left"] - g.x() * dpr) + abs(m["top"] - g.y() * dpr))
    return [best["left"], best["top"], best["width"], best["height"]]
