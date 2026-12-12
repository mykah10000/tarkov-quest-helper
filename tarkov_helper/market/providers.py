"""Price providers. Owner: market worker."""
from __future__ import annotations

from typing import Protocol

from tarkov_helper.models import Item, Price, Profile


class PriceProvider(Protocol):
    name: str
    def refresh(self, items: list[Item]) -> list[Item]: ...


def best_buy(item: Item, profile: Profile, completed_tasks: set[str]) -> Price | None:
    """Cheapest offer you can legally use now (trader LL, task unlocks, flea level)."""
    raise NotImplementedError
