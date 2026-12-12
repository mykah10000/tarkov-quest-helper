from tarkov_helper.planner.graph import QuestGraph


def task(snapshot, tid):
    return snapshot.task_by_id()[tid]


def test_availability_at_start(snapshot, profile, progress):
    g = QuestGraph(snapshot)
    names = {t.name for t in g.available(profile, progress)}
    assert {"Debut", "Shortage"} <= names
    assert "Checking" not in names


def test_checking_unlocks_after_debut(snapshot, profile, progress):
    g = QuestGraph(snapshot)
    t = task(snapshot, "t_checking")
    assert g.locked_reason(t, profile, progress) == "needs Debut"
    progress.completed.add("t_debut")
    assert g.locked_reason(t, profile, progress) is None
    assert t in g.available(profile, progress)
    assert "t_debut" not in {x.id for x in g.available(profile, progress)}


def test_level_gating(snapshot, profile, progress):
    g = QuestGraph(snapshot)
    t = task(snapshot, "t_painkiller")
    progress.completed.add("t_shortage")
    assert g.locked_reason(t, profile, progress) == "needs level 6"
    profile.level = 6
    assert g.locked_reason(t, profile, progress) is None


def test_trader_level_gating(snapshot, profile, progress):
    g = QuestGraph(snapshot)
    profile.level = 10
    progress.completed.add("t_gunsmith1")
    t = task(snapshot, "t_tcamera")
    assert "Mechanic LL2" in g.locked_reason(t, profile, progress)
    profile.trader_levels["mechanic"] = 2
    assert g.locked_reason(t, profile, progress) is None


def test_descendants_and_children(snapshot):
    g = QuestGraph(snapshot)
    assert set(g.children("t_debut")) == {"t_checking", "t_picnic"}
    # checking -> dftp -> bpdepot -> punisher; picnic leaf
    assert g.descendants_count("t_debut") == 5
    assert g.descendants_count("t_punisher1") == 0
    assert g.descendants_count("t_debut") == 5  # memoized


def test_cycle_guard(snapshot):
    from tarkov_helper.models import TaskRequirement
    snapshot.task_by_id()["t_debut"].prereqs.append(TaskRequirement("t_checking"))
    g = QuestGraph(snapshot)
    assert g.descendants_count("t_debut") >= 1  # terminates


def test_failed_status_prereq(snapshot, profile, progress):
    from tarkov_helper.models import TaskRequirement
    t = task(snapshot, "t_debut")
    t.prereqs.append(TaskRequirement("t_shortage", ["failed"]))
    g = QuestGraph(snapshot)
    assert "failed" in g.locked_reason(t, profile, progress)
    progress.failed.add("t_shortage")
    assert g.locked_reason(t, profile, progress) is None


def test_done_not_available(snapshot, profile, progress):
    g = QuestGraph(snapshot)
    progress.completed.add("t_debut")
    assert g.locked_reason(task(snapshot, "t_debut"), profile, progress) is not None
