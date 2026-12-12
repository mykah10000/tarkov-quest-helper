"""Traders-screen reader: geometry/parsing units (hand-made OCR lines) + real OCR on synthetic screenshots."""
import numpy as np
import pytest

from tarkov_helper.tracking.ocr import OcrEngine, OcrLine
from tarkov_helper.tracking.trader_screen import (
    TICK_CONFIDENCE, TRADERS, _Name, associate, find_currencies, find_levels, is_locked_text,
    match_trader, parse_badge, parse_standing, read_traders_screen, split_tokens,
)


def L(text, x, y, w=100, h=30, score=0.9):
    return OcrLine(text, score, [[x, y], [x + w, y], [x + w, y + h], [x, y + h]])


class FakeEngine(OcrEngine):
    """Returns the given fragments for the full image, nothing for card crops."""

    def __init__(self, frags, size):
        super().__init__(engine=lambda img, **kw: None)
        self.frags, self.size = frags, size

    def read_fragments(self, image, params=None):
        return list(self.frags) if image.shape[:2] == self.size else []


def run(frags, size=(1080, 1920)):
    return read_traders_screen(np.zeros((*size, 3), np.uint8), FakeEngine(frags, size))


# ---- parsers ---------------------------------------------------------------
@pytest.mark.parametrize("word,expect", [
    ("PRAPOR", "prapor"), ("PRAP0R", "prapor"), ("Therapist", "therapist"), ("THERAP1ST", "therapist"),
    ("PEACEKEPER", "peacekeeper"), ("REF", "ref"), ("Lightkeeper", "lightkeeper"), ("JAEGER", "jaeger"),
    ("Ragman", "ragman"), ("MECHAN1C", "mechanic"), ("FENCE", "fence"),
])
def test_match_trader(word, expect):
    assert match_trader(word)[0] == expect


@pytest.mark.parametrize("word", ["LOCKED", "LEVEL", "REP", "STANDING", "1", "ab", "SKIN", "TRADER", "MAX"])
def test_match_trader_rejects(word):
    assert match_trader(word) is None


def test_parse_badge_and_standing():
    assert [parse_badge(t)[0] for t in ("1", "3", "II", "IV", "III", "LL3", "LVL 2", "MAX", "★", "lI")] == \
        [1, 3, 2, 4, 3, 3, 2, 4, 4, 2]
    assert parse_badge("5") is None and parse_badge("0.20") is None and parse_badge("LOCKED") is None
    assert parse_standing("0.20") == 0.2 and parse_standing("-0.05") == -0.05 and parse_standing("1,12") == 1.12
    assert parse_standing("\u22120.30") == -0.3
    assert parse_standing("1,250") is None and parse_standing("23") is None


def test_locked_text():
    assert is_locked_text("LOCKED") is True and is_locked_text("Unlock") is True
    assert is_locked_text("NOT AVAILABLE") is True and is_locked_text("UNLOCKED") is False
    assert is_locked_text("0.20") is None and is_locked_text("PRAPOR") is None


@pytest.mark.parametrize("text,expect", [
    ("₽ 1 234 567", [("roubles", 1234567, True)]),
    ("1 234 567 ₽", [("roubles", 1234567, True)]),
    ("$ 1,250", [("dollars", 1250, True)]),
    ("€300", [("euros", 300, True)]),
    ("300 EUR", [("euros", 300, True)]),
    ("1.234.567 RUB", [("roubles", 1234567, True)]),
    ("1\u2009234\u2009567 ₽", [("roubles", 1234567, True)]),
    ("P 1 234 567", [("roubles", 1234567, False)]),
    ("E 300", [("euros", 300, False)]),
    ("P 300", []),                                  # small number: a bare P is not accepted
    ("₽ 1 234 567 $ 1,250 € 300", [("roubles", 1234567, True), ("dollars", 1250, True), ("euros", 300, True)]),
    ("LEVEL 23", []),
    ("PRAPOR 12", []),
])
def test_find_currencies(text, expect):
    assert find_currencies(text) == expect


def test_find_levels():
    assert find_levels("LEVEL 23") == [23] and find_levels("Lv. 5") == [5] and find_levels("LVL42") == [42]
    assert find_levels("LEVEL 2O") == [20] and find_levels("23 LEVEL") == [23]
    assert find_levels("Loyalty level 3") == [] and find_levels("LEVEL 99") == [] and find_levels("LEVEL") == []


# ---- geometry --------------------------------------------------------------
def _names(*specs):
    out = []
    for trader, x, y in specs:
        t = split_tokens([L(trader.upper(), x, y, 120, 30)])[0]
        out.append(_Name(trader, t, 1.0))
    return out


def test_associate_never_crosses_cards_and_between_is_flagged():
    names = _names(("prapor", 100, 100), ("therapist", 500, 100), ("fence", 100, 600), ("skier", 500, 600))
    toks = [split_tokens([L(t, x, y, 60, 30)])[0] for t, x, y in [
        ("0.20", 130, 160),     # under prapor
        ("II", 530, 160),       # under therapist
        ("-0.05", 130, 660),    # under fence (not prapor, which is also "above" it)
        ("3", 530, 660),
        ("1.12", 330, 160),     # between prapor and therapist
    ]]
    got = associate(names, toks, 1920)
    assert got[0][0] == "prapor" and got[1][0] == "therapist"
    assert got[2][0] == "fence" and got[3][0] == "skier"
    assert got[4][1] is True        # ambiguous: roughly midway


def test_associate_ignores_far_tokens():
    names = _names(("prapor", 100, 100), ("therapist", 500, 100))
    far = split_tokens([L("0.5", 100, 700, 60, 30)])
    assert associate(names, far, 1920) == {}


def test_associate_vertical_list_uses_rows():
    names = _names(("prapor", 100, 100), ("therapist", 100, 200), ("fence", 100, 300), ("skier", 100, 400))
    toks = split_tokens([L("0.45", 700, 105, 60, 30), L("2", 700, 205, 30, 30)])
    got = associate(names, toks, 1920)
    assert got[0][0] == "prapor" and got[1][0] == "therapist"


# ---- full pipeline with fake OCR lines --------------------------------------
def _cards(spec):
    """spec: {trader: (badge, standing)} -> OCR lines of a 5x2 grid at 1920x1080."""
    frags = []
    for i, trader in enumerate(TRADERS):
        if trader not in spec:
            continue
        badge, standing = spec[trader]
        x, y = 60 + (i % 5) * 370, 160 + (i // 5) * 440
        frags.append(L(trader.upper(), x + 20, y + 15, 160, 34))
        if badge:
            frags.append(L(badge, x + 20, y + 70, 30, 34))
        if standing:
            frags.append(L(standing, x + 150, y + 70, 80, 34))
    return frags


def test_pipeline_noisy_names_roman_locked_and_missing():
    frags = _cards({"prapor": ("3", "0.45"), "therapist": ("II", "0.20"), "fence": ("MAX", "-0.05"),
                    "skier": (None, "1.12"), "jaeger": ("LOCKED", ""), "ref": ("★", "0.00")})
    # noisy name + OCR'd symbols for money
    frags = [f for f in frags if f.text != "PRAPOR"] + [L("PRAP0R", 80, 175, 160, 34)]
    frags += [L("LEVEL 23", 40, 20, 160, 32), L("P 1 234 567", 1000, 20, 200, 32),
              L("$ 1,250", 1300, 20, 120, 32), L("E 300", 1600, 20, 90, 32)]
    r = run(frags)
    assert (r.level, r.roubles, r.dollars, r.euros) == (23, 1234567, 1250, 300)
    t = r.traders
    assert (t["prapor"].ll, t["prapor"].standing) == (3, 0.45)
    assert (t["therapist"].ll, t["therapist"].standing) == (2, 0.2)
    assert t["fence"].ll == 4 and t["fence"].standing == -0.05
    assert t["skier"].ll is None and t["skier"].standing == 1.12 and t["skier"].unlocked is None
    assert t["jaeger"].unlocked is False and t["jaeger"].ll is None
    assert t["ref"].ll == 4 and t["ref"].unlocked is True       # star badge
    assert "Peacekeeper not found on the screen." in r.warnings
    assert all(r.confidence[k] >= TICK_CONFIDENCE for k in ("level", "roubles", "dollars", "euros"))


def test_pipeline_value_between_two_cards_is_not_shared():
    frags = _cards({"prapor": ("3", None), "therapist": ("2", None)})
    frags.append(L("0.77", 315, 232, 60, 34))     # standing midway between the two cards
    r = run(frags)
    owners = [k for k, v in r.traders.items() if v.standing == 0.77]
    assert len(owners) <= 1
    if owners:
        assert r.traders[owners[0]].standing_confidence < 0.6     # flagged ambiguous


def test_pipeline_level_missing_is_none_with_warning_and_money_prefers_bar():
    frags = _cards({"prapor": ("3", "0.45")})
    frags += [L("₽ 5 000", 700, 500, 100, 30), L("₽ 1 234 567", 1000, 20, 200, 32)]   # mid-screen vs top bar
    r = run(frags)
    assert r.level is None and any("level" in w.lower() for w in r.warnings)
    assert r.roubles == 1234567
    assert r.dollars is None and r.euros is None


def test_pipeline_symbol_and_amount_as_separate_fragments():
    r = run(_cards({"prapor": ("1", "0.00")}) + [L("₽", 1000, 20, 24, 32), L("2 500 000", 1032, 20, 160, 32),
                                                  L("LEVEL", 40, 20, 100, 30), L("7", 150, 20, 24, 30)])
    assert r.roubles == 2_500_000 and r.level == 7


def test_pipeline_empty_and_tiny_images():
    r = run([])
    assert r.level is None and r.traders == {} and any("No trader names" in w for w in r.warnings)
    assert read_traders_screen(np.zeros((10, 10, 3), np.uint8)).warnings


def test_pipeline_loyalty_level_text_is_not_player_level():
    r = run(_cards({"prapor": ("3", "0.45")}) + [L("Loyalty level 3", 100, 400, 200, 30)])
    assert r.level is None


# ---- real OCR on synthetic screenshots --------------------------------------
def _real_engine():
    pytest.importorskip("rapidocr_onnxruntime")
    try:
        eng = OcrEngine()
        eng._get()
        return eng
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"RapidOCR unavailable: {e}")


def test_real_ocr_synthetic_traders_screen():
    from tests.trader_screen_draw import draw_traders_screen
    eng = _real_engine()
    img = draw_traders_screen()
    r = read_traders_screen(img, eng)
    assert (r.level, r.roubles, r.dollars, r.euros) == (23, 1234567, 1250, 300)
    lls = {k: v.ll for k, v in r.traders.items()}
    assert lls["prapor"] == 3 and lls["skier"] == 4 and lls["peacekeeper"] == 4 and lls["fence"] == 1
    # small single glyph badges can be flaky for the real OCR: require most of them
    expected = {"prapor": 3, "therapist": 2, "fence": 1, "skier": 4, "peacekeeper": 4,
                "mechanic": 2, "ragman": 3, "ref": 1}
    assert sum(lls[k] == v for k, v in expected.items()) >= 7
    standings = {k: v.standing for k, v in r.traders.items()}
    assert standings["therapist"] == 0.2 and standings["fence"] == -0.05 and standings["skier"] == 1.12
    assert r.traders["jaeger"].unlocked is False and r.traders["lightkeeper"].unlocked is False
    assert r.traders["prapor"].unlocked is True
    assert len(r.traders) == 10 and not any("not found" in w for w in r.warnings)


def test_real_ocr_small_screenshot_and_missing_card():
    from tests.trader_screen_draw import draw_traders_screen
    import cv2
    eng = _real_engine()
    img = draw_traders_screen(cards={"ragman": None}, level_text="LEVEL 41")
    small = cv2.resize(img, (1280, 720), interpolation=cv2.INTER_AREA)
    r = read_traders_screen(small, eng)
    assert r.level == 41 and r.roubles == 1234567
    assert "ragman" not in r.traders and any("Ragman" in w for w in r.warnings)
    assert r.traders["skier"].standing == 1.12
