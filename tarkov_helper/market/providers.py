"""Price providers. Owner: market worker."""
from __future__ import annotations

from typing import Protocol

from tarkov_helper.models import Item, Price, Profile

FLEA = "flea-market"
TARKOV_MARKET_URL = "https://api.tarkov-market.app/api/v1/items/all"


class PriceProvider(Protocol):
    name: str
    def refresh(self, items: list[Item]) -> list[Item]: ...


def _flea_allowed(item: Item, profile: Profile) -> bool:
    if not profile.flea_unlocked:
        return False
    return item.min_level_for_flea is None or profile.level >= item.min_level_for_flea


def _trader_allowed(p: Price, profile: Profile, completed_tasks: set[str]) -> bool:
    if profile.trader_level(p.vendor) < (p.min_trader_level or 1):
        return False
    return p.task_unlock_id is None or p.task_unlock_id in completed_tasks


def trader_price(item: Item, profile: Profile, completed_tasks: set[str]) -> Price | None:
    """Cheapest trader offer you can use now."""
    offers = [p for p in item.buy_for if p.vendor != FLEA and _trader_allowed(p, profile, completed_tasks)]
    return min(offers, key=lambda p: p.price_rub, default=None)


def flea_price(item: Item) -> int | None:
    """Reference flea price: lowest current listing, else 24h average."""
    return item.last_low_price or item.avg24h_price or None


def best_buy(item: Item, profile: Profile, completed_tasks: set[str]) -> Price | None:
    """Cheapest offer you can legally use now (trader LL, task unlocks, flea level)."""
    options: list[Price] = []
    for p in item.buy_for:
        if p.vendor == FLEA:
            if _flea_allowed(item, profile):
                options.append(p)
        elif _trader_allowed(p, profile, completed_tasks):
            options.append(p)
    return min(options, key=lambda p: p.price_rub, default=None)


class TarkovDevPrices:
    """Refreshes prices from tarkov.dev (needs network via TarkovDevClient)."""
    name = "tarkov.dev"

    def refresh(self, items: list[Item]) -> list[Item]:
        from tarkov_helper.data.api import TarkovDevClient  # lazy: owned by the data worker

        fresh = {i.id: i for i in TarkovDevClient().fetch_items()}
        if not items:
            return list(fresh.values())
        out = []
        for it in items:
            f = fresh.get(it.id)
            if f is not None:
                it.avg24h_price = f.avg24h_price
                it.last_low_price = f.last_low_price
                it.buy_for = f.buy_for
                it.sell_for = f.sell_for
                it.min_level_for_flea = f.min_level_for_flea
                it.updated = f.updated
            out.append(it)
        return out


class TarkovMarketPrices:
    """Optional provider for users with a paid tarkov-market API key.

    Endpoint/header/field names are from memory of the public API docs; verify
    against your tarkov-market API docs. Never scrapes the website.
    Response: JSON list of {name, shortName, bsgId, price, avg24hPrice, traderPrice, ...}.
    """
    name = "tarkov-market"

    def __init__(self, api_key: str, url: str = TARKOV_MARKET_URL, timeout: float = 30.0):
        self.api_key = api_key
        self.url = url
        self.timeout = timeout

    def _fetch(self) -> list[dict]:
        import httpx

        r = httpx.get(self.url, headers={"x-api-key": self.api_key}, timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, list) else data.get("items", [])

    def refresh(self, items: list[Item]) -> list[Item]:
        rows = self._fetch()
        by_bsg = {str(r["bsgId"]): r for r in rows if r.get("bsgId")}
        by_name: dict[str, dict] = {}
        for r in rows:
            for key in (r.get("name"), r.get("shortName")):
                if key:
                    by_name.setdefault(key.strip().lower(), r)
        for it in items:
            row = by_bsg.get(it.id) or by_name.get(it.name.strip().lower())
            if row is None:
                continue
            price = row.get("price") or 0
            avg = row.get("avg24hPrice") or 0
            if price > 0:
                it.last_low_price = int(price)
            if avg > 0:
                it.avg24h_price = int(avg)
        return items
