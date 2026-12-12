"""Screen capture + OCR (profile and trader-tasks modes). Owner: OCR worker.

Privacy / anti-cheat: capture happens only when a caller explicitly invokes
``capture_screen`` (user pressed a button/hotkey). It is a plain desktop
screenshot via mss; nothing touches the game process, memory or files.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

MAX_LEVEL = 79


# --------------------------------------------------------------------------- #
# Capture
# --------------------------------------------------------------------------- #
def capture_screen(monitor: int = 1, region: list[int] | None = None) -> np.ndarray:
    """Grab the screen (or ``region`` = [x, y, w, h] in absolute screen px).

    Returns a BGR uint8 array (H, W, 3). Call only on explicit user action.
    """
    import mss

    with mss.mss() as sct:
        if region is not None:
            x, y, w, h = (int(v) for v in region)
            box = {"left": x, "top": y, "width": max(1, w), "height": max(1, h)}
        else:
            box = sct.monitors[monitor]
        shot = sct.grab(box)
        arr = np.asarray(shot)  # BGRA
    return np.ascontiguousarray(arr[:, :, :3])


# --------------------------------------------------------------------------- #
# OCR engine
# --------------------------------------------------------------------------- #
@dataclass
class OcrLine:
    text: str
    score: float
    box: list[list[float]] = field(default_factory=list)  # 4 corner points

    @property
    def bounds(self) -> tuple[float, float, float, float]:
        if not self.box:
            return (0.0, 0.0, 0.0, 0.0)
        xs = [p[0] for p in self.box]
        ys = [p[1] for p in self.box]
        return (min(xs), min(ys), max(xs), max(ys))


def _bbox_from_points(points: list[list[float]]) -> tuple[float, float, float, float]:
    xs = [float(p[0]) for p in points]
    ys = [float(p[1]) for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def merge_rows(fragments: list[OcrLine], row_tolerance: float = 0.6) -> list[OcrLine]:
    """Merge fragments whose y-centres lie within ``row_tolerance`` line heights
    into one line (left-to-right); rows sorted top-to-bottom."""
    frags = [f for f in fragments if f.text and f.box]
    frags.sort(key=lambda f: (f.bounds[1] + f.bounds[3]) / 2)
    rows: list[list[OcrLine]] = []
    row_meta: list[tuple[float, float]] = []  # (mean y-centre, max height)
    for f in frags:
        x0, y0, x1, y1 = f.bounds
        yc, h = (y0 + y1) / 2, max(1.0, y1 - y0)
        for i, (ryc, rh) in enumerate(row_meta):
            if abs(yc - ryc) <= row_tolerance * max(h, rh):
                rows[i].append(f)
                n = len(rows[i])
                row_meta[i] = ((ryc * (n - 1) + yc) / n, max(rh, h))
                break
        else:
            rows.append([f])
            row_meta.append((yc, h))
    merged: list[OcrLine] = []
    order = sorted(range(len(rows)), key=lambda i: row_meta[i][0])
    for i in order:
        row = sorted(rows[i], key=lambda f: f.bounds[0])
        x0 = min(f.bounds[0] for f in row)
        y0 = min(f.bounds[1] for f in row)
        x1 = max(f.bounds[2] for f in row)
        y1 = max(f.bounds[3] for f in row)
        text = " ".join(f.text.strip() for f in row if f.text.strip())
        score = sum(f.score for f in row) / len(row)
        merged.append(OcrLine(text, score, [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]))
    return merged


class OcrEngine:
    """Thin wrapper over RapidOCR, loaded lazily once.

    ``engine`` may be any callable ``img -> (result, elapse)`` where result is
    a list of ``[box, text, score]`` or None (this is how tests inject a fake).
    """

    def __init__(self, engine: Callable[[Any], Any] | None = None, row_tolerance: float = 0.6):
        self._engine = engine
        self.row_tolerance = row_tolerance

    def _get(self) -> Callable[[Any], Any]:
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
        return self._engine

    # RapidOCR keeps detector thresholds between calls, so every call states them.
    DEFAULT_PARAMS = {"box_thresh": 0.5, "unclip_ratio": 1.6, "text_score": 0.5}
    RELAXED_PARAMS = {"box_thresh": 0.2, "unclip_ratio": 2.0, "text_score": 0.3}

    def read_fragments(self, image: np.ndarray, params: dict | None = None) -> list[OcrLine]:
        """Raw OCR fragments (one per detected text box, NOT merged into rows).

        ``params`` (e.g. ``RELAXED_PARAMS``) tweak RapidOCR's detector; engines
        that don't accept keyword arguments (test fakes) are called plainly.
        """
        engine = self._get()
        if params is None and getattr(self, "_dirty", False):
            params = self.DEFAULT_PARAMS
        called = False
        out = None
        if params:
            try:
                out = engine(image, **params)
                called = True
                self._dirty = params != self.DEFAULT_PARAMS
            except TypeError:
                pass
        if not called:
            out = engine(image)
        result = out[0] if isinstance(out, tuple) else out
        frags: list[OcrLine] = []
        for item in result or []:
            box, text, score = item[0], item[1], item[2]
            frags.append(OcrLine(str(text), float(score), [[float(p[0]), float(p[1])] for p in box]))
        return frags

    def read_lines(self, image: np.ndarray) -> list[OcrLine]:
        return merge_rows(self.read_fragments(image), self.row_tolerance)


_default_engine: OcrEngine | None = None


def get_engine() -> OcrEngine:
    global _default_engine
    if _default_engine is None:
        _default_engine = OcrEngine()
    return _default_engine


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #
_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "D": "0", "l": "1", "I": "1", "|": "1",
                            "i": "1", "S": "5", "s": "5", "B": "8"})


def parse_level(text: str) -> int | None:
    """'LEVEL 23', '23', 'Level 2O', 'LEVEL l5' -> int in 1..79, else None."""
    if not text:
        return None
    t = re.sub(r"(?i)(level|lvl|lv)\.?", " ", text)
    # tokens made only of digits and common digit look-alikes
    for tok in re.findall(r"[0-9OoDlIiSsB|]{1,3}", t):
        fixed = tok.translate(_DIGIT_FIX)
        if fixed.isdigit() and 1 <= int(fixed) <= MAX_LEVEL:
            return int(fixed)
    return None


_CURRENCY_TAIL = re.compile(r"[\s₽PpRrРр]+$")


def parse_roubles(text: str) -> int | None:
    """'1 234 567 ₽', '1,234,567', '1.234.567', '1234567 P' -> int."""
    if not text:
        return None
    t = text.strip()
    t = _CURRENCY_TAIL.sub("", t)
    t = t.translate(_DIGIT_FIX)
    digits = re.sub(r"[\s,.\u00a0'_]", "", t)
    if not digits or not digits.isdigit():
        return None
    return int(digits)


# --------------------------------------------------------------------------- #
# High level
# --------------------------------------------------------------------------- #
def _crop(image: np.ndarray, region: list[int]) -> np.ndarray:
    x, y, w, h = (int(v) for v in region)
    x, y = max(0, x), max(0, y)
    return image[y:y + h, x:x + w]


def _upscale(image: np.ndarray, factor: int = 2) -> np.ndarray:
    import cv2

    return cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)


def _read_region(source: Any, region: list[int], engine: OcrEngine) -> str:
    """source: full-image array (region is a pixel crop) or a callable
    ``capture_fn(region) -> array`` that grabs exactly that screen region."""
    img = source(list(region)) if callable(source) else _crop(source, region)
    if img is None or img.size == 0:
        return ""
    lines = engine.read_lines(_upscale(img, 2))
    return " ".join(line.text for line in lines)


def read_profile(image_or_capture_fn: Any, regions: dict[str, list[int]],
                 engine: OcrEngine | None = None) -> dict:
    """OCR the profile screen's level and roubles regions.

    ``image_or_capture_fn``: a full-screen image (regions are crops of it) or a
    callable taking a region [x, y, w, h] and returning that crop (e.g.
    ``capture_screen`` bound to a monitor).
    Returns {"level": int|None, "roubles": int|None, "raw": {"level": str, "roubles": str}}.
    """
    engine = engine or get_engine()
    raw: dict[str, str] = {}
    for name in ("level", "roubles"):
        if regions.get(name):
            raw[name] = _read_region(image_or_capture_fn, regions[name], engine)
        else:
            raw[name] = ""
    return {
        "level": parse_level(raw["level"]) if raw["level"] else None,
        "roubles": parse_roubles(raw["roubles"]) if raw["roubles"] else None,
        "raw": raw,
    }


def read_trader_tasks(image: Any, regions: dict[str, list[int]] | None = None,
                      engine: OcrEngine | None = None) -> list[str]:
    """OCR lines of the trader Tasks screen (crop to region "trader_tasks" if given)."""
    engine = engine or get_engine()
    region = (regions or {}).get("trader_tasks")
    if callable(image):
        img = image(list(region)) if region else image(None)
    else:
        img = _crop(image, region) if region else image
    if img is None or img.size == 0:
        return []
    return [ln.text for ln in engine.read_lines(_upscale(img, 2)) if ln.text.strip()]
