"""Refresh logic: tasks/maps daily, prices every N minutes, wiki lazily. Owner: data worker."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx

from tarkov_helper.data.api import ApiUnavailable, TarkovDevClient
from tarkov_helper.data.db import Database
from tarkov_helper.data import merge
from tarkov_helper.data.wiki import fetch_wiki, wiki_fallback_tasks, wiki_quests

TASKS_REFRESH_HOURS = 24      # mirrors Settings.tasks_refresh_hours default
PRICES_REFRESH_MINUTES = 15   # mirrors Settings.prices_refresh_minutes default


@dataclass
class SyncResult:
    ok: bool
    used_cache: bool = False
    tasks: int = 0
    items: int = 0
    maps: int = 0
    wiki: int = 0
    messages: list[str] = field(default_factory=list)


def _stale(db: Database, key: str, max_age: timedelta) -> bool:
    val = db.get_meta(key)
    if not val:
        return True
    try:
        ts = datetime.fromisoformat(val)
    except ValueError:
        return True
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - ts >= max_age


def _sync_api_primary(db: Database, force: bool = False, prices_only: bool = False, with_wiki: bool = False,
         allow_wiki_fallback: bool = False, client: TarkovDevClient | None = None,
         tasks_refresh_hours: int = TASKS_REFRESH_HOURS,
         prices_refresh_minutes: int = PRICES_REFRESH_MINUTES,
         wiki_limit: int | None = None, **_unused) -> SyncResult:
    """(quest_source="tarkov.dev") Refresh what is stale. Never raises on network trouble; see SyncResult.

    - tasks/maps: older than ``tasks_refresh_hours`` (meta ``tasks_updated``)
    - prices: older than ``prices_refresh_minutes`` (meta ``prices_updated``)
    - tarkov.dev down: keep the cache (``used_cache=True``); with an empty db fall back to the
      wiki quest graph only if ``force`` or ``allow_wiki_fallback`` (ids are ``wiki:...`` and
      cannot be matched by log tracking).
    """
    res = SyncResult(ok=True)
    need_tasks = not prices_only and (
        force or not db.has_data() or _stale(db, "tasks_updated", timedelta(hours=tasks_refresh_hours)))
    need_prices = force or db.count("items") == 0 or _stale(
        db, "prices_updated", timedelta(minutes=prices_refresh_minutes))

    if need_tasks or need_prices:
        own = client is None
        api = client or TarkovDevClient()
        try:
            if need_tasks:
                tasks = api.fetch_tasks()
                maps = api.fetch_maps()
                flea = api.fetch_flea_min_level()
                traders = api.fetch_traders()
                db.save_tasks(tasks)
                db.save_maps(maps)
                db.set_meta("flea_min_level", str(flea))
                db.set_meta("traders", json.dumps(traders))
                db.set_meta("game_mode", api.game_mode)
                res.messages.append(f"tasks refreshed ({len(tasks)} tasks, {len(maps)} maps)")
            if need_prices:
                items = api.fetch_items()
                db.save_items(items)
                db.set_meta("fetched", datetime.now(timezone.utc).isoformat(timespec="seconds"))
                res.messages.append(f"prices refreshed ({len(items)} items)")
        except ApiUnavailable as exc:
            if db.has_data():
                res.used_cache = True
                res.messages.append(f"tarkov.dev unavailable ({exc}); using cached data")
            elif force or allow_wiki_fallback:
                res.messages.append(f"tarkov.dev unavailable ({exc}); building rough quest list from the wiki")
                try:
                    tasks = wiki_fallback_tasks()
                except (httpx.HTTPError, ValueError) as werr:
                    tasks = []
                    res.messages.append(f"wiki fallback failed: {werr!r}")
                if tasks:
                    db.save_tasks(tasks)
                    res.messages.append(
                        f"wiki fallback: {len(tasks)} quests (no items/prices; log tracking disabled "
                        "for these ids). Sync again when tarkov.dev is back.")
                else:
                    res.ok = False
            else:
                res.ok = False
                res.messages.append(
                    f"tarkov.dev unavailable ({exc}) and no cached data. Try again later, "
                    "or sync with the wiki fallback enabled.")
        finally:
            if own:
                api.close()
    else:
        res.used_cache = True
        res.messages.append("data is up to date")

    if with_wiki and db.has_data():
        have = db.load_all_wiki()
        n = 0
        for t in db.load_tasks():
            if t.id in have:
                continue
            if wiki_limit is not None and n >= wiki_limit:
                break
            try:
                db.save_wiki(fetch_wiki(t.id, t.name))
                n += 1
            except (LookupError, httpx.HTTPError, ValueError) as exc:
                res.messages.append(f"wiki: {t.name}: {exc!r}")
        res.wiki = n
        res.messages.append(f"wiki pages fetched: {n}")

    res.tasks, res.items, res.maps = db.count("tasks"), db.count("items"), db.count("maps")
    return res


def sync(db: Database, force: bool = False, prices_only: bool = False, with_wiki: bool = False,
         allow_wiki_fallback: bool = False, client: TarkovDevClient | None = None,
         tasks_refresh_hours: int = TASKS_REFRESH_HOURS,
         prices_refresh_minutes: int = PRICES_REFRESH_MINUTES,
         wiki_limit: int | None = None, quest_source: str = "wiki",
         wiki_client: httpx.Client | None = None) -> SyncResult:
    """Refresh quests, items/prices and maps. ``quest_source`` is ``"wiki"`` (Fandom Quests page is
    the quest list; tarkov.dev only enriches ids/items/prices) or ``"tarkov.dev"`` (old behaviour)."""
    if quest_source == "tarkov.dev":
        return _sync_api_primary(db, force, prices_only, with_wiki, allow_wiki_fallback, client,
                                 tasks_refresh_hours, prices_refresh_minutes, wiki_limit)
    return _sync_wiki_primary(db, force, prices_only, with_wiki, client, tasks_refresh_hours,
                              prices_refresh_minutes, wiki_limit, wiki_client)


def _sync_wiki_primary(db, force, prices_only, with_wiki, client, tasks_refresh_hours,
                       prices_refresh_minutes, wiki_limit, wiki_client) -> SyncResult:
    res = SyncResult(ok=True)
    need_tasks = not prices_only and (
        force or not db.has_data() or _stale(db, "tasks_updated", timedelta(hours=tasks_refresh_hours)))
    need_prices = force or db.count("items") == 0 or _stale(
        db, "prices_updated", timedelta(minutes=prices_refresh_minutes))
    # minimal placeholder items must not count as a price refresh
    if not force and db.get_meta("prices_updated") is None:
        need_prices = True

    tasks: list = []
    infos: dict = {}
    if need_tasks:
        try:
            tasks, infos = wiki_quests(client=wiki_client, throttle=wiki_client is None)
            if not tasks:
                raise LookupError("wiki quest list is empty")
        except (httpx.HTTPError, ValueError, LookupError, KeyError) as exc:
            need_tasks = False
            if db.has_data():
                res.used_cache = True
                res.messages.append(f"wiki unavailable ({exc!r}); using cached quests")
            else:
                res.ok = False
                res.messages.append(f"wiki unavailable ({exc!r}) and no cached data")
    if not res.ok:
        res.tasks, res.items, res.maps = db.count("tasks"), db.count("items"), db.count("maps")
        return res

    api = client or TarkovDevClient()
    api_items = api_tasks = api_maps = None
    flea = traders = None
    try:
        if need_tasks or need_prices:
            api_items = api.fetch_items()
        if need_tasks:
            api_tasks = api.fetch_tasks()
            api_maps = api.fetch_maps()
            flea = api.fetch_flea_min_level()
            traders = api.fetch_traders()
    except ApiUnavailable as exc:
        res.messages.append(f"tarkov.dev unavailable ({exc}); quests from the wiki, no fresh prices")
        if not need_tasks:
            res.used_cache = True

    if need_tasks and not api_tasks:
        # GraphQL down: the static JSON mirror still gives every quest's game id, so progress
        # from the game logs (which uses those ids) lines up with the wiki quests.
        try:
            api_tasks = api.fetch_static_tasks()
            res.messages.append(f"quest ids from tarkov.dev's static mirror ({len(api_tasks)} quests)")
        except ApiUnavailable as exc:
            res.messages.append(f"tarkov.dev static mirror unavailable ({exc}); quest ids stay wiki ids")
        except Exception as exc:  # never fail a sync over the id enrichment
            res.messages.append(f"tarkov.dev static mirror failed ({exc!r})")
    if client is None:
        api.close()

    task_map, item_map = merge.load_id_maps(db)
    if need_tasks:
        if api_tasks:
            task_map.update(merge.match_tasks(tasks, api_tasks))
        item_source = api_items if api_items else db.load_items()
        item_index = merge.build_item_index(item_source)
        item_map.update(merge.match_items(tasks, item_source))
        merge.apply_id_maps(tasks, task_map, item_map, item_index)
        for old_id, info in list(infos.items()):
            new_id = task_map.get(old_id, old_id)
            info.task_id = new_id
            db.save_wiki(info)
            res.wiki += 1
        db.save_tasks(tasks)
        merge.save_id_maps(db, task_map, item_map)
        res.messages.append(f"quests refreshed from the wiki ({len(tasks)} quests)")
        if api_maps:
            db.save_maps(api_maps)
            db.set_meta("flea_min_level", str(flea))
            db.set_meta("traders", json.dumps(traders))
            db.set_meta("game_mode", api.game_mode)
        progress = db.load_progress()
        if merge.remap_progress(progress, task_map, item_map):
            db.save_progress(progress)
            res.messages.append("saved progress remapped to new ids")
    if api_items:
        db.save_items(api_items)
        db.set_meta("fetched", datetime.now(timezone.utc).isoformat(timespec="seconds"))
        res.messages.append(f"prices refreshed ({len(api_items)} items)")
        if not need_tasks:  # resolve wiki-item refs of cached quests against the fresh item list
            cached = db.load_tasks()
            imap = merge.match_items(cached, api_items)
            if imap:
                merge.apply_id_maps(cached, {}, imap, merge.build_item_index(api_items))
                _save_tasks_keep_meta(db, cached)
                item_map.update(imap)
                merge.save_id_maps(db, task_map, item_map)
                progress = db.load_progress()
                if merge.remap_progress(progress, {}, imap):
                    db.save_progress(progress)

    if not need_tasks:
        _attach_game_ids(db, res, client)

    # placeholders so FIR / shopping lists still show names without tarkov.dev
    cur_tasks = tasks if need_tasks else db.load_tasks()
    have_ids = {i.id for i in db.load_items()} if db.count("items") else set()
    extra = merge.minimal_items(cur_tasks, have_ids)
    if extra:
        prev = db.get_meta("prices_updated")
        db.save_items(extra)
        if prev is None:
            db.delete_meta("prices_updated")
        else:
            db.set_meta("prices_updated", prev)
    if db.count("maps") == 0 and cur_tasks:
        db.save_maps(merge.minimal_maps(cur_tasks))

    if with_wiki and db.has_data():
        _fetch_missing_wiki(db, res, wiki_limit)
    if not need_tasks and not api_items and not res.messages:
        res.used_cache = True
        res.messages.append("data is up to date")
    res.tasks, res.items, res.maps = db.count("tasks"), db.count("items"), db.count("maps")
    return res


def _attach_game_ids(db: Database, res: SyncResult, client=None) -> None:
    """Cached wiki quests still on wiki ids ("wiki:debut") get their game ids from the static mirror.

    Progress from the game logs uses game ids, so without this nothing you started or finished
    matches a quest. Retried at most every 12 hours while some quests stay unmatched.
    """
    cached = db.load_tasks()
    if not any(t.id.startswith("wiki:") for t in cached):
        return
    last = db.get_meta("game_ids_checked")
    if last:
        try:
            if datetime.now(timezone.utc) - datetime.fromisoformat(last) < timedelta(hours=12):
                return
        except ValueError:
            pass
    api = client or TarkovDevClient()
    try:
        static = api.fetch_static_tasks()
    except ApiUnavailable as exc:
        res.messages.append(f"tarkov.dev static mirror unavailable ({exc})")
        return
    finally:
        if client is None:
            api.close()
    db.set_meta("game_ids_checked", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    wiki_only = [t for t in cached if t.id.startswith("wiki:")]
    taken = {t.id for t in cached}
    tmap: dict[str, str] = {}
    for old, new in merge.match_tasks(wiki_only, static).items():
        if new not in taken:          # two wiki pages for one quest: keep the first
            tmap[old] = new
            taken.add(new)
    if not tmap:
        return
    task_map, item_map = merge.load_id_maps(db)
    task_map.update(tmap)
    merge.apply_id_maps(cached, tmap, {}, {})
    for old, new in tmap.items():
        info = db.load_wiki(old)
        if info is not None:
            info.task_id = new
            db.save_wiki(info)
    _save_tasks_keep_meta(db, cached)
    merge.save_id_maps(db, task_map, item_map)
    progress = db.load_progress()
    if merge.remap_progress(progress, tmap, {}):
        db.save_progress(progress)
    res.messages.append(f"{len(tmap)} quests linked to their game ids (progress from the game logs now matches)")


def _save_tasks_keep_meta(db: Database, tasks: list) -> None:
    prev = db.get_meta("tasks_updated")
    db.save_tasks(tasks)
    if prev:
        db.set_meta("tasks_updated", prev)


def _fetch_missing_wiki(db: Database, res: SyncResult, wiki_limit: int | None) -> None:
    have = db.load_all_wiki()
    n = 0
    for t in db.load_tasks():
        if t.id in have:
            continue
        if wiki_limit is not None and n >= wiki_limit:
            break
        try:
            db.save_wiki(fetch_wiki(t.id, t.name))
            n += 1
        except (LookupError, httpx.HTTPError, ValueError) as exc:
            res.messages.append(f"wiki: {t.name}: {exc!r}")
    res.wiki += n
    res.messages.append(f"wiki pages fetched: {n}")
