"""Read the in-game **Traders** screen from one screenshot (no calibration).

Owner: OCR worker. Input is a screenshot array (RGB or BGR, channel order does
not matter for OCR) that the *user* captured (hotkey/button, game screenshot
file, or clipboard). Nothing here touches the game.

What is read: player level, roubles/dollars/euros, and for each of the ten
traders the loyalty level (LL 1-4), locked/unlocked and standing.

Layout assumptions (no reference screenshot yet, so everything is geometric
and tolerant; check against a real screenshot):

* Each trader is a card showing the NAME as text. Names are found by fuzzy
  match (difflib ratio >= 0.8 after fixing digit look-alikes, e.g. PRAP0R).
* A card's values sit in the same column as the name: *below* it (up to
  ``BELOW_H`` name-heights) or *above* it (up to ``ABOVE_H``). The column is
  the name's centre +- half the typical card pitch (median centre spacing of
  names in one row), or any token horizontally overlapping the name. Each
  value goes to the nearest name only (never shared between traders); if the
  runner-up is almost as near the value is flagged ambiguous (confidence
  halved). If the names form a single vertical list, values are matched by
  row instead (nearest name vertically, any x).
* Loyalty badge: a bare digit 1-4, a roman numeral I-IV, ``LL3``/``LVL 3``,
  or a star / ``MAX`` (= 4). Standing: a decimal such as ``0.20``/``-0.05``.
  Locked: any text like LOCK(ED)/UNLOCK/NOT AVAILABLE/UNAVAILABLE on the card;
  ``UNLOCKED`` means unlocked. A trader with a readable badge but no lock text
  is inferred unlocked at reduced confidence; otherwise ``unlocked`` is None.
* Single glyph badges are missed by the default detector, so a second pass
  re-reads every card area at 2x with relaxed thresholds (badge scores are
  ~0.5 there, hence the low default tick threshold ``TICK_CONFIDENCE``).
* Currency: amount adjacent to a symbol/word (symbol before or after):
  roubles = ``₽``/RUB/ROUBLES, dollars = ``$``/USD/DOLLARS, euros = ``€``/EUR/
  EUROS. Thousands separators: space, comma, dot, thin/nbsp. OCR often turns
  ``₽`` into ``P``/``Р`` and ``€`` into ``E``, ``$`` into ``S``: those are
  accepted only as a standalone token right next to a number, at lower
  confidence (and roubles only for amounts >= 1000), and any explicit symbol
  wins. Candidates in the top/bottom bar (outer 14% of the height) win ties.
* Player level: a 1-79 number next to LEVEL/LVL/Lv. (not LOYALTY LEVEL). If
  none is found the level is None plus a warning - it is never guessed.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from statistics import median
from typing import Any

import numpy as np

from tarkov_helper.tracking.ocr import OcrEngine, OcrLine, get_engine

TRADERS = ["prapor", "therapist", "fence", "skier", "peacekeeper",
           "mechanic", "ragman", "jaeger", "ref", "lightkeeper"]
START_LOCKED = {"jaeger", "ref", "lightkeeper"}

NAME_RATIO = 0.8
TICK_CONFIDENCE = 0.45      # fields below this are unticked in the confirm dialog
BELOW_H = 4.5               # value may be this many name-heights below the name centre
ABOVE_H = 2.5               # ... or this many above
BAR_FRACTION = 0.14         # top/bottom bar = outer 14% of screen height
MAX_LEVEL = 79

Box = tuple[float, float, float, float]


# --------------------------------------------------------------------------- #
# Result types
# --------------------------------------------------------------------------- #
@dataclass
class TraderRead:
    ll: int | None = None
    unlocked: bool | None = None
    standing: float | None = None
    confidence: float = 0.0            # how sure we are about the name match
    ll_confidence: float = 0.0
    unlocked_confidence: float = 0.0
    standing_confidence: float = 0.0
    box: Box | None = None             # name box (image px)
    boxes: dict[str, Box] = field(default_factory=dict)   # "ll"/"unlocked"/"standing"


@dataclass
class TraderScreenRead:
    level: int | None = None
    roubles: int | None = None
    dollars: int | None = None
    euros: int | None = None
    traders: dict[str, TraderRead] = field(default_factory=dict)
    raw_lines: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    confidence: dict[str, float] = field(default_factory=dict)   # level/roubles/dollars/euros
    boxes: dict[str, Box] = field(default_factory=dict)          # same keys -> image px box
    image_size: tuple[int, int] = (0, 0)                         # (w, h)


@dataclass
class Token:
    text: str
    score: float
    box: Box
    used: bool = False

    @property
    def cx(self) -> float:
        return (self.box[0] + self.box[2]) / 2

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2

    @property
    def w(self) -> float:
        return max(1.0, self.box[2] - self.box[0])

    @property
    def h(self) -> float:
        return max(1.0, self.box[3] - self.box[1])


# --------------------------------------------------------------------------- #
# Text parsers (pure)
# --------------------------------------------------------------------------- #
_NAME_FIX = str.maketrans({"0": "O", "1": "I", "5": "S", "8": "B", "3": "E", "4": "A", "|": "I"})


def match_trader(word: str) -> tuple[str, float] | None:
    """Fuzzy trader name match -> (trader, ratio) or None."""
    clean = re.sub(r"[^A-Za-z0-9|]", "", word)
    if len(clean) < 3 or sum(c.isalpha() for c in clean) < 2:
        return None
    up = clean.upper().translate(_NAME_FIX)
    best: tuple[str, float] | None = None
    for t in TRADERS:
        r = difflib.SequenceMatcher(None, up, t.upper()).ratio()
        if r >= NAME_RATIO and (best is None or r > best[1]):
            best = (t, r)
    return best


_STANDING = re.compile(r"^[+\-]?\d{1,2}[.,]\d{1,2}$")


def parse_standing(text: str) -> float | None:
    t = text.strip().replace("−", "-").replace("–", "-").replace("—", "-")
    if not _STANDING.match(t):
        return None
    v = float(t.replace(",", "."))
    return v if abs(v) <= 10 else None


_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4}


def parse_badge(text: str) -> tuple[int, float] | None:
    """Loyalty-level badge text -> (LL, quality 0..1) or None."""
    t = text.strip()
    if not t:
        return None
    if any(c in t for c in "★☆✯✪⭐"):
        return 4, 0.8
    up = re.sub(r"\s+", "", t.upper())
    m = re.fullmatch(r"(?:LL|LVL|LV)?\.?:?([1-4])", up)
    if m:
        return int(m.group(1)), 1.0
    if up in ("MAX", "MAXLEVEL", "MAXIMUM"):
        return 4, 0.8
    rom = up.replace("L", "I").replace("|", "I").replace("1", "I")
    if rom in _ROMAN and re.fullmatch(r"[I|lL1V]+", up):
        # '1' alone is the digit case handled above; '11'/'111' are roman II/III
        if up in ("I", "L", "|"):
            return 1, 0.9
        return _ROMAN[rom], 0.7 if re.search(r"[1]", up) else 0.9
    return None


_LOCK_WORDS = ("AVAILABLE", "UNAVAILABLE")


def is_locked_text(text: str) -> bool | None:
    """True = text says locked, False = says unlocked, None = unrelated."""
    words = re.findall(r"[A-Za-z]+", text.upper())
    verdict: bool | None = None
    for w in words:
        if len(w) < 4:
            continue
        if w.startswith("UNLOCKED") or (len(w) >= 8 and difflib.SequenceMatcher(None, w, "UNLOCKED").ratio() >= 0.9):
            return False
        if "LOCK" in w or difflib.SequenceMatcher(None, w, "LOCKED").ratio() >= 0.8:
            verdict = True
        elif w in _LOCK_WORDS or difflib.SequenceMatcher(None, w, "UNAVAILABLE").ratio() >= 0.8:
            verdict = True
    return verdict


_AMOUNT = r"\d{1,3}(?:[ ,.   ']\d{3})+|\d+"
_MARK = r"[₽$€]|RUB|ROUBLES?|USD|DOLLARS?|EUR|EUROS?|[PРрpEЕSs]"
_PAIR = re.compile(
    rf"(?<![A-Za-z0-9])(?P<m1>{_MARK})\s*(?P<a1>{_AMOUNT})(?![0-9])"
    rf"|(?<![0-9])(?P<a2>{_AMOUNT})\s*(?P<m2>{_MARK})(?![A-Za-z0-9])",
    re.IGNORECASE)
_EXPLICIT = {"₽": "roubles", "RUB": "roubles", "ROUBLE": "roubles", "ROUBLES": "roubles",
             "$": "dollars", "USD": "dollars", "DOLLAR": "dollars", "DOLLARS": "dollars",
             "€": "euros", "EUR": "euros", "EURO": "euros", "EUROS": "euros"}
_CONFUSED = {"P": "roubles", "Р": "roubles", "p": "roubles", "р": "roubles",
             "E": "euros", "Е": "euros", "S": "dollars", "s": "dollars"}


def amount_to_int(text: str) -> int | None:
    digits = re.sub(r"[ ,.   ']", "", text)
    return int(digits) if digits.isdigit() else None


def find_currencies(text: str) -> list[tuple[str, int, bool]]:
    """All (currency, amount, explicit_symbol) pairs found in ``text``."""
    out: list[tuple[str, int, bool]] = []
    for m in _PAIR.finditer(text):
        mark = m.group("m1") or m.group("m2")
        amt = m.group("a1") or m.group("a2")
        val = amount_to_int(amt)
        if val is None:
            continue
        cur = _EXPLICIT.get(mark.upper() if mark.isalpha() and mark.isascii() else mark)
        if cur is not None:
            out.append((cur, val, True))
            continue
        cur = _CONFUSED.get(mark)
        if cur is None:
            continue
        # bare-letter confusions: only next to a number, roubles need a big one
        if cur == "roubles" and val < 1000:
            continue
        out.append((cur, val, False))
    return out


_LEVEL = re.compile(r"(?<![A-Za-z])(?:LEVEL|LVL|LV)\.?\s*:?\s*(?P<n>[0-9OoIl|]{1,2})(?![0-9])|"
                    r"(?<![0-9])(?P<n2>[0-9]{1,2})\s*(?:LEVEL|LVL)(?![A-Za-z])", re.IGNORECASE)
_LEVEL_FIX = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1"})
_LEVEL_BLOCK = ("LOYALTY", "TRADER", "LL", "REQUIRED", "REQUIRES", "MIN", "UNLOCK")


def find_levels(text: str) -> list[int]:
    out = []
    for m in _LEVEL.finditer(text):
        before = text[max(0, m.start() - 12):m.start()].upper()
        if any(b in before for b in _LEVEL_BLOCK):
            continue
        raw = m.group("n") or m.group("n2")
        if not any(c.isdigit() for c in raw):
            continue
        fixed = raw.translate(_LEVEL_FIX)
        if fixed.isdigit() and 1 <= int(fixed) <= MAX_LEVEL:
            out.append(int(fixed))
    return out


# --------------------------------------------------------------------------- #
# Geometry helpers
# --------------------------------------------------------------------------- #
def _box_of(line: OcrLine) -> Box:
    return line.bounds


def _union(a: Box, b: Box) -> Box:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _overlap_area(a: Box, b: Box) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def _area(a: Box) -> float:
    return max(1.0, (a[2] - a[0]) * (a[3] - a[1]))


def split_tokens(frags: list[OcrLine]) -> list[Token]:
    """Whole fragments -> whitespace tokens (box split proportionally by chars)."""
    toks: list[Token] = []
    for f in frags:
        if not f.text.strip() or not f.box:
            continue
        x0, y0, x1, y1 = _box_of(f)
        parts = f.text.split()
        if len(parts) <= 1:
            toks.append(Token(f.text.strip(), f.score, (x0, y0, x1, y1)))
            continue
        total = sum(len(p) for p in parts) + len(parts) - 1
        pos = 0
        for p in parts:
            a = x0 + (x1 - x0) * pos / total
            b = x0 + (x1 - x0) * (pos + len(p)) / total
            toks.append(Token(p, f.score, (a, y0, b, y1)))
            pos += len(p) + 1
    return toks


def build_phrases(frags: list[OcrLine], gap_factor: float = 1.2) -> list[Token]:
    """Join fragments on one row whose horizontal gap is small (symbol + amount)."""
    items = [Token(f.text.strip(), f.score, _box_of(f)) for f in frags if f.text.strip() and f.box]
    items.sort(key=lambda t: (round(t.cy / 8), t.box[0]))
    phrases: list[list[Token]] = []
    for t in sorted(items, key=lambda t: (t.cy, t.box[0])):
        for ph in phrases:
            last = ph[-1]
            same_row = abs(t.cy - last.cy) <= 0.6 * max(t.h, last.h)
            gap = t.box[0] - last.box[2]
            if same_row and -0.5 * last.h <= gap <= gap_factor * max(t.h, last.h):
                ph.append(t)
                break
        else:
            phrases.append([t])
    out = []
    for ph in phrases:
        box = ph[0].box
        for t in ph[1:]:
            box = _union(box, t.box)
        out.append(Token(" ".join(t.text for t in ph), sum(t.score for t in ph) / len(ph), box))
    return out


# --------------------------------------------------------------------------- #
# Trader card association
# --------------------------------------------------------------------------- #
@dataclass
class _Name:
    trader: str
    token: Token
    ratio: float


def estimate_card_width(names: list[_Name], image_w: float) -> float:
    spacings: list[float] = []
    for n in names:
        row = [m for m in names if m is not n and abs(m.token.cy - n.token.cy) <= 0.6 * n.token.h]
        if row:
            spacings.append(min(abs(m.token.cx - n.token.cx) for m in row))
    if spacings:
        return max(float(median(spacings)), 1.0)
    wmax = max(n.token.w for n in names)
    return max(3.0 * wmax, 0.2 * image_w)


def is_vertical_list(names: list[_Name]) -> bool:
    if len(names) < 3:
        return False
    med = median(n.token.cx for n in names)
    wmax = max(n.token.w for n in names)
    aligned = sum(1 for n in names if abs(n.token.cx - med) <= wmax)
    return aligned >= 0.7 * len(names)


def associate(names: list[_Name], tokens: list[Token], image_w: float) -> dict[int, tuple[str, bool]]:
    """token index -> (trader, ambiguous) for tokens that belong to a card.

    Pure geometry, exposed for tests. Each token goes to its nearest eligible
    name only; ``ambiguous`` is True if another card was almost as near.
    """
    result: dict[int, tuple[str, bool]] = {}
    if not names:
        return result
    vlist = is_vertical_list(names)
    cw = estimate_card_width(names, image_w)
    if vlist:
        ys = sorted(n.token.cy for n in names)
        pitch = median([b - a for a, b in zip(ys, ys[1:])]) if len(ys) > 1 else 100.0
    for i, tok in enumerate(tokens):
        cands: list[tuple[float, str]] = []
        for n in names:
            nt = n.token
            dy = tok.cy - nt.cy
            if vlist:
                if abs(dy) > max(pitch * 0.5, nt.h):
                    continue
                score = abs(dy) / max(pitch, 1.0)
            else:
                if not (-ABOVE_H * nt.h <= dy <= BELOW_H * nt.h):
                    continue
                dx = abs(tok.cx - nt.cx)
                overlaps = tok.box[0] < nt.box[2] and tok.box[2] > nt.box[0]
                if dx > cw * 0.5 and not overlaps:
                    continue
                score = dx / cw + 0.2 * abs(dy) / nt.h
            cands.append((score, n.trader))
        if not cands:
            continue
        cands.sort()
        ambiguous = len(cands) > 1 and cands[1][0] < cands[0][0] * 1.25 + 0.05
        result[i] = (cands[0][1], ambiguous)
    return result


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #
def _normalise_image(image: Any) -> np.ndarray:
    arr = np.asarray(image)
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, axis=-1)
    if arr.shape[2] == 4:
        arr = arr[:, :, :3]
    return np.ascontiguousarray(arr.astype(np.uint8, copy=False))


def _scaled(frags: list[OcrLine], scale: float, dx: float = 0.0, dy: float = 0.0) -> list[OcrLine]:
    out = []
    for f in frags:
        out.append(OcrLine(f.text, f.score, [[p[0] / scale + dx, p[1] / scale + dy] for p in f.box]))
    return out


def _find_names(tokens: list[Token]) -> list[_Name]:
    found: dict[str, _Name] = {}
    for t in tokens:
        m = match_trader(t.text)
        if not m:
            continue
        trader, ratio = m
        cur = found.get(trader)
        if cur is None or (ratio, t.score) > (cur.ratio, cur.token.score):
            found[trader] = _Name(trader, t, ratio)
    return list(found.values())


def _card_pass(img: np.ndarray, names: list[_Name], engine: OcrEngine, cw: float,
               scale: float = 2.0) -> list[OcrLine]:
    """Re-read each card's area at ``scale`` with relaxed thresholds (small badge glyphs)."""
    import cv2

    H, W = img.shape[:2]
    out: list[OcrLine] = []
    for n in names:
        t = n.token
        x0 = int(max(0, t.cx - cw * 0.55))
        x1 = int(min(W, t.cx + cw * 0.55))
        y0 = int(max(0, t.cy - (ABOVE_H + 0.5) * t.h))
        y1 = int(min(H, t.cy + (BELOW_H + 0.5) * t.h))
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        crop = cv2.resize(img[y0:y1, x0:x1], None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        out.extend(_scaled(engine.read_fragments(crop, OcrEngine.RELAXED_PARAMS), scale, x0, y0))
    return out


def _dedupe(base: list[OcrLine], extra: list[OcrLine]) -> list[OcrLine]:
    out = list(base)
    boxes = [_box_of(f) for f in base]
    for f in extra:
        b = _box_of(f)
        if any(_overlap_area(b, o) > 0.3 * min(_area(b), _area(o)) for o in boxes):
            continue
        out.append(f)
        boxes.append(b)
    return out


def read_traders_screen(image: Any, engine: OcrEngine | None = None) -> TraderScreenRead:
    """OCR a Traders-screen screenshot. See the module docstring for assumptions."""
    engine = engine or get_engine()
    img = _normalise_image(image)
    H, W = img.shape[:2]
    res = TraderScreenRead(image_size=(W, H))
    if W < 64 or H < 64:
        res.warnings.append("Image is too small to read.")
        return res

    # pass 1: whole image (upscaled when it is small)
    scale = 2.0 if W < 1400 else 1.0
    work = img
    if scale != 1.0:
        import cv2
        work = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    frags = _scaled(engine.read_fragments(work), scale)
    tokens = split_tokens(frags)
    names = _find_names(tokens)

    # pass 2: card areas, relaxed thresholds
    if names:
        cw = estimate_card_width(names, W)
        frags = _dedupe(frags, _card_pass(img, names, engine, cw))
        # single glyph badges are flaky: retry cards with no badge/lock text at other scales
        for retry_scale in (3.0, 1.5):
            tokens = split_tokens(frags)
            names = _find_names(tokens)
            probe = TraderScreenRead()
            _read_traders(probe, tokens, names, W)
            missing = [n for n in names
                       if probe.traders[n.trader].ll is None and probe.traders[n.trader].unlocked is None]
            if not missing:
                break
            frags = _dedupe(frags, _card_pass(img, missing, engine, cw, retry_scale))
        tokens = split_tokens(frags)
        names = _find_names(tokens)
    res.raw_lines = [p.text for p in sorted(build_phrases(frags), key=lambda p: (round(p.cy / 10), p.box[0]))]

    phrases = build_phrases(frags)
    _read_money(res, phrases, H)
    _read_level(res, phrases, frags, H)
    _read_traders(res, tokens, names, W)
    if not names:
        res.warnings.append("No trader names found. Is the Traders screen open (all trader portraits)?")
    return res


def _in_bar(box: Box, H: int) -> bool:
    cy = (box[1] + box[3]) / 2
    return cy < BAR_FRACTION * H or cy > (1 - BAR_FRACTION) * H


def _read_money(res: TraderScreenRead, phrases: list[Token], H: int) -> None:
    best: dict[str, tuple[float, float, int, Token]] = {}   # cur -> (rank, conf, amount, phrase)
    for ph in phrases:
        for cur, amount, explicit in find_currencies(ph.text):
            conf = ph.score * (1.0 if explicit else 0.75)
            bar = _in_bar(ph.box, H)
            if not bar:
                conf *= 0.85
            rank = (2.0 if explicit else 0.0) + (1.0 if bar else 0.0) + conf
            if cur not in best or rank > best[cur][0]:
                best[cur] = (rank, conf, amount, ph)
    for cur in ("roubles", "dollars", "euros"):
        if cur in best:
            _, conf, amount, ph = best[cur]
            setattr(res, cur, amount)
            res.confidence[cur] = round(min(conf, 1.0), 3)
            res.boxes[cur] = ph.box
        else:
            res.warnings.append(f"{cur.capitalize()} not found.")


def _read_level(res: TraderScreenRead, phrases: list[Token], frags: list[OcrLine], H: int) -> None:
    cands: list[tuple[float, int, float, Box]] = []     # (rank, level, conf, box)
    for ph in phrases:
        for lv in find_levels(ph.text):
            bar = _in_bar(ph.box, H)
            cands.append(((1.0 if bar else 0.0) + ph.score, lv, ph.score * (1.0 if bar else 0.85), ph.box))
    if not cands:   # "LEVEL" and the number as separate far-apart fragments
        toks = split_tokens(frags)
        for lab in toks:
            up = re.sub(r"[^A-Za-z]", "", lab.text).upper()
            if not up or difflib.SequenceMatcher(None, up, "LEVEL").ratio() < 0.8 and up not in ("LVL", "LV"):
                continue
            if any(t is not lab and 0 <= lab.box[0] - t.box[2] <= 2 * lab.h and abs(t.cy - lab.cy) <= 0.7 * lab.h
                   and any(b in t.text.upper() for b in _LEVEL_BLOCK) for t in toks):
                continue    # "Loyalty level 3" and friends
            for num in toks:
                if num is lab or not re.fullmatch(r"\d{1,2}", num.text):
                    continue
                right = 0 <= num.box[0] - lab.box[2] <= 3 * lab.h and abs(num.cy - lab.cy) <= 0.7 * lab.h
                below = 0 <= num.cy - lab.cy <= 2.2 * lab.h and abs(num.cx - lab.cx) <= max(lab.w, num.w)
                if (right or below) and 1 <= int(num.text) <= MAX_LEVEL:
                    cands.append((num.score, int(num.text), num.score * 0.7, _union(lab.box, num.box)))
    if not cands:
        res.warnings.append("Player level not found (no LEVEL label with a number).")
        return
    cands.sort(key=lambda c: -c[0])
    _, lv, conf, box = cands[0]
    if len({c[1] for c in cands}) > 1:
        conf *= 0.6
        res.warnings.append("Several different level numbers found; check the level.")
    res.level, res.confidence["level"], res.boxes["level"] = lv, round(min(conf, 1.0), 3), box


def _read_traders(res: TraderScreenRead, tokens: list[Token], names: list[_Name], W: int) -> None:
    for n in names:
        res.traders[n.trader] = TraderRead(confidence=round(n.ratio * min(1.0, 0.5 + n.token.score), 3),
                                           box=n.token.box)
    # tokens that are money/level text are not card values
    value_tokens: list[Token] = []
    for t in tokens:
        if find_currencies(t.text) or find_levels(t.text) or match_trader(t.text):
            continue
        if re.fullmatch(r"[₽$€]|RUB|USD|EUR|LEVEL|LVL|LV\.?", t.text.upper()):
            continue
        value_tokens.append(t)
    owner = associate(names, value_tokens, W)
    per: dict[str, list[tuple[float, Token, bool]]] = {n.trader: [] for n in names}
    name_by = {n.trader: n.token for n in names}
    for i, (trader, amb) in owner.items():
        t = value_tokens[i]
        nt = name_by[trader]
        dist = abs(t.cx - nt.cx) / max(nt.w, 1.0) + abs(t.cy - nt.cy) / max(nt.h, 1.0)
        per[trader].append((dist, t, amb))
    for trader, items in per.items():
        items.sort(key=lambda x: x[0])
        tr = res.traders[trader]
        locked_hit: tuple[bool, Token, bool] | None = None
        for _, t, amb in items:
            k = 0.5 if amb else 1.0
            if tr.standing is None:
                st = parse_standing(t.text)
                if st is not None:
                    tr.standing, tr.standing_confidence = st, round(min(1.0, t.score) * k, 3)
                    tr.boxes["standing"] = t.box
                    continue
            if tr.ll is None:
                b = parse_badge(t.text)
                if b is not None:
                    tr.ll, tr.ll_confidence = b[0], round(min(1.0, t.score * b[1]) * k, 3)
                    tr.boxes["ll"] = t.box
                    continue
            lk = is_locked_text(t.text)
            if lk is not None and locked_hit is None:
                locked_hit = (lk, t, amb)
        if locked_hit is not None:
            lk, t, amb = locked_hit
            tr.unlocked = not lk
            tr.unlocked_confidence = round(min(1.0, t.score) * (0.5 if amb else 1.0), 3)
            tr.boxes["unlocked"] = t.box
        elif tr.ll is not None:
            tr.unlocked = True
            tr.unlocked_confidence = tr.ll_confidence
        if any(a for _, _, a in items):
            res.warnings.append(f"{trader}: some values sit between two cards; confidence lowered.")
    for t in TRADERS:
        if t not in res.traders:
            res.warnings.append(f"{t.capitalize()} not found on the screen.")
