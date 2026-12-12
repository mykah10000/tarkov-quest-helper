"""Found-in-raid / hand-in item checklist. Owner: planner worker."""
from __future__ import annotations

from tarkov_helper.models import FirLine, Profile, Progress, RaidPlan, Snapshot


def build_fir_checklist(snapshot: Snapshot, profile: Profile, progress: Progress,
                        route: list[RaidPlan] | None = None, include_non_fir: bool = True) -> list[FirLine]:
    raise NotImplementedError
