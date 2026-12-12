import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from tarkov_helper.ui.main_window import MainWindow
from tarkov_helper.ui.raid_card import RaidCard
from tarkov_helper.ui.route_tab import RouteTab
from tarkov_helper.ui.style import apply_style
from tarkov_helper.ui.task_cards import CardGrid, QuestCard, raid_groups
from tests.ui_fakes import rich_state

ARTIFACTS = Path(__file__).parent / "_artifacts"


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    apply_style(app)
    return app


def pump(app):
    for _ in range(3):
        app.processEvents()


@pytest.fixture
def st():
    return rich_state()


def test_one_card_per_quest_of_current_raid(qapp, st):
    tab = RouteTab(st)
    assert [c.group.task_id for c in tab.cards] == ["q_picnic", "q_long", "q_hunt", "q_new"]
    assert len(tab.cards[0].rows) == 2
    assert tab.cards[0].rows[0].spec.progress == "2/4"
    # tips stay collapsed
    assert tab.cards[0].tip_btn is not None and tab.cards[0].tip_lbl.isHidden()
    tab.cards[0].tip_btn.click()
    assert not tab.cards[0].tip_lbl.isHidden()
    # key chips: unowned key is marked with a warning
    assert tab.cards[2].key_chips[0].text().startswith("⚠")
    assert "Lake shed key" in tab.cards[2].key_chips[0].text()
    assert tab.raid_chips[0].text() == "1 Woods · 4"


def test_ticking_card_updates_state_and_raid_card(qapp, st):
    tab = RouteTab(st)
    card = RaidCard(st)
    assert not card.rows[0].check.isChecked()
    tab.cards[0].rows[1].check.setChecked(True)
    pump(qapp)
    assert "q_picnic_o2" in st.progress.objectives_done
    assert card.rows[1].check.isChecked()
    assert tab.cards[0].rows[1].check.isChecked()      # rebuilt from state
    # and the other way round
    card.rows[0].check.setChecked(True)
    pump(qapp)
    assert "q_picnic_o1" in st.progress.objectives_done
    assert tab.cards[0].group.done


def test_new_vs_accepted_tags(qapp, st):
    tab = RouteTab(st)
    by = {c.group.task_id: c for c in tab.cards}
    assert by["q_picnic"].status_lbl.text() == "Accepted"
    assert by["q_new"].status_lbl.text() == "New — accept at Skier"


def test_all_active_groups_by_map_and_excludes_completed(qapp, st):
    tab = RouteTab(st)
    tab.view_all_btn.click()
    pump(qapp)
    ids = {c.group.task_id for c in tab.cards}
    assert "q_done" not in ids and "q_new" not in ids      # completed / not accepted
    assert ids == {"q_picnic", "q_long", "q_hunt", "q_exh", "q_kiba", "q_chk", "q_psc", "q_any"}
    heads = [h.text() for h in tab.map_headers]
    assert heads == ["Woods (3)", "Customs (2)", "Interchange (2)", "Hand-ins / anywhere (1)"]
    # a fully done objective (q_exh_o1) is not listed any more
    exh = next(c for c in tab.cards if c.group.task_id == "q_exh")
    assert len(exh.rows) == 1
    # ticking in this view goes through AppState too
    exh.rows[0].check.setChecked(True)
    pump(qapp)
    assert "q_exh_o2" in st.progress.objectives_done
    tab.view_this_btn.click()
    pump(qapp)
    assert len(tab.cards) == 4


def test_raid_chips_switch_raid(qapp, st):
    tab = RouteTab(st)
    tab.raid_chips[1].click()
    pump(qapp)
    assert st.current_raid_index == 1
    assert [c.group.task_id for c in tab.cards] == ["q_exh", "q_kiba", "q_sani"]
    assert tab.raid_chips[1].isChecked() and not tab.raid_chips[0].isChecked()
    tab.next_btn.click()
    pump(qapp)
    assert st.current_raid_index == 2 and not tab.next_btn.isEnabled()


def test_fir_line_click(qapp, st):
    tab = RouteTab(st)
    got = []
    tab.fir_requested.connect(lambda: got.append(1))
    tab.collect_lbl.clicked.emit()
    assert got


def test_grid_reflows_with_width(qapp, st):
    tab = RouteTab(st)
    grid = CardGrid()
    grid.set_cards([QuestCard(g) for g in raid_groups(st, st.route[0])])
    grid.show()
    sizes = {}
    for w in (1500, 760, 400):
        grid.resize(w, 400)
        pump(qapp)
        sizes[w] = grid.columns
    assert sizes == {1500: 4, 760: 2, 400: 1}
    # the real tab reflows when its window is resized
    tab.resize(1600, 900)
    tab.show()
    pump(qapp)
    assert tab.grids[0].columns >= 3
    tab.resize(700, 900)
    pump(qapp)
    assert tab.grids[0].columns <= 2
    tab.hide()


def test_long_text_does_not_widen_main_window(qapp, st):
    w = MainWindow(st)
    long_text = ", ".join(f"Some Very Long Quest Name Number {i}" for i in range(80))
    for lbl in w.route_tab.findChildren(QLabel):
        if lbl.wordWrap() or not lbl.text():
            lbl.setText(long_text)
    w.show()
    pump(qapp)
    try:
        assert w.minimumSizeHint().width() < 1000
        w.route_tab.view_all_btn.click()
        pump(qapp)
        assert w.minimumSizeHint().width() < 1000
    finally:
        w.close_to_tray = True
        w.hide()


def test_raid_card_compact_and_fits(qapp, st):
    card = RaidCard(st)
    assert (card.width(), card.height()) == (380, 520)
    assert [h.text() for h in card.quest_headers][0] == "Shootout Picnic"
    assert len(card.bring_chips) == 4
    assert card.minimumSizeHint().width() <= 400


def test_screenshots(qapp, st):
    ARTIFACTS.mkdir(exist_ok=True)
    w = MainWindow(st)
    w.resize(1600, 900)
    w.show()
    pump(qapp)
    try:
        assert w.grab().save(str(ARTIFACTS / "route_this_raid.png"))
        w.route_tab.view_all_btn.click()
        pump(qapp)
        assert w.grab().save(str(ARTIFACTS / "route_all_active.png"))
        w.route_tab.view_this_btn.click()
        card = RaidCard(st)
        card.show()
        pump(qapp)
        assert card.grab().save(str(ARTIFACTS / "raid_card.png"))
        card.hide()
    finally:
        w.close_to_tray = True
        w.hide()
