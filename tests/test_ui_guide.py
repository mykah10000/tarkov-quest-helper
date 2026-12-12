import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tarkov_helper.models import ItemRef
from tarkov_helper.ui import guide_view as gv
from tarkov_helper.ui.guide_view import GuideView, objective_item_names
from tarkov_helper.ui.guide_window import GuideWindow
from tarkov_helper.ui.map_view import MapView, match_terms
from tarkov_helper.ui.quests_tab import QuestsTab
from tarkov_helper.ui.route_tab import RouteTab
from tarkov_helper.ui.style import apply_style
from tests.ui_fakes import FakeMediaStore, make_state

ARTIFACTS = Path(__file__).parent / "_artifacts"


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    apply_style(app)
    return app


def wait_until(cond, timeout=5000):
    waited = 0
    while not cond() and waited < timeout:
        QTest.qWait(20)
        waited += 20
    assert cond(), "condition not reached in time"


@pytest.fixture(autouse=True)
def _quiesce(qapp):
    """Let worker threads finish and widgets die before the next test file pumps the event loop."""
    yield
    import gc
    from PySide6.QtCore import QCoreApplication, QEvent
    gv.wait_for_background()
    for _ in range(3):
        QCoreApplication.processEvents()
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QCoreApplication.processEvents()


@pytest.fixture
def media(tmp_path):
    m = FakeMediaStore(tmp_path / "media")
    yield m
    gv.wait_for_background()


@pytest.fixture
def state(snapshot, media):
    st = make_state(snapshot)
    st.media = media
    return st


# ------------------------------------------------------------------ GuideView
def test_guide_view_renders_blocks_and_images(qapp, snapshot, media):
    view = GuideView(media)
    view.resize(500, 600)
    view.show()
    task = snapshot.task_by_id()["t_checking"]
    view.set_task("t_checking", "Checking", task=task)
    assert "Loading guide" in view.browser.toPlainText()
    wait_until(lambda: view.has_image_resource("https://img.test/t_checking_big.png"))
    text = view.browser.toPlainText()
    assert "Guide for Checking" in text and "look inside" in text and "Bring a flashlight." in text
    assert "The truck" in text and "Open on wiki" in text
    assert view.has_image_resource("https://img.test/t_checking_small.png")
    big = view.browser.document().resource(
        gv.QTextDocument.ResourceType.ImageResource, gv.QUrl(gv._image_name("https://img.test/t_checking_big.png")))
    assert big.width() <= 500 - 24            # scaled to the view width
    # media was never touched from the GUI thread
    assert media.threads and media.main_thread not in media.threads
    # item strip: quest item picture + name
    wait_until(lambda: view.strip_items().get("Bronze pocket watch"))
    assert list(view.strip_items()) == ["Bronze pocket watch"]


def test_guide_view_none_error_and_cache(qapp, snapshot, media, monkeypatch):
    opened = []
    monkeypatch.setattr(gv, "open_url", lambda u: opened.append(u))
    view = GuideView(media)
    view.set_task("t_none", "Nothing", wiki_url="https://wiki.test/Nothing")
    wait_until(lambda: "No guide on the wiki" in view.browser.toPlainText())
    assert "Open on wiki" in view.browser.toPlainText()
    view.browser.anchorClicked.emit(gv.QUrl("https://wiki.test/Nothing"))
    assert opened == ["https://wiki.test/Nothing"]
    view.set_task("t_boom", "Boom")
    wait_until(lambda: "Guide not available" in view.browser.toPlainText())
    # cache: second load of the same task does not call the store again
    view.set_task("t_debut", "Debut")
    wait_until(lambda: "Guide for Debut" in view.browser.toPlainText())
    n = len([c for c in media.calls if c[0] == "guide"])
    view.set_task("t_debut", "Debut")
    assert "Guide for Debut" in view.browser.toPlainText()    # instantly
    assert len([c for c in media.calls if c[0] == "guide"]) == n
    # no media store at all
    view2 = GuideView(None)
    view2.set_task("t_debut", "Debut")
    assert "Guide not available" in view2.browser.toPlainText()


def test_objective_item_names(snapshot):
    t = snapshot.task_by_id()["t_checking"]
    assert objective_item_names(t) == ["Bronze pocket watch"]
    assert objective_item_names(t, "nope") == []
    t.objectives[0].required_keys = [[ItemRef("k", "Dorm room 220 key"), ItemRef("k2", "Marked key")]]
    t.objectives[0].marker_item = ItemRef("m", "MS2000 Marker")
    assert objective_item_names(t, "t_checking_o1") == [
        "Dorm room 220 key", "Marked key", "Bronze pocket watch", "MS2000 Marker"]


# -------------------------------------------------------------------- MapView
def make_map(media, view):
    data = media.map_data("customs")
    view.set_data(data, media.map_image_path("customs"))
    return data


def test_map_view_markers_highlight_and_toggles(qapp, media):
    view = MapView(media)
    view.resize(600, 450)
    view.show()
    make_map(media, view)
    assert len(view._markers) == 6
    assert view._pixmap_item is not None and view.scene_.sceneRect().width() > 800
    # loot hidden by default, everything else shown
    assert view.visible_marker_count() == 5
    view.group_cbs["loot"].setChecked(True)
    assert view.visible_marker_count() == 6
    view.group_cbs["extract"].setChecked(False)
    view.group_cbs["spawn"].setChecked(False)
    assert view.visible_marker_count() == 4
    # highlight by key name (suffix "key" stripped) and by zone name, case-insensitive
    view.set_highlights(["Dorm Room 220 Key", "tarcone"])
    titles = sorted(m.title for m in view.highlighted_markers())
    assert titles == ["Dorm room 220", "Stash"]
    assert len(view._rings) == 2 and len(view._labels) == 2
    view.group_cbs["loot"].setChecked(False)         # highlighted markers stay visible
    stash = [it for m, it in view._markers if m.title == "Stash"][0]
    assert stash.isVisible()
    assert "Dorm room 220" in [it for m, it in view._markers if m.group == "locked"][0].toolTip()
    view.set_highlights([])
    assert view.highlighted_markers() == []
    assert match_terms(["Dorm room 220 key"]) == ["dorm room 220 key", "dorm room 220"]


def test_map_view_async_load(qapp, media):
    view = MapView(media)
    view.load_map("customs")
    wait_until(lambda: view.data is not None)
    assert media.main_thread not in media.threads
    view.load_map("unknown")
    wait_until(lambda: view.status.text() == "Map not available")
    assert MapView(None).status.text() == ""


# ---------------------------------------------------------------- GuideWindow
def test_guide_window_flow(qapp, state, media):
    win = GuideWindow(state)
    assert win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert win.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    # steps: objective steps first, then extract/turnin/note
    labels = [win.steps.item(i).text() for i in range(win.steps.count())]
    assert labels[0].startswith("Kill 5 Scavs") and "[Debut]" in labels[0]
    assert "[Checking]" in labels[1]
    assert labels[2].startswith("Extract at")
    assert win.title_lbl.text() == "Raid 1/2 — Customs"
    assert not win.prev_btn.isEnabled() and win.next_btn.isEnabled()

    win.show_guide()
    assert win.isVisible()
    wait_until(lambda: "Guide for Debut" in win.guide_view.browser.toPlainText())
    assert "Kill 5 Scavs" in win.guide_view.intro.text()
    wait_until(lambda: win.map_view.data is not None)
    # Down selects the second step -> guide switches to Checking, map highlights its zone
    QTest.keyClick(win, Qt.Key.Key_Down)
    assert win.current_step_index() == 1
    wait_until(lambda: "Guide for Checking" in win.guide_view.browser.toPlainText())
    assert "Bronze pocket watch" in win.guide_view.strip_items()
    titles = {m.title for m in win.map_view.highlighted_markers()}
    assert "Dorm room 220" in titles                   # bring-list key
    assert "Truck by the dorms" in titles              # step zone
    QTest.keyClick(win, Qt.Key.Key_Up)
    assert win.current_step_index() == 0
    # extract step has no quest
    win.select_step(2)
    assert "not tied to a quest" in win.guide_view.browser.toPlainText()

    # next / prev raid, in sync with AppState
    seen = []
    state.current_raid_changed.connect(seen.append)
    win.next_btn.click()
    assert seen == [1] and state.current_raid_index == 1
    assert win.title_lbl.text() == "Raid 2/2 — Woods"
    assert win.next_btn.isEnabled() is False and win.prev_btn.isEnabled()
    wait_until(lambda: "Guide for Shootout Picnic" in win.guide_view.browser.toPlainText())
    state.set_current_raid(0)
    assert win.title_lbl.text().startswith("Raid 1/2")

    # step done mark follows progress
    state.set_objective_done("t_debut_o1", True)
    assert win.steps.item(0).text().startswith("✓")

    # toggle / Esc
    win.toggle()
    assert not win.isVisible()
    win.toggle()
    assert win.isVisible()
    QTest.keyClick(win, Qt.Key.Key_Escape)
    assert not win.isVisible()
    gv.wait_for_background()


def test_guide_window_geometry(qapp, state):
    from tarkov_helper.ui import screens
    win = GuideWindow(state)
    avail = screens.game_screen(state.settings).availableGeometry()
    g = win.geometry()
    assert avail.contains(g)
    assert g.center().x() > avail.center().x()           # right side
    assert 0.3 * avail.width() < g.width() < 0.6 * avail.width()
    # saved geometry wins when visible; offscreen one is ignored
    state.settings.guide_geometry = [avail.x() + 50, avail.y() + 60, 500, 400]
    win.apply_settings()
    assert (win.x(), win.y(), win.width(), win.height()) == (avail.x() + 50, avail.y() + 60, 500, 400)
    state.settings.guide_geometry = [-99999, -99999, 500, 400]
    win.apply_settings()
    assert avail.contains(win.geometry())
    win.show_guide()
    win.move(avail.x() + 10, avail.y() + 20)
    win.hide()
    assert state.settings.guide_geometry[:2] == [win.x(), win.y()]
    assert win.windowOpacity() == pytest.approx(state.settings.guide_opacity, abs=0.01)


def test_guide_window_prefetch_one_at_a_time(qapp, state, media):
    win = GuideWindow(state)
    win.prefetch_now()
    win.prefetch_now()            # second call while the first runs must not start another
    wait_until(lambda: media.prefetched)
    gv.wait_for_background()
    quests, maps = media.prefetched[0]
    assert maps == ["customs", "woods"]
    assert ("t_debut", "Debut") in quests and any(t == "t_picnic" for t, _ in quests)
    assert len(media.prefetched) == 1
    # NotImplementedError from the stub store is swallowed
    state.media = type("Stub", (), {"prefetch": lambda self, q, m: (_ for _ in ()).throw(NotImplementedError())})()
    win._last_prefetch_key = None
    win._prefetching = False
    win.prefetch_now()
    wait_until(lambda: not win._prefetching)
    state.media = None
    win.prefetch_now()            # no media -> no-op


def test_guide_window_without_media(qapp, snapshot):
    st = make_state(snapshot)
    win = GuideWindow(st)
    win.show_guide()
    QTest.qWait(50)
    assert "Guide not available" in win.guide_view.browser.toPlainText()
    assert win.map_view.status.text() == "Map not available"


# ------------------------------------------------------------- tabs embedding
def test_quests_tab_shows_guide(qapp, state, media):
    tab = QuestsTab(state)
    tab.resize(1000, 600)
    tab.show()
    tab.search.setText("Checking")
    wait_until(lambda: tab.table.rowCount() == 1)
    tab.table.selectRow(0)
    wait_until(lambda: "Guide for Checking" in tab.guide_view.browser.toPlainText())
    assert tab.guide_tabs.widget(0) is tab.guide_view
    tab.table.clearSelection()
    tab._selected = None
    tab._show_detail()


def test_route_tab_guide_button(qapp, state):
    tab = RouteTab(state)
    got = []
    tab.guide_requested.connect(got.append)
    tab.guide_btn.click()                       # raid header: first quest's first step
    tab.cards[1].guide_btn.click()              # per-quest button: that quest's first step
    assert got == [0, 1]


def test_screenshots(qapp, state, media):
    ARTIFACTS.mkdir(exist_ok=True)
    win = GuideWindow(state)
    win.setGeometry(100, 60, 1000, 700)
    win.show_guide()
    win.select_step(1)
    wait_until(lambda: win.guide_view.has_image_resource("https://img.test/t_checking_big.png"))
    wait_until(lambda: win.guide_view.strip_items().get("Bronze pocket watch"))
    wait_until(lambda: win.map_view.data is not None)
    QTest.qWait(100)
    assert win.grab().save(str(ARTIFACTS / "guide_window_guide.png"))
    win.tabs.setCurrentIndex(1)
    QTest.qWait(200)
    assert win.grab().save(str(ARTIFACTS / "guide_window_map.png"))
    win.hide()
    gv.wait_for_background()
