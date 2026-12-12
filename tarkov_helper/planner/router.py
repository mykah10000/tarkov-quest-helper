"""Raid route optimizer. Owner: planner worker.

Greedy simulation: each iteration picks the map whose packable objectives carry the
most quest value, packs mutually compatible objectives, marks them done in a copied
Progress, completes finished tasks (unlocking children) and repeats.
"""
from __future__ import annotations

import copy
import dataclasses

from tarkov_helper.models import (
    BringItem, Objective, Profile, Progress, RaidPlan, RaidStep, Snapshot, Task, WikiInfo,
)
from tarkov_helper.planner.fir import hand_in_needs
from tarkov_helper.planner.graph import QuestGraph
from tarkov_helper.planner.loadout import bring_list, compatible, pick_key

RAID_XP = 1500  # rough flat xp per raid (kills, looting, exit)
_QUEST_ITEM_DEPENDENT = ("plantQuestItem", "useItem", "giveQuestItem")


def _xp_for_level(level: int) -> int:
    """Rough cumulative XP needed to reach `level` (approximation of the EFT curve)."""
    table = {1: 0, 2: 1000, 3: 4017, 4: 8432, 5: 13258}
    if level in table:
        return table[level]
    xp = table[5]
    for lv in range(6, level + 1):
        xp += 5500 + 500 * (lv - 6)
    return xp


def _level_for_xp(xp: int, floor: int = 1) -> int:
    lvl = max(1, floor)
    while lvl < 79 and xp >= _xp_for_level(lvl + 1):
        lvl += 1
    return lvl


def _kills_per_raid(o: Objective) -> int:
    t = (o.target or "").lower()
    if "scav" in t and "boss" not in t:
        return 5
    if "pmc" in t or t in ("usec", "bear"):
        return 2
    if t in ("any", ""):
        return 4
    return 1  # bosses, raiders, cultists...


def _is_kill(o: Objective) -> bool:
    return o.type == "shoot" and o.count > 1


def _task_value(task: Task, graph: QuestGraph) -> float:
    return (1 + 0.5 * graph.descendants_count(task.id) + (1.0 if task.kappa_required else 0.0)
            + (0.5 if task.lightkeeper_required else 0.0) + task.experience / 10000)


def _allowed_maps(task: Task, o: Objective) -> list[str] | None:
    """None = any map."""
    if o.maps:
        return o.maps
    return [task.map] if task.map else None


def _remaining_map_objs(task: Task, sp: Progress) -> list[Objective]:
    return [o for o in task.objectives
            if o.is_map_bound and not o.optional and o.id not in sp.objectives_done
            and not (o.type in ("findQuestItem", "findItem") and _allowed_maps(task, o) is None)]
    # ^ "Obtain 1 Dorm room 303 key" with no map: a hand-over you buy or find anywhere, not map work


def _dependency(task: Task, o: Objective) -> str | None:
    """Objective id of the findQuestItem that must precede `o` within the task."""
    if o.type in _QUEST_ITEM_DEPENDENT and o.quest_item is not None:
        for other in task.objectives:
            if other.type == "findQuestItem" and other.quest_item and other.quest_item.id == o.quest_item.id:
                return other.id
    return None


def _progress_amount(o: Objective, sp: Progress) -> int:
    if _is_kill(o):
        return min(max(0, o.count - sp.objective_counts.get(o.id, 0)), _kills_per_raid(o))
    return 1


def _price(snapshot: Snapshot, item_id: str) -> int:
    it = snapshot.item_by_id().get(item_id)
    if it is None:
        return 0
    return it.last_low_price or it.avg24h_price or it.base_price or 0


def _trader_name(task: Task) -> str:
    return task.trader.replace("-", " ").title()


def _tip(wiki: dict[str, WikiInfo] | None, task_id: str) -> str:
    if not wiki or task_id not in wiki:
        return ""
    guide = " ".join((wiki[task_id].guide or "").split())
    if not guide:
        return ""
    sentence = guide.split(". ")[0].strip()
    if not sentence.endswith((".", "!", "?")):
        sentence += "."
    if len(sentence) > 140:
        sentence = sentence[:137].rstrip() + "..."
    return sentence


# --------------------------------------------------------------------------- #
class _Sim:
    def __init__(self, snapshot: Snapshot, profile: Profile, progress: Progress,
                 active_only: bool = False):
        self.snapshot = snapshot
        self.graph = QuestGraph(snapshot)
        self.profile = dataclasses.replace(profile, owned_keys=set(profile.owned_keys),
                                           trader_levels=dict(profile.trader_levels))
        self.sp = copy.deepcopy(progress)
        _infer_prereqs_done(self.graph, self.sp)
        self.xp = _xp_for_level(profile.level)
        self.maps = snapshot.map_by_name()
        # "active only": plan the quests you've accepted, plus ones the route itself unlocks
        # (you accept those when turning in). Quests you could accept but haven't come later.
        self.active_only = active_only and bool(self.sp.started - self.sp.completed - self.sp.failed)
        self.strict = self.active_only
        self.accepted0 = set(progress.started)
        self.provisional: set[str] = set()   # "completed" in the plan but still waiting on FIR items
        if self.active_only:
            _raise_trader_levels(self.graph, self.sp, self.profile)
        self.not_accepted = ({t.id for t in self.graph.available(self.profile, self.sp)} - self.sp.started
                             if self.active_only else set())

    def add_xp(self, amount: int) -> None:
        self.xp += amount
        self.profile.level = _level_for_xp(self.xp, self.profile.level)

    def available(self) -> list[Task]:
        avail = self.graph.available(self.profile, self.sp)
        ids = {t.id for t in avail}
        # a quest you've already accepted is unlocked, whatever the saved profile says
        avail += [t for tid in sorted(self.sp.started - self.sp.completed - self.sp.failed - ids)
                  if (t := self.graph.tasks.get(tid)) is not None]
        if self.active_only:
            avail = [t for t in avail if t.id not in self.not_accepted]
        if self.provisional:
            # follow-ups of quests still waiting on found-in-raid items aren't unlocked yet
            avail = [t for t in avail if not any(r.task_id in self.provisional for r in t.prereqs)]
        return avail

    def finish(self, task: Task) -> None:
        if self.strict and any(fir and self.sp.item_have.get(ref.id, 0) < need
                               for ref, need, fir in hand_in_needs(task, include_non_fir=False)):
            self.provisional.add(task.id)
        self.sp.completed.add(task.id)
        self.sp.started.add(task.id)
        self.add_xp(task.experience)

    def complete_ready(self) -> list[Task]:
        """Complete available tasks whose map work is done. Repeats to a fixed point."""
        done: list[Task] = []
        changed = True
        while changed:
            changed = False
            for t in self.available():
                rem = _remaining_map_objs(t, self.sp)
                if rem:
                    continue
                self.finish(t)
                done.append(t)
                changed = True
        return done


def _turnin_steps(tasks: list[Task], sim: _Sim, raid_notes: list[str], steps: list[RaidStep],
                  wiki: dict[str, WikiInfo] | None) -> None:
    for t in tasks:
        for ref, need, fir in hand_in_needs(t, include_non_fir=False):
            if ref.name.lower() in CURRENCIES:
                steps.append(RaidStep("collect", f"Pay {need:,} {ref.name}", t.id, None, t.name))
                continue
            label = f"{need}x {ref.name}"
            if fir:
                steps.append(RaidStep("collect", f"Hand over {label} (found in raid)", t.id, None, t.name))
            else:
                steps.append(RaidStep("collect", f"Hand over {label}", t.id, None, t.name))
        for o in t.objectives:
            if o.type == "buildWeapon" and not o.optional:
                steps.append(RaidStep("collect", f"Build the weapon: {o.description}", t.id, o.id, t.name))
        fir_needed = [(ref, need) for ref, need, fir in hand_in_needs(t, include_non_fir=False)
                      if fir and sim.sp.item_have.get(ref.id, 0) < need]
        if fir_needed:
            items = ", ".join(f"{need}x {ref.name}" for ref, need in fir_needed)
            raid_notes.append(f"NOTE: turn in [{t.name}] at {_trader_name(t)} once you have {items} (FIR).")
            continue
        steps.append(RaidStep("turnin", f"Turn in [{t.name}] at {_trader_name(t)}", t.id, None, t.name))


def _blocked_plan(sim: _Sim, index: int) -> RaidPlan | None:
    reasons: dict[str, list[str]] = {}
    for t in sim.snapshot.tasks:
        if t.id in sim.sp.completed or t.id in sim.sp.failed:
            continue
        r = sim.graph.locked_reason(t, sim.profile, sim.sp)
        if r:
            reasons.setdefault(r, []).append(t.name)
    if not reasons:
        return None
    plan = RaidPlan(index=index, map="", map_name="Blocked")
    plan.steps.append(RaidStep("note", "No more map work is available right now. Blockers:"))
    for r, names in sorted(reasons.items(), key=lambda kv: -len(kv[1]))[:12]:
        shown = ", ".join(names[:4]) + (f" (+{len(names) - 4} more)" if len(names) > 4 else "")
        plan.steps.append(RaidStep("note", f"{r}: {shown}"))
    plan.notes.append("NOTE: trader loyalty levels / reputation are not simulated; raise them manually to unlock more.")
    return plan


MAX_OBJECTIVES_PER_RAID = 8
MAX_COLLECT_SHOWN = 5
CURRENCIES = {"roubles", "rouble", "dollars", "euros"}   # keep each raid doable; the rest roll into later raids


def _raise_trader_levels(graph: QuestGraph, sp: Progress, profile: Profile) -> None:
    """An accepted quest that needs Skier LL2 proves Skier is at least LL2."""
    for tid in sp.started:
        t = graph.tasks.get(tid)
        if t is None:
            continue
        for r in t.trader_reqs:
            if r.requirement_type == "level" and r.trader:
                cur = profile.trader_levels.get(r.trader, 1)
                if int(r.value) > cur:
                    profile.trader_levels[r.trader] = int(r.value)


def _infer_prereqs_done(graph: QuestGraph, sp: Progress) -> None:
    """A quest you've started proves its "complete" prerequisites are done (logs may not go back far enough)."""
    stack = [tid for tid in sp.started if tid not in sp.completed and tid not in sp.failed]
    seen: set[str] = set()
    while stack:
        t = graph.tasks.get(stack.pop())
        if t is None or t.id in seen:
            continue
        seen.add(t.id)
        for req in t.prereqs:
            if (req.statuses or ["complete"]) == ["complete"] and req.task_id in graph.tasks \
                    and req.task_id not in sp.completed and req.task_id not in sp.failed:
                sp.completed.add(req.task_id)
                sp.started.add(req.task_id)
                stack.append(req.task_id)


def plan_route(snapshot: Snapshot, profile: Profile, progress: Progress, n_raids: int = 10,
               wiki: dict[str, WikiInfo] | None = None,
               max_objectives: int = MAX_OBJECTIVES_PER_RAID,
               active_only: bool = False) -> list[RaidPlan]:
    """Raid-by-raid route. ``active_only``: start from the quests you've accepted (when any are known)."""
    sim = _Sim(snapshot, profile, progress, active_only=active_only)
    raids: list[RaidPlan] = []
    pending: list[Task] = []  # tasks finished with no (more) map work, waiting for a turn-in slot

    def flush_turnins(target: RaidPlan | None) -> None:
        nonlocal pending
        if not pending or target is None:
            return
        # insert before nothing: turn-ins/collect lines are appended to the end of the raid
        _turnin_steps(pending, sim, target.notes, target.steps, wiki)
        for t in pending:
            if t.id not in target.task_ids:
                target.task_ids.append(t.id)
        pending = []

    for _ in range(n_raids):
        pending.extend(sim.complete_ready())
        if raids:
            flush_turnins(raids[-1])
        plan = _plan_one_raid(sim, len(raids) + 1, wiki, max_objectives)
        if plan is None and sim.active_only:
            # accepted quests are done: carry on with quests you can accept now
            sim.active_only = False
            plan = _plan_one_raid(sim, len(raids) + 1, wiki, max_objectives)
            if plan is not None:
                fresh = [sim.graph.tasks[t] for t in plan.task_ids if t in sim.not_accepted]
                if fresh:
                    by_trader: dict[str, list[str]] = {}
                    for t in fresh:
                        by_trader.setdefault(_trader_name(t), []).append(t.name)
                    plan.notes.insert(0, "Accept first: " + "; ".join(
                        f"{tr}: {', '.join(names)}" for tr, names in by_trader.items()))
        if plan is None:
            blocked = _blocked_plan(sim, len(raids) + 1)
            if pending and not raids:
                # nothing to do in raid, but tasks completed with no map work
                blocked = blocked or RaidPlan(index=1, map="", map_name="Blocked")
                flush_turnins(blocked)
            if blocked is not None:
                raids.append(blocked)
            break
        raids.append(plan)
        # first raid: pre-completed (no map work) tasks are listed in raid 1
        if len(raids) == 1:
            flush_turnins(plan)
        sim.add_xp(RAID_XP)
        # tasks completed by this raid's work
        for t in sim.complete_ready():
            if t.id in plan.task_ids:
                _turnin_steps([t], sim, plan.notes, plan.steps, wiki)
            else:
                pending.append(t)
    else:
        pending.extend(sim.complete_ready())
    if raids:
        flush_turnins(raids[-1])
    return raids


def _plan_one_raid(sim: _Sim, index: int, wiki: dict[str, WikiInfo] | None,
                   max_objectives: int = MAX_OBJECTIVES_PER_RAID) -> RaidPlan | None:
    avail = sim.available()
    cands: list[tuple[Task, Objective]] = []
    for t in avail:
        for o in _remaining_map_objs(t, sim.sp):
            cands.append((t, o))
    if not cands:
        return None

    best: tuple[float, str, list[tuple[Task, Objective]], list[str]] | None = None
    map_names = {m for _, o in cands for m in (_allowed_maps(_t_of(avail, o), o) or [])}
    if any(_allowed_maps(_t_of(avail, o), o) is None for _, o in cands):
        map_names |= {m.normalized_name for m in sim.snapshot.maps}
    for m in sorted(map_names):
        info = sim.maps.get(m)
        if info and info.min_level and info.min_level > sim.profile.level:
            continue
        chosen, skipped = _pack(sim, m, cands, max_objectives)
        if not chosen:
            continue
        score = _score(sim, chosen)
        if best is None or score > best[0] + 1e-9:
            best = (score, m, chosen, skipped)
    if best is None:
        return None

    score, m, chosen, skipped = best
    info = sim.maps.get(m)
    plan = RaidPlan(index=index, map=m, map_name=info.name if info else m.title(), score=round(score, 3))
    objs = [o for _, o in chosen]
    plan.bring = bring_list(objs, sim.snapshot, sim.profile)
    for b in plan.bring:
        if b.reason == "key" and not b.owned:
            price = _price(sim.snapshot, b.item.id)
            plan.notes.append(f"WARNING: you don't own {b.item.name}; buy or find it before this raid"
                              + (f" (~{price:,} RUB)." if price else "."))
        if b.reason == "gear" and b.item.name.startswith("Do NOT wear"):
            who = ", ".join(sorted({sim.graph.tasks[tid].name for tid in b.task_ids}))
            plan.notes.append(f"WARNING: {b.item.name.replace('Do NOT wear: ', 'no ')} allowed for [{who}].")
    for t, o in skipped:
        plan.notes.append(f"NOTE: [{t.name}] '{o.description}' needs different gear; deferred to a later raid.")

    ordered = _order_steps(chosen)
    extract_obj_in_plan = False
    for t, o in ordered:
        amount = _progress_amount(o, sim.sp)
        text = o.description
        if _is_kill(o):
            after = sim.sp.objective_counts.get(o.id, 0) + amount
            if after < o.count:
                text += f" (continue: {after}/{o.count})"
        kind = "extract" if o.type == "extract" else "objective"
        extract_obj_in_plan |= kind == "extract"
        plan.steps.append(RaidStep(kind, text, t.id, o.id, t.name, zone=", ".join(o.zones), tip=_tip(wiki, t.id)))
        if t.id not in plan.task_ids:
            plan.task_ids.append(t.id)
    if not extract_obj_in_plan:
        plan.steps.append(RaidStep("extract", "Extract."))
    if sim.strict:
        new = [sim.graph.tasks[tid] for tid in plan.task_ids
               if tid not in sim.accepted0 and tid not in sim.not_accepted]
        if new:
            by_trader: dict[str, list[str]] = {}
            for t in new:
                by_trader.setdefault(_trader_name(t), []).append(t.name)
            plan.notes.insert(0, "New quests (unlocked by earlier turn-ins; accept them first): " + "; ".join(
                f"{tr}: {', '.join(names)}" for tr, names in by_trader.items()))

    # apply progress
    for t, o in chosen:
        if _is_kill(o):
            c = sim.sp.objective_counts.get(o.id, 0) + _progress_amount(o, sim.sp)
            sim.sp.objective_counts[o.id] = c
            if c >= o.count:
                sim.sp.objectives_done.add(o.id)
        else:
            sim.sp.objectives_done.add(o.id)
        sim.sp.started.add(t.id)
    return plan


def _t_of(avail: list[Task], o: Objective) -> Task:
    for t in avail:
        if t.id == o.task_id:
            return t
    raise KeyError(o.task_id)


def _pack(sim: _Sim, map_name: str, cands: list[tuple[Task, Objective]],
          max_objectives: int = MAX_OBJECTIVES_PER_RAID):
    on_map = []
    for t, o in cands:
        allowed = _allowed_maps(t, o)
        if allowed is None or map_name in allowed:
            on_map.append((t, o))
    on_map.sort(key=lambda to: -_contribution(sim, to[0], to[1]))
    chosen: list[tuple[Task, Objective]] = []
    chosen_ids: set[str] = set()
    skipped: dict[str, tuple[Task, Objective]] = {}
    progress = True
    while progress:
        progress = False
        for t, o in on_map:
            if len(chosen) >= max_objectives:
                break
            if o.id in chosen_ids:
                continue
            dep = _dependency(t, o)
            if dep and dep not in sim.sp.objectives_done and dep not in chosen_ids:
                continue
            if not all(compatible(o, c) for _, c in chosen):
                skipped[o.id] = (t, o)
                continue
            chosen.append((t, o))
            chosen_ids.add(o.id)
            skipped.pop(o.id, None)
            progress = True
    return chosen, list(skipped.values())


def _contribution(sim: _Sim, task: Task, o: Objective) -> float:
    rem = _remaining_map_objs(task, sim.sp)
    if not rem:
        return 0.0
    val = _task_value(task, sim.graph) / len(rem)
    if _is_kill(o):
        left = max(1, o.count - sim.sp.objective_counts.get(o.id, 0))
        val *= _progress_amount(o, sim.sp) / left
    return val


ACCEPTED_BONUS = 2.0   # per accepted quest a raid works on: do what you've already picked up


def _score(sim: _Sim, chosen: list[tuple[Task, Objective]]) -> float:
    total = sum(_contribution(sim, t, o) for t, o in chosen)
    if sim.strict:
        total += ACCEPTED_BONUS * len({t.id for t, _ in chosen if t.id in sim.accepted0})
    seen: set[str] = set()
    for _, o in chosen:
        for alts in o.required_keys:
            if not alts:
                continue
            k = pick_key(alts, sim.snapshot, sim.profile)
            if k.id not in sim.profile.owned_keys and k.id not in seen:
                seen.add(k.id)
                total -= _price(sim.snapshot, k.id) / 100000
    return total


def _order_steps(chosen: list[tuple[Task, Objective]]) -> list[tuple[Task, Objective]]:
    def key(to: tuple[Task, Objective]):
        _, o = to
        return (1 if o.type == "extract" else 0, 1 if o.required_keys else 0, ", ".join(o.zones) or "~")
    seq = sorted(chosen, key=key)
    # make sure find-before-use inside a task survives the sort
    for _ in range(len(seq)):
        moved = False
        for i, (t, o) in enumerate(seq):
            dep = _dependency(t, o)
            if not dep:
                continue
            j = next((k for k, (_, x) in enumerate(seq) if x.id == dep), None)
            if j is not None and j > i:
                seq.insert(j, seq.pop(i))
                moved = True
                break
        if not moved:
            break
    return seq


# --------------------------------------------------------------------------- #
def _bring_text(b: BringItem) -> str:
    name = b.item.name
    s = f"{b.count}x {name}" if b.count > 1 else name
    if b.reason == "key" and b.owned:
        s += " (owned)"
    return s


def format_route(raids: list[RaidPlan]) -> str:
    """B0aty-style plain text: '=== Raid 1 - Customs ===', 'Bring:', numbered steps with [Task] tags, extract, turn-ins."""
    out: list[str] = []
    for r in raids:
        if r.map:
            out.append(f"=== Raid {r.index} \u2014 {r.map_name} ===")
        else:
            out.append(f"=== {r.map_name} ===")
        if r.bring:
            out.append("Bring: " + ", ".join(_bring_text(b) for b in r.bring))
        n = 0
        turnins: list[str] = []
        collects: list[str] = []
        extract_line = False
        for s in r.steps:
            if s.kind == "turnin":
                turnins.append(s.text.removeprefix("Turn in ").strip())
            elif s.kind == "collect":
                collects.append(f"{s.text} [{s.task_name}]" if s.task_name else s.text)
            elif s.kind == "note":
                out.append(s.text)
            elif s.kind == "extract" and not s.task_id:
                extract_line = True
            else:
                n += 1
                tag = f" [{s.task_name}]" if s.task_name else ""
                out.append(f"{n}. {s.text}{tag}")
                if s.tip:
                    out.append(f"   Tip: {s.tip}")
        later = [n for n in r.notes if "once you have" in n]
        for note in r.notes:
            if note in later[MAX_COLLECT_SHOWN:]:
                continue
            out.append(note if note.startswith(("NOTE:", "WARNING:")) else f"NOTE: {note}")
        if len(later) > MAX_COLLECT_SHOWN:
            out.append(f"NOTE: +{len(later) - MAX_COLLECT_SHOWN} more hand-in quests waiting on FIR items (see the FIR items list).")
        if collects:
            out.append("Collect (found-in-raid hand-ins; see the FIR items list): "
                       + "; ".join(collects[:MAX_COLLECT_SHOWN])
                       + (f"; +{len(collects) - MAX_COLLECT_SHOWN} more" if len(collects) > MAX_COLLECT_SHOWN else ""))
        if r.map:
            closing = "Extract." if extract_line or any(s.kind == "extract" for s in r.steps) else ""
            if turnins:
                closing = (closing + " " if closing else "") + "Turn in: " + ", ".join(turnins)
            if closing:
                out.append(closing)
        out.append("")
    return "\n".join(out).rstrip() + "\n"
