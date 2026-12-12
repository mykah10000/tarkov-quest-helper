"""Merge wiki-built tasks with tarkov.dev data (ids, items) and keep ids stable.

The wiki is the quest source, but game logs report BSG quest ids (the ids tarkov.dev uses). When
tarkov.dev is reachable we match tasks by normalized name and adopt its ids; the name->id and
wiki-item->item-id maps are persisted in db meta so ids stay stable when the API is later down.
"""
from __future__ import annotations

import json
from typing import Iterable

from tarkov_helper.data.db import Database
from tarkov_helper.data.wiki import MAP_NAMES, normalize_name
from tarkov_helper.models import Item, ItemRef, MapInfo, Objective, Progress, Task

META_TASK_IDS = "wiki_task_ids"   # {"wiki:<norm>": "<bsg id>"}
META_ITEM_IDS = "wiki_item_ids"   # {"wiki-item:<norm>": "<item id>"}


def load_id_maps(db: Database) -> tuple[dict[str, str], dict[str, str]]:
    def get(key: str) -> dict[str, str]:
        try:
            v = json.loads(db.get_meta(key, "{}") or "{}")
            return v if isinstance(v, dict) else {}
        except ValueError:
            return {}
    return get(META_TASK_IDS), get(META_ITEM_IDS)


def save_id_maps(db: Database, task_map: dict[str, str], item_map: dict[str, str]) -> None:
    db.set_meta(META_TASK_IDS, json.dumps(task_map))
    db.set_meta(META_ITEM_IDS, json.dumps(item_map))


def _task_index(api_tasks: Iterable[Task]) -> dict[str, Task]:
    idx: dict[str, Task] = {}
    for t in api_tasks:
        for key in (normalize_name(t.normalized_name), normalize_name(t.name)):
            if key:
                idx.setdefault(key, t)
    return idx


def build_item_index(items: Iterable[Item]) -> dict[str, ItemRef]:
    """normalized name / short name -> ItemRef (full names win over short names)."""
    idx: dict[str, ItemRef] = {}
    shorts: dict[str, ItemRef] = {}
    for it in items:
        if it.id.startswith("wiki-item:"):
            continue
        ref = it.ref()
        if it.name:
            idx.setdefault(normalize_name(it.name), ref)
        if it.short_name:
            shorts.setdefault(normalize_name(it.short_name), ref)
    for k, v in shorts.items():
        idx.setdefault(k, v)
    return idx


def match_tasks(wiki_tasks: list[Task], api_tasks: list[Task]) -> dict[str, str]:
    """{wiki id: tarkov.dev id} by normalized name; also enriches matched wiki tasks in place."""
    idx = _task_index(api_tasks)
    out: dict[str, str] = {}
    for t in wiki_tasks:
        api = idx.get(t.normalized_name) or idx.get(normalize_name(t.name))
        if not api:
            continue
        out[t.id] = api.id
        if api.wiki_link:
            t.wiki_link = api.wiki_link
        if api.min_level and api.min_level > 1:
            t.min_level = api.min_level
        t.kappa_required = t.kappa_required or api.kappa_required
        t.lightkeeper_required = t.lightkeeper_required or api.lightkeeper_required
        if api.experience and not t.experience:
            t.experience = api.experience
    return out


def match_items(tasks: list[Task], items: Iterable[Item]) -> dict[str, str]:
    """{wiki-item id: real item id} for every wiki-item ref in ``tasks`` that matches an item."""
    idx = build_item_index(items)
    out: dict[str, str] = {}
    for ref in iter_refs(tasks):
        if ref.id.startswith("wiki-item:") and ref.id not in out:
            hit = idx.get(ref.id.split(":", 1)[1])
            if hit:
                out[ref.id] = hit.id
    return out


def iter_refs(tasks: Iterable[Task]) -> Iterable[ItemRef]:
    for t in tasks:
        yield from t.reward_items
        for o in t.objectives:
            yield from o.items
            for grp in o.required_keys:
                yield from grp
            if o.marker_item:
                yield o.marker_item
            if o.quest_item:
                yield o.quest_item


def apply_id_maps(tasks: list[Task], task_map: dict[str, str], item_map: dict[str, str],
                  item_index: dict[str, ItemRef] | None = None) -> None:
    """Rewrite task ids (+ prereqs, objective ids) and item refs in place."""
    for t in tasks:
        old = t.id
        new = task_map.get(old, old)
        for r in t.prereqs:
            r.task_id = task_map.get(r.task_id, r.task_id)
        if new != old:
            t.id = new
            for o in t.objectives:
                o.task_id = new
                if o.id.startswith(old + ":"):
                    o.id = new + o.id[len(old):]
    by_id = {r.id: r for r in (item_index or {}).values()}

    def fix(ref: ItemRef | None) -> None:
        if ref and ref.id in item_map:
            new_id = item_map[ref.id]
            real = by_id.get(new_id)
            ref.id = new_id
            if real:
                ref.name, ref.short_name = real.name or ref.name, real.short_name or ref.short_name

    for ref in iter_refs(tasks):
        fix(ref)


def remap_progress(progress: Progress, task_map: dict[str, str], item_map: dict[str, str]) -> bool:
    """Rewrite ids in saved progress after ids changed. Returns True when anything changed."""
    changed = False

    def key(k: str) -> str:
        if k in task_map:
            return task_map[k]
        for old, new in task_map.items():  # objective ids: "<task id>:<n>"
            if k.startswith(old + ":"):
                return new + k[len(old):]
        return k

    for attr in ("completed", "failed", "started", "objectives_done"):
        cur: set[str] = getattr(progress, attr)
        new = {key(k) for k in cur}
        if new != cur:
            setattr(progress, attr, new)
            changed = True
    counts = {key(k): v for k, v in progress.objective_counts.items()}
    if counts != progress.objective_counts:
        progress.objective_counts = counts
        changed = True
    have: dict[str, int] = {}
    for k, v in progress.item_have.items():
        have[item_map.get(k, k)] = max(v, have.get(item_map.get(k, k), 0))
    if have != progress.item_have:
        progress.item_have = have
        changed = True
    return changed


def minimal_items(tasks: list[Task], existing_ids: set[str]) -> list[Item]:
    """Priceless Item rows for unresolved wiki-item refs (names for FIR/shopping when no API)."""
    keys: set[str] = set()
    for t in tasks:
        for o in t.objectives:
            for grp in o.required_keys:
                keys.update(r.id for r in grp)
    out: dict[str, Item] = {}
    for ref in iter_refs(tasks):
        if ref.id.startswith("wiki-item:") and ref.id not in existing_ids and ref.id not in out:
            out[ref.id] = Item(id=ref.id, name=ref.name, short_name=ref.short_name,
                               types=["keys"] if ref.id in keys else [])
    return list(out.values())


_MAP_DISPLAY = {v: k for k, v in reversed(list(MAP_NAMES.items()))}


def minimal_maps(tasks: list[Task]) -> list[MapInfo]:
    names: list[str] = []
    for t in tasks:
        for n in ([t.map] if t.map else []) + [m for o in t.objectives for m in o.maps]:
            if n and n not in names:
                names.append(n)
    return [MapInfo(id=n, name=_MAP_DISPLAY.get(n, n.replace("-", " ").title()), normalized_name=n)
            for n in names]
