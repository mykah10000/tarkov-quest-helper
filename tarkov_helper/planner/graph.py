"""Quest dependency graph. Owner: planner worker."""
from __future__ import annotations

from tarkov_helper.models import Profile, Progress, Snapshot, Task


class QuestGraph:
    """DAG built from ``Task.prereqs``.

    Edge prereq -> child for every TaskRequirement, regardless of status
    (a "failed" requirement is an alternative branch, but it still orders tasks).
    """

    def __init__(self, snapshot: Snapshot):
        self.snapshot = snapshot
        self.tasks: dict[str, Task] = {t.id: t for t in snapshot.tasks}
        self._children: dict[str, list[str]] = {t.id: [] for t in snapshot.tasks}
        for t in snapshot.tasks:
            for req in t.prereqs:
                if req.task_id in self._children and t.id not in self._children[req.task_id]:
                    self._children[req.task_id].append(t.id)
        self._desc_memo: dict[str, int] = {}

    def children(self, task_id: str) -> list[str]:
        return list(self._children.get(task_id, []))

    def descendants_count(self, task_id: str) -> int:
        if task_id in self._desc_memo:
            return self._desc_memo[task_id]
        seen: set[str] = set()
        stack = list(self._children.get(task_id, []))
        while stack:  # visited set guards against cycles
            cur = stack.pop()
            if cur in seen or cur == task_id:
                continue
            seen.add(cur)
            stack.extend(self._children.get(cur, []))
        self._desc_memo[task_id] = len(seen)
        return len(seen)

    def locked_reason(self, task: Task, profile: Profile, progress: Progress) -> str | None:
        """None if the task can be started/worked now, else a human reason.

        Trader reputation / spent-roubles requirements are ignored (not tracked).
        """
        if task.id in progress.completed:
            return "already completed"
        if task.id in progress.failed:
            return "already failed"
        if profile.level < task.min_level:
            return f"needs level {task.min_level}"
        if task.trader in getattr(profile, "locked_traders", set()):
            return f"{task.trader.title()} is locked"
        for req in task.prereqs:
            pre = self.tasks.get(req.task_id)
            if pre is None:
                continue
            status = progress.task_status(req.task_id)
            wanted = set(req.statuses or ["complete"])
            ok = (
                ("complete" in wanted and status == "complete")
                or ("active" in wanted and status in ("active", "complete"))
                or ("failed" in wanted and status == "failed")
            )
            if not ok:
                if wanted == {"failed"}:
                    return f"needs {pre.name} failed"
                return f"needs {pre.name}"
        for tr in task.trader_reqs:
            if tr.requirement_type == "level" and profile.trader_level(tr.trader) < tr.value:
                return f"needs {tr.trader.capitalize()} LL{int(tr.value)}"
        return None

    def available(self, profile: Profile, progress: Progress) -> list[Task]:
        return [t for t in self.snapshot.tasks if self.locked_reason(t, profile, progress) is None]
