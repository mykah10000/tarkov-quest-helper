"""Quest dependency graph. Owner: planner worker."""
from __future__ import annotations

from tarkov_helper.models import Profile, Progress, Snapshot, Task


class QuestGraph:
    def __init__(self, snapshot: Snapshot): raise NotImplementedError
    def children(self, task_id: str) -> list[str]: raise NotImplementedError
    def descendants_count(self, task_id: str) -> int: raise NotImplementedError
    def locked_reason(self, task: Task, profile: Profile, progress: Progress) -> str | None:
        """None if the task can be started/worked now, else a human reason ("needs level 6", "needs Checking")."""
        raise NotImplementedError
    def available(self, profile: Profile, progress: Progress) -> list[Task]: raise NotImplementedError
