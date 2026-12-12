import numpy as np
import pytest

from tarkov_helper.tracking.ocr import OcrEngine, OcrLine, parse_level, parse_roubles, read_profile, read_trader_tasks
from tarkov_helper.tracking.objective_match import (
    ObjectiveMatch, apply_matches, match_lines, parse_progress_line,
)


@pytest.mark.parametrize("text,exp", [
    ("LEVEL 23", 23), ("23", 23), ("Level 2O", 20), ("LEVEL l5", 15), ("S", 5),
    ("LEVEL 79", 79), ("80", None), ("0", None), ("", None), ("abc", None), ("Level", None),
])
def test_parse_level(text, exp):
    assert parse_level(text) == exp


@pytest.mark.parametrize("text,exp", [
    ("1 234 567 ₽", 1234567), ("1,234,567", 1234567), ("1.234.567", 1234567),
    ("1234567 P", 1234567), ("1 234 567 R", 1234567), ("  500 000 ₽ ", 500000),
    ("1O0 000", 100000), ("", None), ("abc", None), ("₽", None),
])
def test_parse_roubles(text, exp):
    assert parse_roubles(text) == exp


@pytest.mark.parametrize("line,exp", [
    ("Hand over the found in raid item: Salewa first aid kit 1/3", ("Hand over the found in raid item: Salewa first aid kit", 1, 3)),
    ("Eliminate Scavs on Woods 4/15", ("Eliminate Scavs on Woods", 4, 15)),
    ("Eliminate Scavs on Woods 4 / 15", ("Eliminate Scavs on Woods", 4, 15)),
    ("Salewa first aid kit l/3", ("Salewa first aid kit", 1, 3)),
    ("Eliminate Scavs 4/1S", ("Eliminate Scavs", 4, 15)),
    ("Just text", None), ("", None), ("Salewa 5/3", None),
])
def test_parse_progress_line(line, exp):
    assert parse_progress_line(line) == exp


def _objectives(snapshot):
    return [o for t in snapshot.tasks for o in t.objectives]


def test_match_lines(snapshot):
    lines = [
        "Hand over the found in raid item: Salewa first aid kit 1/3",
        "Eliminate Scavs on Woods 4/15",
        "Totally unrelated banana 2/9",
        "no count here",
    ]
    ms = match_lines(lines, _objectives(snapshot))
    by_line = {m.line: m for m in ms}
    assert len(ms) == 2
    salewa = by_line[lines[0]]
    assert salewa.task_id == "t_shortage" and (salewa.current, salewa.total) == (1, 3)
    assert salewa.objective_id == "t_shortage_o2" or "give" in next(
        o.type for o in _objectives(snapshot) if o.id == salewa.objective_id)
    pic = by_line[lines[1]]
    assert pic.task_id == "t_picnic" and (pic.current, pic.total) == (4, 15)


def test_one_objective_matched_once(snapshot):
    lines = ["Eliminate Scavs on Woods 4/15", "Eliminate Scavs on Woods 5/15"]
    ms = match_lines(lines, _objectives(snapshot))
    assert len(ms) == 1


def test_apply_matches(snapshot, progress):
    ms = match_lines(["Hand over the found in raid item: Salewa first aid kit 3/3",
                      "Eliminate Scavs on Woods 4/15"], _objectives(snapshot))
    changes = apply_matches(progress, ms, snapshot)
    assert changes
    pic = next(m for m in ms if m.task_id == "t_picnic")
    sal = next(m for m in ms if m.task_id == "t_shortage")
    assert progress.objective_counts[pic.objective_id] == 4
    assert pic.objective_id not in progress.objectives_done
    assert progress.objective_counts[sal.objective_id] == 3
    assert sal.objective_id in progress.objectives_done
    assert progress.item_have["i_salewa"] == 3
    progress.item_have["i_salewa"] = 5
    apply_matches(progress, ms, snapshot)
    assert progress.item_have["i_salewa"] == 5


# ---- OcrEngine with a fake engine ------------------------------------------------
def _box(x, y, w, h):
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def test_row_merging():
    result = [
        [_box(200, 12, 50, 20), "1/3", 0.9],
        [_box(10, 10, 150, 20), "Salewa first aid kit", 0.8],
        [_box(10, 60, 100, 20), "Second row", 0.7],
        [_box(10, 100, 40, 20), "Third", 0.7],
    ]
    eng = OcrEngine(engine=lambda img: (result, 0.1))
    lines = eng.read_lines(np.zeros((200, 300, 3), np.uint8))
    assert [l.text for l in lines] == ["Salewa first aid kit 1/3", "Second row", "Third"]
    assert isinstance(lines[0], OcrLine)


def test_read_lines_none():
    assert OcrEngine(engine=lambda img: (None, 0)).read_lines(np.zeros((5, 5, 3), np.uint8)) == []


def test_read_profile_fake():
    img = np.zeros((400, 600, 3), np.uint8)
    seen = []

    def fake(im):
        seen.append(im.shape)
        # level crop is 100x40 -> upscaled 2x = 80x200 (h,w)
        return ([[_box(0, 0, 30, 10), "LEVEL 23", 0.9]], 0) if im.shape[1] == 200 else ([[_box(0, 0, 30, 10), "1 234 567 P", 0.9]], 0)

    out = read_profile(img, {"level": [10, 10, 100, 40], "roubles": [10, 100, 300, 40]}, engine=OcrEngine(engine=fake))
    assert out["level"] == 23 and out["roubles"] == 1234567
    assert out["raw"]["level"] == "LEVEL 23"
    assert seen[0] == (80, 200, 3)


def test_read_profile_capture_fn_and_missing_region():
    calls = []

    def cap(region):
        calls.append(region)
        return np.zeros((20, 50, 3), np.uint8)

    eng = OcrEngine(engine=lambda im: ([[_box(0, 0, 30, 10), "42", 0.9]], 0))
    out = read_profile(cap, {"level": [1, 2, 50, 20]}, engine=eng)
    assert calls == [[1, 2, 50, 20]]
    assert out["level"] == 42 and out["roubles"] is None


def test_read_trader_tasks_fake():
    eng = OcrEngine(engine=lambda im: ([[_box(0, 0, 30, 10), "Shortage", 0.9], [_box(0, 40, 30, 10), "Salewa 1/3", 0.9]], 0))
    assert read_trader_tasks(np.zeros((100, 100, 3), np.uint8), {"trader_tasks": [0, 0, 50, 50]}, engine=eng) == ["Shortage", "Salewa 1/3"]


def test_capture_screen_mocked(monkeypatch):
    import sys, types
    grabbed = {}

    class FakeMss:
        monitors = [{}, {"left": 0, "top": 0, "width": 4, "height": 3}]
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def grab(self, box):
            grabbed["box"] = box
            return np.zeros((box["height"], box["width"], 4), np.uint8)

    monkeypatch.setitem(sys.modules, "mss", types.SimpleNamespace(mss=lambda: FakeMss()))
    from tarkov_helper.tracking.ocr import capture_screen
    assert capture_screen(1).shape == (3, 4, 3)
    assert capture_screen(1, [10, 20, 5, 6]).shape == (6, 5, 3)
    assert grabbed["box"] == {"left": 10, "top": 20, "width": 5, "height": 6}


# ---- real OCR smoke --------------------------------------------------------------
def test_real_ocr_smoke():
    pytest.importorskip("rapidocr_onnxruntime")
    import cv2
    arr = np.full((110, 820, 3), 235, np.uint8)
    cv2.putText(arr, "Salewa first aid kit 1/3", (15, 70), cv2.FONT_HERSHEY_DUPLEX, 1.2, (20, 20, 20), 2, cv2.LINE_AA)
    try:
        lines = OcrEngine().read_lines(arr)
    except Exception as e:  # model can't load
        pytest.skip(f"RapidOCR unavailable: {e}")
    text = " ".join(l.text for l in lines)
    parsed = parse_progress_line(text)
    assert parsed is not None, text
    assert (parsed[1], parsed[2]) == (1, 3)
    assert "salewa" in parsed[0].lower()
