"""Apply log events to a Progress object. Owner: tracking worker."""
from __future__ import annotations

from tarkov_helper.models import LogEvent, Progress


def apply_event(progress: Progress, event: LogEvent) -> bool:
    """Mutate ``progress`` according to a quest event. Returns True if anything changed.

    Unknown task ids are recorded as-is (they may be real BSG ids absent from a snapshot).
    """
    task_id = event.data.get("task_id") if event.data else None
    if not task_id:
        return False
    if event.kind == "quest_started":
        if task_id in progress.started:
            return False
        progress.started.add(task_id)
        return True
    if event.kind == "quest_completed":
        changed = task_id not in progress.completed
        progress.completed.add(task_id)
        if task_id in progress.started:
            progress.started.discard(task_id)
            changed = True
        if task_id in progress.failed:
            progress.failed.discard(task_id)
            changed = True
        return changed
    if event.kind == "quest_failed":
        if task_id in progress.failed:
            return False
        progress.failed.add(task_id)
        return True
    return False
