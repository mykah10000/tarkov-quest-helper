import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")  # offscreen has no fonts otherwise

import pytest
from PySide6.QtWidgets import QApplication

from tarkov_helper.models import LogEvent
from tests.ui_fakes import fake_plan_route, make_state


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_load_and_replan(qapp, snapshot):
    st = make_state(snapshot)
    assert len(st.route) == 2 and len(st.fir) == 2 and len(st.shopping) == 2
    assert st.snapshot.tasks


def test_stubs_give_empty_lists(qapp, snapshot):
    from tarkov_helper.ui.state import AppState
    from tarkov_helper.data.db import Database

    def boom(*a, **k):
        raise NotImplementedError
    db = Database(":memory:")
    db.save_snapshot(snapshot)
    st = AppState(db, __import__("tarkov_helper.config", fromlist=["Settings"]).Settings(),
                  plan_route=boom, build_fir=boom, build_shopping=boom)
    msgs = []
    st.message.connect(msgs.append)
    st.load()
    assert st.route == [] and st.fir == [] and st.shopping == []
    assert len(msgs) == 3


def test_tick_step_marks_objective_and_replans(qapp, snapshot):
    st = make_state(snapshot)
    raid = st.route[0]
    assert not st.step_is_done(raid, 0)
    calls = []
    st.route_changed.connect(lambda: calls.append(1))
    st.toggle_step(raid, 0, True)
    assert "t_debut_o1" in st.progress.objectives_done
    assert calls  # replanned
    assert st.route[0].steps[0].done  # fake planner reflects progress
    assert st.db.load_progress().objectives_done == {"t_debut_o1"}
    st.toggle_step(st.route[0], 0, False)
    assert "t_debut_o1" not in st.progress.objectives_done


def test_local_step_check(qapp, snapshot):
    st = make_state(snapshot)
    st.toggle_step(st.route[0], 2, True)   # extract step, no objective
    assert st.step_is_done(st.route[0], 2)


def test_log_events(qapp, snapshot):
    st = make_state(snapshot)
    st.handle_log_event(LogEvent("quest_started", "t", {"task_id": "t_debut"}))
    assert st.progress.task_status("t_debut") == "active"
    st.handle_log_event(LogEvent("quest_completed", "t", {"task_id": "t_debut"}))
    assert st.progress.task_status("t_debut") == "complete"
    st.handle_log_event(LogEvent("quest_failed", "t", {"task_id": "t_picnic"}))
    assert st.progress.task_status("t_picnic") == "failed"
    assert st.db.load_progress().completed == {"t_debut"}


def test_map_loaded_selects_raid(qapp, snapshot):
    st = make_state(snapshot)
    got = []
    st.map_changed.connect(got.append)
    st.handle_log_event(LogEvent("map_loaded", "t", {"location": "woods", "map": "woods"}))
    assert st.current_map == "woods" and st.current_raid_index == 1 and got == ["woods"]


def test_item_have_and_profile(qapp, snapshot):
    st = make_state(snapshot)
    st.set_item_have("i_salewa", 2)
    assert st.fir[0].have == 2
    st.update_profile(level=20, roubles=1234)
    assert st.db.load_profile().level == 20
    with pytest.raises(AttributeError):
        st.update_profile(bogus=1)


def test_request_without_hook_emits_message(qapp, snapshot):
    st = make_state(snapshot)
    msgs = []
    st.message.connect(msgs.append)
    st.request("ocr_profile")
    assert msgs
    called = []
    st.hooks["ocr_profile"] = lambda: called.append(1)
    st.request("ocr_profile")
    assert called
