"""Route planning from the quests you've accepted (logs), not every quest you could take."""
from __future__ import annotations

from tarkov_helper.models import (
    ItemRef, Objective, Profile, Progress, Snapshot, Task, TaskRequirement, TraderRequirement,
)
from tarkov_helper.planner.router import plan_route


def _task(tid, name, trader="prapor", map_="customs", objs=None, prereqs=(), ll=None, xp=1000):
    t = Task(id=tid, name=name, normalized_name=name.lower().replace(" ", "-"), trader=trader,
             map=map_, experience=xp)
    t.objectives = objs if objs is not None else [
        Objective(id=f"{tid}:0", task_id=tid, type="visit", description=f"Visit for {name}", maps=[map_])]
    t.prereqs = [TaskRequirement(p) for p in prereqs]
    if ll:
        t.trader_reqs = [TraderRequirement(trader=trader, requirement_type="level", value=ll)]
    return t


def _snap(*tasks):
    return Snapshot(game_mode="regular", fetched="", flea_min_level=15, tasks=list(tasks), items=[], maps=[])


def _ids(raids):
    return [tid for r in raids for tid in r.task_ids]


def test_only_accepted_quests_first():
    a = _task("a", "Accepted", map_="woods")
    b = _task("b", "Not accepted", map_="customs", xp=50000)
    raids = plan_route(_snap(a, b), Profile(level=10), Progress(started={"a"}), 1, active_only=True)
    assert _ids(raids) == ["a"]
    # without active_only every available quest competes
    raids = plan_route(_snap(a, b), Profile(level=10), Progress(started={"a"}), 2, active_only=False)
    assert "b" in _ids(raids)


def test_not_accepted_quests_come_after_with_accept_note():
    a = _task("a", "Accepted", map_="woods")
    b = _task("b", "Later", map_="customs")
    raids = plan_route(_snap(a, b), Profile(level=10), Progress(started={"a"}), 3, active_only=True)
    assert _ids(raids)[:2] == ["a", "b"]
    later = next(r for r in raids if "b" in r.task_ids)
    assert any(n.startswith("Accept first") and "Later" in n for n in later.notes)


def test_accepted_quest_ignores_saved_trader_level_and_raises_it():
    locked = _task("s", "Skier LL2 quest", trader="skier", ll=2)
    other = _task("o", "Other Skier LL2", trader="skier", ll=2, map_="woods")
    prof = Profile(level=10)          # every trader LL1 in the saved profile
    raids = plan_route(_snap(locked, other), prof, Progress(started={"s"}), 3, active_only=True)
    assert "s" in _ids(raids)
    assert prof.trader_levels.get("skier", 1) == 1   # the real profile is untouched


def test_started_quest_marks_prerequisites_done():
    pre = _task("p", "Prerequisite", map_="woods")
    child = _task("c", "Child", prereqs=["p"])
    raids = plan_route(_snap(pre, child), Profile(level=10), Progress(started={"c"}), 2, active_only=True)
    assert "p" not in _ids(raids)     # logs didn't go back far enough, but c proves p is done
    assert "c" in _ids(raids)


def test_followups_of_quests_waiting_on_fir_items_stay_locked():
    salewa = ItemRef(id="salewa", name="Salewa first aid kit")
    fir = _task("f", "Shortage", objs=[
        Objective(id="f:0", task_id="f", type="giveItem", description="Hand over 3 Salewa",
                  items=[salewa], count=3, found_in_raid=True)])
    follow = _task("g", "Follow-up", prereqs=["f"], map_="woods")
    work = _task("w", "Work", map_="customs")
    raids = plan_route(_snap(fir, follow, work), Profile(level=10), Progress(started={"f", "w"}), 3,
                       active_only=True)
    assert "g" not in _ids(raids)
    # with the items in hand the follow-up unlocks
    prog = Progress(started={"f", "w"}, item_have={"salewa": 3})
    raids = plan_route(_snap(fir, follow, work), Profile(level=10), prog, 3, active_only=True)
    assert "g" in _ids(raids)


def test_route_unlocked_quests_are_labelled_new():
    a = _task("a", "First", map_="woods")
    b = _task("b", "Unlocked", prereqs=["a"], map_="customs")
    raids = plan_route(_snap(a, b), Profile(level=10), Progress(started={"a"}), 3, active_only=True)
    r = next(r for r in raids if "b" in r.task_ids)
    assert any("New quests" in n and "Unlocked" in n for n in r.notes)


def test_mapless_item_objective_is_not_map_work():
    keys = _task("k", "Aid Stations", map_=None, objs=[
        Objective(id="k:0", task_id="k", type="findQuestItem", description="Obtain 1 Dorm room 303 key")])
    work = _task("w", "Work", map_="woods")
    raids = plan_route(_snap(keys, work), Profile(level=10), Progress(started={"k", "w"}), 2,
                       active_only=True)
    assert all(s.task_id != "k" or s.kind != "objective" for r in raids for s in r.steps)


def test_locked_trader_quests_are_not_planned_unless_accepted():
    j = _task("j", "Jaeger quest", trader="jaeger", map_="woods")
    p = _task("p", "Prapor quest", map_="customs")
    prof = Profile(level=10, locked_traders={"jaeger"})
    assert "j" not in _ids(plan_route(_snap(j, p), prof, Progress(), 3))
    # already accepted (so it can't really be locked): still planned
    assert "j" in _ids(plan_route(_snap(j, p), prof, Progress(started={"j"}), 3, active_only=True))
