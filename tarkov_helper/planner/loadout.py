"""Per-raid bring list and objective compatibility. Owner: planner worker."""
from __future__ import annotations

from tarkov_helper.models import BringItem, Objective, Profile, Snapshot


def compatible(a: Objective, b: Objective) -> bool:
    """False if one loadout can't satisfy both (e.g. not_wearing body armor vs wearing set with armor,
    conflicting using_weapon lists)."""
    raise NotImplementedError


def bring_list(objectives: list[Objective], snapshot: Snapshot, profile: Profile) -> list[BringItem]:
    raise NotImplementedError
