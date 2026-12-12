"""tarkov.dev GraphQL client. Owner: data worker.

The query shapes follow the real schema (the-hideout/tarkov-api schema-static.mjs):
``requiredKeys`` and ``wearing``/``usingWeaponMods`` are ``[[Item]]`` (inner list =
alternatives), ``usingWeapon``/``notWearing`` are ``[Item]``, ``gameMode`` is an
enum and is therefore passed unquoted.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

import httpx

from tarkov_helper.models import (
    GAME_MODE, Item, ItemRef, Lock, MapInfo, Objective, Price, Snapshot, Task,
    TaskRequirement, TraderRequirement,
)

ENDPOINT = "https://api.tarkov.dev/graphql"
USER_AGENT = "tarkov-quest-helper/0.1 (personal companion app)"
FLEA_VENDOR = "flea-market"
DEFAULT_FLEA_MIN_LEVEL = 15

TASKS_PAGE = 250
ITEMS_PAGE = 1000

_ITEM = "id name shortName"

TASKS_QUERY = """
query {
  tasks(gameMode: %(mode)s, lang: en, limit: %(limit)d, offset: %(offset)d) {
    id name normalizedName wikiLink minPlayerLevel experience kappaRequired lightkeeperRequired
    trader { normalizedName }
    map { normalizedName }
    taskRequirements { task { id } status }
    traderRequirements { trader { normalizedName } requirementType compareMethod value }
    objectives {
      id type description optional
      maps { normalizedName }
      ... on TaskObjectiveItem {
        items { %(item)s } count foundInRaid
        zones { id map { normalizedName } }
        requiredKeys { %(item)s }
      }
      ... on TaskObjectiveShoot {
        targetNames count zoneNames
        requiredKeys { %(item)s }
        usingWeapon { %(item)s }
        usingWeaponMods { %(item)s }
        wearing { %(item)s }
        notWearing { %(item)s }
        distance { value compareMethod }
      }
      ... on TaskObjectiveQuestItem {
        questItem { %(item)s } count
        possibleLocations { map { normalizedName } }
        requiredKeys { %(item)s }
      }
      ... on TaskObjectiveMark {
        markerItem { %(item)s }
        requiredKeys { %(item)s }
      }
      ... on TaskObjectiveBasic {
        zones { id }
        requiredKeys { %(item)s }
      }
      ... on TaskObjectiveExtract { exitName }
      ... on TaskObjectiveBuildItem { item { %(item)s } }
      ... on TaskObjectiveUseItem { useAny { %(item)s } count zoneNames }
    }
    finishRewards { items { item { %(item)s } count } }
  }
}
"""

ITEMS_QUERY = """
query {
  items(gameMode: %(mode)s, lang: en, limit: %(limit)d, offset: %(offset)d) {
    id name shortName types basePrice avg24hPrice lastLowPrice minLevelForFlea wikiLink updated
    buyFor { vendor { normalizedName ... on TraderOffer { minTraderLevel taskUnlock { id } } } priceRUB }
    sellFor { vendor { normalizedName } priceRUB }
  }
}
"""

MAPS_QUERY = """
query {
  maps(gameMode: %(mode)s, lang: en) {
    id name normalizedName nameId minPlayerLevel
    locks { lockType key { %(item)s } needsPower }
    extracts { name }
  }
}
"""

FLEA_QUERY = "query { fleaMarket(gameMode: %(mode)s) { minPlayerLevel } }"
TRADERS_QUERY = "query { traders(gameMode: %(mode)s, lang: en) { normalizedName } }"


class ApiUnavailable(RuntimeError):
    """Raised when tarkov.dev is down / returns errors; callers fall back to cache."""


# --------------------------------------------------------------------------- #
# Mapping helpers (module level so tests can use them directly)
# --------------------------------------------------------------------------- #
def _ref(d: dict | None) -> ItemRef | None:
    if not d or not d.get("id"):
        return None
    return ItemRef(str(d["id"]), d.get("name") or "", d.get("shortName") or "")


def _refs(lst: list | None) -> list[ItemRef]:
    return [r for r in (_ref(x) for x in (lst or [])) if r]


def _ref_groups(lst: list | None) -> list[list[ItemRef]]:
    """Normalise ``[[Item]]`` (or, defensively, ``[Item]``) to list of alternative-lists."""
    out: list[list[ItemRef]] = []
    for g in lst or []:
        if isinstance(g, dict):
            g = [g]
        refs = _refs(g)
        if refs:
            out.append(refs)
    return out


def _names(lst: list | None) -> list[str]:
    return [r.name or r.short_name for r in _refs(lst)]


def map_objective(task_id: str, o: dict) -> Objective:
    maps = [m["normalizedName"] for m in (o.get("maps") or []) if m and m.get("normalizedName")]
    obj = Objective(
        id=str(o.get("id") or f"{task_id}:{len(maps)}"),
        task_id=task_id,
        type=o.get("type") or "",
        description=o.get("description") or "",
        maps=maps,
        optional=bool(o.get("optional")),
        count=int(o.get("count") or 1),
        found_in_raid=bool(o.get("foundInRaid")),
    )
    items = _refs(o.get("items"))
    if not items and o.get("useAny"):
        items = _refs(o["useAny"])
    if not items and o.get("item"):
        items = _refs([o["item"]])
    obj.items = items
    obj.required_keys = _ref_groups(o.get("requiredKeys"))
    zones: list[str] = []
    for z in o.get("zoneNames") or []:
        if z:
            zones.append(z)
    if o.get("exitName"):
        zones.append(o["exitName"])
    if not zones:
        zones = [str(z["id"]) for z in (o.get("zones") or []) if z and z.get("id")]
    obj.zones = zones
    if o.get("targetNames"):
        obj.target = ", ".join(t for t in o["targetNames"] if t)
    obj.using_weapon = _names(o.get("usingWeapon"))
    obj.wearing = [[r.name or r.short_name for r in g] for g in _ref_groups(o.get("wearing"))]
    obj.not_wearing = _names(o.get("notWearing"))
    mods: list[str] = []
    for g in _ref_groups(o.get("usingWeaponMods")):
        for r in g:
            n = r.name or r.short_name
            if n and n not in mods:
                mods.append(n)
    obj.weapon_mods = mods
    dist = o.get("distance")
    if dist and dist.get("value") is not None:
        obj.distance = int(dist["value"])
    obj.marker_item = _ref(o.get("markerItem"))
    obj.quest_item = _ref(o.get("questItem"))
    # quest-item objectives can list possible locations on other maps; keep maps as given
    if not obj.maps and o.get("possibleLocations"):
        for loc in o["possibleLocations"]:
            n = ((loc or {}).get("map") or {}).get("normalizedName")
            if n and n not in obj.maps:
                obj.maps.append(n)
    return obj


def map_task(t: dict) -> Task:
    tid = str(t["id"])
    reward_items: list[ItemRef] = []
    for ci in ((t.get("finishRewards") or {}).get("items") or []):
        r = _ref((ci or {}).get("item"))
        if r:
            reward_items.append(r)
    return Task(
        id=tid,
        name=t.get("name") or "",
        normalized_name=t.get("normalizedName") or "",
        trader=((t.get("trader") or {}).get("normalizedName")) or "",
        map=((t.get("map") or {}).get("normalizedName")) or None,
        min_level=int(t.get("minPlayerLevel") or 1),
        experience=int(t.get("experience") or 0),
        kappa_required=bool(t.get("kappaRequired")),
        lightkeeper_required=bool(t.get("lightkeeperRequired")),
        wiki_link=t.get("wikiLink") or "",
        prereqs=[
            TaskRequirement(str(r["task"]["id"]), [s.lower() for s in (r.get("status") or ["complete"])])
            for r in (t.get("taskRequirements") or [])
            if r and r.get("task") and r["task"].get("id")
        ],
        trader_reqs=[
            TraderRequirement(
                trader=((r.get("trader") or {}).get("normalizedName")) or "",
                requirement_type=r.get("requirementType") or "level",
                value=r.get("value") if r.get("value") is not None else 1,
                compare=r.get("compareMethod") or ">=",
            )
            for r in (t.get("traderRequirements") or []) if r
        ],
        objectives=[map_objective(tid, o) for o in (t.get("objectives") or []) if o],
        reward_items=reward_items,
    )


def _prices(lst: list | None) -> list[Price]:
    out: list[Price] = []
    for p in lst or []:
        if not p or p.get("priceRUB") is None:
            continue
        v = p.get("vendor") or {}
        td = v.get("taskUnlock")
        out.append(Price(
            vendor=v.get("normalizedName") or "",
            price_rub=int(p["priceRUB"]),
            min_trader_level=v.get("minTraderLevel"),
            task_unlock_id=str(td["id"]) if td and td.get("id") else None,
        ))
    return out


def map_item(i: dict) -> Item:
    return Item(
        id=str(i["id"]),
        name=i.get("name") or "",
        short_name=i.get("shortName") or "",
        types=[str(t) for t in (i.get("types") or [])],
        base_price=int(i.get("basePrice") or 0),
        avg24h_price=i.get("avg24hPrice"),
        last_low_price=i.get("lastLowPrice"),
        min_level_for_flea=i.get("minLevelForFlea"),
        buy_for=_prices(i.get("buyFor")),
        sell_for=_prices(i.get("sellFor")),
        wiki_link=i.get("wikiLink") or "",
        updated=i.get("updated") or "",
    )


def map_map(m: dict) -> MapInfo:
    locks = []
    for lk in m.get("locks") or []:
        key = _ref((lk or {}).get("key"))
        if key:
            locks.append(Lock(key=key, lock_type=lk.get("lockType") or "door",
                              needs_power=bool(lk.get("needsPower"))))
    return MapInfo(
        id=str(m["id"]),
        name=m.get("name") or "",
        normalized_name=m.get("normalizedName") or "",
        name_id=m.get("nameId") or "",
        min_level=m.get("minPlayerLevel"),
        locks=locks,
        extracts=[e["name"] for e in (m.get("extracts") or []) if e and e.get("name")],
    )


# --------------------------------------------------------------------------- #
class TarkovDevClient:
    def __init__(self, game_mode: str = GAME_MODE, timeout: float = 60.0, endpoint: str = ENDPOINT,
                 retries: int = 3, backoff: float = 2.0,
                 transport: httpx.BaseTransport | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.game_mode = game_mode
        self.endpoint = endpoint
        self.retries = max(1, retries)
        self.backoff = backoff
        self._sleep = sleep
        self._http = httpx.Client(
            timeout=timeout, transport=transport,
            headers={"User-Agent": USER_AGENT, "Content-Type": "application/json",
                     "Accept": "application/json"},
        )

    def close(self) -> None:
        self._http.close()

    # ---- transport ----------------------------------------------------------
    def query(self, query: str) -> dict[str, Any]:
        """POST a GraphQL query; return ``data``. Raises ApiUnavailable."""
        last: str = ""
        for attempt in range(self.retries):
            if attempt:
                self._sleep(self.backoff * (2 ** (attempt - 1)))
            try:
                resp = self._http.post(self.endpoint, json={"query": query})
            except httpx.HTTPError as exc:
                last = f"network error: {exc!r}"
                continue
            if resp.status_code >= 500 or resp.status_code == 429:
                last = f"HTTP {resp.status_code}"
                continue
            try:
                body = resp.json()
            except ValueError:
                last = f"HTTP {resp.status_code}: non-JSON response"
                continue
            if not isinstance(body, dict):
                last = "unexpected response shape"
                continue
            data = body.get("data")
            if data:
                return data
            errors = body.get("errors")
            if errors:
                last = f"GraphQL errors: {str(errors)[:300]}"
                continue
            if resp.status_code >= 400:
                last = f"HTTP {resp.status_code}"
                continue
            last = "empty response"
        raise ApiUnavailable(f"tarkov.dev unavailable after {self.retries} attempts: {last}")

    def _fmt(self, template: str, **kw: Any) -> str:
        return template % {"mode": self.game_mode, "item": _ITEM, **kw}

    def _paged(self, template: str, field: str, page: int) -> list[dict]:
        out: list[dict] = []
        seen: set[str] = set()
        offset = 0
        while True:
            rows = self.query(self._fmt(template, limit=page, offset=offset)).get(field) or []
            new = 0
            for r in rows:
                if r and r.get("id") not in seen:
                    seen.add(r["id"])
                    out.append(r)
                    new += 1
            if len(rows) != page or new == 0:
                break
            offset += page
        return out

    # ---- public fetchers ----------------------------------------------------
    def fetch_tasks(self) -> list[Task]:
        return [map_task(t) for t in self._paged(TASKS_QUERY, "tasks", TASKS_PAGE)]

    def fetch_static_tasks(self) -> list[Task]:
        """Quest ids + names from tarkov.dev's static JSON mirror (json.tarkov.dev).

        Works when the GraphQL API is down. Only identity fields are filled (id, name, wiki link,
        level, Kappa/Lightkeeper): enough to give wiki quests their real game ids so progress read
        from the game logs matches. Raises ApiUnavailable on failure.
        """
        base = f"https://json.tarkov.dev/{self.game_mode}"
        try:
            r = self._http.get(f"{base}/tasks")
            r.raise_for_status()
            raw = (r.json().get("data") or {}).get("tasks") or {}
            r = self._http.get(f"{base}/tasks_en")
            r.raise_for_status()
            names = r.json().get("data") or {}
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            raise ApiUnavailable(f"static task list: {exc!r}") from exc
        out: list[Task] = []
        for t in (raw.values() if isinstance(raw, dict) else raw):
            if not isinstance(t, dict) or not t.get("id"):
                continue
            name = names.get(t.get("name") or "", t.get("name") or "")
            if not name or name == t.get("name") and name.endswith(" name"):
                continue
            out.append(Task(
                id=t["id"], name=name, normalized_name=t.get("normalizedName") or "",
                trader="", min_level=int(t.get("minPlayerLevel") or 1),
                experience=int(t.get("experience") or 0),
                kappa_required=bool(t.get("kappaRequired")),
                lightkeeper_required=bool(t.get("lightkeeperRequired")),
                wiki_link=t.get("wikiLink") or "",
            ))
        return out

    def fetch_items(self) -> list[Item]:
        return [map_item(i) for i in self._paged(ITEMS_QUERY, "items", ITEMS_PAGE)]

    def fetch_maps(self) -> list[MapInfo]:
        data = self.query(self._fmt(MAPS_QUERY))
        return [map_map(m) for m in (data.get("maps") or []) if m]

    def fetch_flea_min_level(self) -> int:
        try:
            data = self.query(self._fmt(FLEA_QUERY))
            return int(((data.get("fleaMarket") or {}).get("minPlayerLevel")) or DEFAULT_FLEA_MIN_LEVEL)
        except (ApiUnavailable, TypeError, ValueError):
            return DEFAULT_FLEA_MIN_LEVEL

    def fetch_traders(self) -> list[str]:
        data = self.query(self._fmt(TRADERS_QUERY))
        return [t["normalizedName"] for t in (data.get("traders") or []) if t and t.get("normalizedName")]

    def fetch_snapshot(self) -> Snapshot:
        return Snapshot(
            game_mode=self.game_mode,
            fetched=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            flea_min_level=self.fetch_flea_min_level(),
            tasks=self.fetch_tasks(),
            items=self.fetch_items(),
            maps=self.fetch_maps(),
            traders=self.fetch_traders(),
        )
