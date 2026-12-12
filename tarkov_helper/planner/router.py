"""Raid route optimizer. Owner: planner worker."""
from __future__ import annotations

from tarkov_helper.models import Profile, Progress, RaidPlan, Snapshot, WikiInfo


def plan_route(snapshot: Snapshot, profile: Profile, progress: Progress, n_raids: int = 10,
               wiki: dict[str, WikiInfo] | None = None) -> list[RaidPlan]:
    raise NotImplementedError


def format_route(raids: list[RaidPlan]) -> str:
    """B0aty-style plain text: '=== Raid 1 - Customs ===', 'Bring:', numbered steps with [Task] tags, extract, turn-ins."""
    raise NotImplementedError
