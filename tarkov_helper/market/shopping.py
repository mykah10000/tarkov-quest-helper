"""Shopping advisor. Owner: market worker."""
from __future__ import annotations

from tarkov_helper.models import FirLine, Profile, Progress, RaidPlan, ShoppingLine, Snapshot


def build_shopping_list(snapshot: Snapshot, profile: Profile, progress: Progress, route: list[RaidPlan],
                        fir_lines: list[FirLine], horizon: int = 5) -> list[ShoppingLine]:
    raise NotImplementedError


def format_shopping(lines: list[ShoppingLine], roubles: int) -> str:
    raise NotImplementedError
