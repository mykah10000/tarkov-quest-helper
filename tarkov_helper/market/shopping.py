"""Shopping advisor. Owner: market worker."""
from __future__ import annotations

from dataclasses import dataclass, field

from tarkov_helper.market.providers import best_buy, flea_price, trader_price
from tarkov_helper.models import (
    FirLine, Item, ItemRef, Profile, Progress, RaidPlan, ShoppingLine, Snapshot,
)

BUCKET_ORDER = ["buy_now", "buy_later", "find_in_raid", "dont_sell"]
BUCKET_TITLES = {
    "buy_now": "BUY NOW",
    "buy_later": "BUY LATER",
    "find_in_raid": "FIND IN RAID",
    "dont_sell": "DON'T SELL",
}
CHEAP_KEY = 30_000
EXPENSIVE_KEY = 300_000
RESERVE_CAP = 50_000


@dataclass
class _Need:
    ref: ItemRef
    count: int = 0
    task_ids: set[str] = field(default_factory=set)
    first_raid: int | None = None
    is_key: bool = False
    fir: bool = False

    def note_raid(self, idx: int | None) -> None:
        if idx is not None and (self.first_raid is None or idx < self.first_raid):
            self.first_raid = idx


def _is_key(item: Item, reason: str) -> bool:
    return reason == "key" or "keys" in item.types


def _fmt(n: int) -> str:
    return f"{n:,} ₽"


def build_shopping_list(snapshot: Snapshot, profile: Profile, progress: Progress, route: list[RaidPlan],
                        fir_lines: list[FirLine], horizon: int = 5) -> list[ShoppingLine]:
    items = snapshot.item_by_id()
    needs: dict[str, _Need] = {}
    lines: list[ShoppingLine] = []

    # 1. route needs
    for raid in route:
        for b in raid.bring:
            it = items.get(b.item.id)
            if it is None or b.owned or b.item.id in profile.owned_keys:
                continue
            n = needs.setdefault(it.id, _Need(it.ref()))
            n.is_key = n.is_key or _is_key(it, b.reason)
            n.count += max(1, b.count)
            n.task_ids.update(b.task_ids)
            n.note_raid(raid.index)
    for n in needs.values():
        if n.is_key:
            n.count = 1

    # 2. fir lines
    seen_hold: set[str] = set()
    for fl in fir_lines:
        iid = fl.item.id
        if fl.missing > 0 and fl.found_in_raid:
            lines.append(ShoppingLine(
                fl.item, fl.missing, "find_in_raid", first_raid=fl.first_raid,
                reason="found-in-raid only (can't buy)", task_ids=list(fl.task_ids),
                uses=len(set(fl.task_ids)) or 1))
        elif fl.missing > 0 and iid in items:
            n = needs.setdefault(iid, _Need(items[iid].ref()))
            # hand-in may also appear as a bring item; don't double count
            n.count = max(n.count, fl.missing) if n.count else fl.missing
            n.task_ids.update(fl.task_ids)
            n.note_raid(fl.first_raid)
        if fl.status != "done" and iid not in seen_hold and (fl.have > 0 or (fl.found_in_raid and fl.need > 0)):
            seen_hold.add(iid)
            lines.append(ShoppingLine(
                fl.item, max(fl.have, 1) if fl.have else fl.need, "dont_sell", first_raid=fl.first_raid,
                reason="needed found-in-raid for quests" if fl.found_in_raid else "needed for quest hand-in",
                task_ids=list(fl.task_ids), uses=len(set(fl.task_ids)) or 1))

    # 3. price + allocate
    reserve = min(profile.roubles // 10, RESERVE_CAP)
    budget = max(0, profile.roubles - reserve)
    spent = 0

    def make(n: _Need) -> ShoppingLine:
        it = items[n.ref.id]
        bb = best_buy(it, profile, progress.completed)
        tp = trader_price(it, profile, progress.completed)
        line = ShoppingLine(
            n.ref, n.count, "buy_later", flea_price=flea_price(it),
            trader_price=tp.price_rub if tp else None, trader=tp.vendor if tp else "",
            uses=max(1, len(n.task_ids)), first_raid=n.first_raid, task_ids=sorted(n.task_ids))
        if bb is not None:
            line.unit_price = bb.price_rub
            line.total = bb.price_rub * n.count
            line.source = bb.vendor
        return line

    built = [(n, make(n)) for n in needs.values()]
    big = 10**9
    built.sort(key=lambda p: (p[0].first_raid if p[0].first_raid is not None else big - 1, -p[1].uses,
                              p[1].unit_price if p[1].unit_price is not None else big))
    for n, line in built:
        is_near = n.first_raid is None or n.first_raid <= horizon
        key_note = ""
        if n.is_key:
            if line.uses >= 2:
                key_note = f"multi-use key ({line.uses} quests)"
            elif line.unit_price is not None and line.unit_price < CHEAP_KEY:
                key_note = "cheap key"
        if line.unit_price is None:
            if n.fir:
                line.bucket, line.reason = "find_in_raid", "found-in-raid only"
            else:
                line.reason = "not purchasable yet (flea locked / trader LL)"
        elif not is_near:
            line.reason = f"needed in raid {n.first_raid}"
        elif spent + line.total <= budget:
            line.bucket = "buy_now"
            line.reason = key_note or "needed soon"
            spent += line.total
        else:
            line.reason = "over budget"
            if n.is_key and line.uses < 2 and line.unit_price > EXPENSIVE_KEY:
                line.reason += "; very expensive single-use key: find in raid, borrow, or consider skipping"
        lines.append(line)

    lines.sort(key=lambda l: BUCKET_ORDER.index(l.bucket))  # stable
    return lines


def format_shopping(lines: list[ShoppingLine], roubles: int) -> str:
    out: list[str] = []
    now_total = sum(l.total or 0 for l in lines if l.bucket == "buy_now")
    for bucket in BUCKET_ORDER:
        group = [l for l in lines if l.bucket == bucket]
        if not group:
            continue
        out.append(f"== {BUCKET_TITLES[bucket]} ==")
        for l in group:
            text = f"  {l.count}x {l.item.name}"
            if l.total is not None and bucket in ("buy_now", "buy_later"):
                text += f" - {_fmt(l.unit_price)} each = {_fmt(l.total)} ({l.source})"
            extras = []
            if l.flea_price is not None and l.source != "flea-market":
                extras.append(f"flea {_fmt(l.flea_price)}")
            if l.trader_price is not None and l.source == "flea-market":
                extras.append(f"{l.trader or 'trader'} {_fmt(l.trader_price)}")
            if extras:
                text += " [" + ", ".join(extras) + "]"
            if l.reason:
                text += f" - {l.reason}"
            out.append(text)
        if bucket == "buy_now":
            out.append(f"  Total: {_fmt(now_total)}")
        out.append("")
    out.append(f"Buy-now total: {_fmt(now_total)}")
    out.append(f"Budget: {_fmt(roubles)} | remaining after buy-now: {_fmt(roubles - now_total)}")
    return "\n".join(out)
