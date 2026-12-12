"""Refresh logic: tasks/maps daily, prices every N minutes, wiki lazily. Owner: data worker."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import httpx

from tarkov_helper.data.api import ApiUnavailable, TarkovDevClient
from tarkov_helper.data.db import Database
from tarkov_helper.data.wiki import fetch_wiki, wiki_fallback_tasks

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


def sync(db: Database, force: bool = False, prices_only: bool = False, with_wiki: bool = False,
         allow_wiki_fallback: bool = False, client: TarkovDevClient | None = None,
         tasks_refresh_hours: int = TASKS_REFRESH_HOURS,
         prices_refresh_minutes: int = PRICES_REFRESH_MINUTES,
         wiki_limit: int | None = None) -> SyncResult:
    """Refresh what is stale. Never raises on network trouble; see SyncResult.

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
