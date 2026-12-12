"""Per-raid bring list and objective compatibility. Owner: planner worker."""
from __future__ import annotations

from tarkov_helper.models import BringItem, ItemRef, Objective, Profile, Snapshot

_ARMOR_WORDS = ("armor", "armour", "plate carrier")


def _matches(banned: str, gear: str) -> bool:
    b, g = banned.lower().strip(), gear.lower().strip()
    if not b or not g:
        return False
    if b in g or g in b:
        return True
    if any(w in b for w in ("armor", "armour")):
        return any(w in g for w in _ARMOR_WORDS)
    return False


def _wear_conflict(not_wearing: list[str], wearing: list[list[str]]) -> bool:
    """wearing = alternative gear sets; conflict only if every set has a banned piece."""
    if not not_wearing or not wearing:
        return False
    return all(any(_matches(x, g) for x in not_wearing for g in gear_set) for gear_set in wearing)


def compatible(a: Objective, b: Objective) -> bool:
    """False if one loadout can't satisfy both (e.g. not_wearing body armor vs wearing set with armor,
    conflicting using_weapon lists). Mods stack, so weapon_mods never conflict."""
    if a.id == b.id:
        return True
    if _wear_conflict(a.not_wearing, b.wearing) or _wear_conflict(b.not_wearing, a.wearing):
        return False
    if a.using_weapon and b.using_weapon:
        wa = {w.lower() for w in a.using_weapon}
        wb = {w.lower() for w in b.using_weapon}
        if not wa & wb:
            return False
    return True


def _price(snapshot: Snapshot, item_id: str) -> int:
    it = snapshot.item_by_id().get(item_id)
    if it is None:
        return 10**9
    for p in (it.last_low_price, it.avg24h_price, it.base_price):
        if p:
            return p
    return 10**9


def pick_key(alternatives: list[ItemRef], snapshot: Snapshot, profile: Profile) -> ItemRef:
    """First alternative owned, else cheapest by price."""
    for k in alternatives:
        if k.id in profile.owned_keys:
            return k
    return min(alternatives, key=lambda k: _price(snapshot, k.id))


def bring_list(objectives: list[Objective], snapshot: Snapshot, profile: Profile) -> list[BringItem]:
    merged: dict[tuple[str, str], BringItem] = {}

    def add(ref: ItemRef, count: int, reason: str, task_id: str, owned: bool = False, sum_counts: bool = False):
        key = (ref.id or ref.name, reason)
        cur = merged.get(key)
        if cur is None:
            merged[key] = BringItem(ref, count, reason, [task_id], owned)
            return
        cur.count = cur.count + count if sum_counts else max(cur.count, count)
        if task_id not in cur.task_ids:
            cur.task_ids.append(task_id)

    for o in objectives:
        for alts in o.required_keys:
            if alts:
                k = pick_key(alts, snapshot, profile)
                add(k, 1, "key", o.task_id, k.id in profile.owned_keys)
        if o.type == "mark" and o.marker_item is not None:
            add(o.marker_item, max(1, o.count), "marker", o.task_id, sum_counts=True)
        elif o.type == "plantItem" and o.items:
            add(o.items[0], max(1, o.count), "plant", o.task_id, sum_counts=True)
        elif o.type == "plantQuestItem" and o.quest_item is not None:
            q = o.quest_item
            add(ItemRef(q.id, f"{q.name} (found earlier in the quest chain)", q.short_name), 1, "plant", o.task_id)
        if o.wearing:
            for g in o.wearing[0]:
                add(ItemRef("", f"Wear: {g}"), 1, "gear", o.task_id)
        for x in o.not_wearing:
            add(ItemRef("", f"Do NOT wear: {x}"), 1, "gear", o.task_id)
        for m in o.weapon_mods:
            add(ItemRef("", f"Weapon with {m}"), 1, "gear", o.task_id)
        if o.using_weapon:
            named = [w for w in o.using_weapon if w.strip().lower() not in ("weapons", "weapon")]
            if named:
                add(ItemRef("", "Weapon: " + " / ".join(named)), 1, "gear", o.task_id)
    return list(merged.values())
