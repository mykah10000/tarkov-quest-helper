import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tarkov_helper.tracking.objective_match import ObjectiveMatch
from tarkov_helper.ui.ocr_dialogs import OcrConfirmDialog, RegionCalibrationDialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_calibration_programmatic(app):
    d = RegionCalibrationDialog(np.zeros((1080, 1920, 3), np.uint8))
    assert d.names == ["level", "roubles", "trader_tasks"]
    d.set_region("level", [10, 20, 100, 30])
    d.combo.setCurrentText("roubles")
    d.set_region(d.current_name(), [200, 20, 150, 30])
    assert d.get_regions() == {"level": [10, 20, 100, 30], "roubles": [200, 20, 150, 30]}


def test_calibration_drag_maps_to_original_pixels(app):
    d = RegionCalibrationDialog(np.zeros((1000, 2000, 3), np.uint8), ["level"])
    d.show()
    c = d.canvas
    s, (ox, oy) = c._scale(), c._origin()
    a = QPoint(int(ox + 100 * s), int(oy + 200 * s))
    b = QPoint(int(ox + 500 * s), int(oy + 300 * s))
    QTest.mousePress(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, a)
    QTest.mouseMove(c, b)
    QTest.mouseRelease(c, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, b)
    x, y, w, h = d.get_regions()["level"]
    assert abs(x - 100) <= 3 and abs(y - 200) <= 3 and abs(w - 400) <= 5 and abs(h - 100) <= 5


def test_confirm_profile(app):
    d = OcrConfirmDialog.for_profile(23, 1_234_567)
    d.level_spin.setValue(24)
    d.accept()
    assert d.result_values() == {"level": 24, "roubles": 1_234_567}


def test_confirm_matches(app, snapshot):
    ms = [ObjectiveMatch("Eliminate Scavs on Woods 4/15", "t_picnic_o1", "t_picnic", 4, 15, 0.9),
          ObjectiveMatch("Hand over Salewa 1/3", "t_shortage_o2", "t_shortage", 1, 3, 0.8)]
    d = OcrConfirmDialog.for_matches(ms, snapshot)
    d._checks[1].setChecked(False)
    d._spins[0].setValue(5)
    out = d.result_values()
    assert len(out) == 1 and out[0].objective_id == "t_picnic_o1" and out[0].current == 5
