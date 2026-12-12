"""Found-in-raid / hand-in item checklist. Owner: planner worker."""
from __future__ import annotations

from tarkov_helper.models import FirLine, ItemRef, Profile, Progress, RaidPlan, Snapshot, Task
from tarkov_helper.planner.graph import QuestGraph


def hand_in_needs(task: Task, include_non_fir: bool = True,
                  skip_objectives: set[str] | None = None) -> list[tuple[ItemRef, int, bool]]:
    """(item, need, found_in_raid) per item for a task.

    tarkov.dev lists a FIR hand-in as both findItem and giveItem; those pairs are
    counted once using the max count.
    """
    skip = skip_objectives or set()
    acc: dict[tuple[str, bool], list] = {}
    for o in task.objectives:
        if o.optional or o.id in skip or not o.items:
            continue
        if o.type in ("giveItem", "findItem"):
            fir = bool(o.found_in_raid)
        elif o.type == "plantItem" and include_non_fir:
            fir = False
        else:
            continue
        ref = o.items[0]
        key = (ref.id, fir)
        if key in acc:
            acc[key][1] = max(acc[key][1], max(1, o.count))
        else:
            acc[key] = [ref, max(1, o.count), fir]
    # a find (FIR) + give (non-FIR flag) pair for the same item: keep the FIR one only
    out = []
    fir_ids = {k[0] for k in acc if k[1]}
    for (iid, fir), (ref, need, _) in acc.items():
        if not fir and iid in fir_ids and any(
                o.type == "giveItem" and o.items and o.items[0].id == iid for o in task.objectives):
            continue
        out.append((ref, need, fir))
    return out


def build_fir_checklist(snapshot: Snapshot, profile: Profile, progress: Progress,
                        route: list[RaidPlan] | None = None, include_non_fir: bool = True) -> list[FirLine]:
    graph = QuestGraph(snapshot)
    lines: dict[tuple[str, bool], FirLine] = {}
    task_state: dict[tuple[str, bool], list[Task]] = {}
    for task in snapshot.tasks:
        if task.id in progress.completed:
            continue
        for ref, need, fir in hand_in_needs(task, include_non_fir, progress.objectives_done):
            if ref.name.lower() in ("roubles", "rouble", "dollars", "euros"):
                continue  # money hand-ins (e.g. Wergild) aren't items to find
            key = (ref.id, fir)
            line = lines.get(key)
            if line is None:
                line = lines[key] = FirLine(ref, 0, progress.item_have.get(ref.id, 0), fir)
                task_state[key] = []
            line.need += need
            line.task_ids.append(task.id)
            line.task_names.append(task.name)
            task_state[key].append(task)

    first_raid_of: dict[str, int] = {}
    for raid in route or []:
        for tid in raid.task_ids:
            first_raid_of.setdefault(tid, raid.index)

    for key, line in lines.items():
        tasks = task_state[key]
        if all(t.id in progress.completed for t in tasks):
            line.status = "done"
        elif any(graph.locked_reason(t, profile, progress) is None for t in tasks):
            line.status = "available"
        else:
            line.status = "locked"
        raids = [first_raid_of[t.id] for t in tasks if t.id in first_raid_of]
        line.first_raid = min(raids) if raids else None

    order = {"available": 0, "locked": 1, "done": 2}
    return sorted(lines.values(), key=lambda l: (
        order.get(l.status, 3), l.first_raid if l.first_raid is not None else 10**6, l.item.name.lower()))
