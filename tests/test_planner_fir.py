from tarkov_helper.planner.fir import build_fir_checklist
from tarkov_helper.planner.router import plan_route


def line(lines, item_id, fir=True):
    return next(l for l in lines if l.item.id == item_id and l.found_in_raid == fir)


def test_dedupes_find_give(snapshot, profile, progress):
    lines = build_fir_checklist(snapshot, profile, progress)
    assert line(lines, "i_salewa").need == 3
    assert line(lines, "i_morphine").need == 4
    assert line(lines, "i_morphine").status == "locked"  # level 6
    assert line(lines, "i_salewa").status == "available"


def test_aggregates_and_have(snapshot, profile, progress):
    snapshot.task_by_id()["t_supplier"].objectives[0].items = [snapshot.item_by_id()["i_salewa"].ref()]
    progress.item_have["i_salewa"] = 2
    l = line(build_fir_checklist(snapshot, profile, progress), "i_salewa")
    assert l.need == 4 and l.have == 2 and l.missing == 2
    assert set(l.task_ids) == {"t_shortage", "t_supplier"}


def test_completed_excluded_and_non_fir(snapshot, profile, progress):
    progress.completed.add("t_shortage")
    lines = build_fir_checklist(snapshot, profile, progress)
    assert not any(l.item.id == "i_salewa" for l in lines)
    assert any(l.item.id == "i_wificam" and not l.found_in_raid for l in lines)
    lines = build_fir_checklist(snapshot, profile, progress, include_non_fir=False)
    assert not any(l.item.id == "i_wificam" for l in lines)


def test_sort_and_first_raid(snapshot, profile, progress):
    route = plan_route(snapshot, profile, progress, 10)
    lines = build_fir_checklist(snapshot, profile, progress, route)
    assert lines[0].status == "available"
    assert line(lines, "i_salewa").first_raid == 1
    statuses = [l.status for l in lines]
    assert statuses == sorted(statuses, key=["available", "locked", "done"].index)
