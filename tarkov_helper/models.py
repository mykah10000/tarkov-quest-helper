"""Shared data model — the contract between data, planner, market, tracking and UI.

All classes are plain dataclasses that round-trip through JSON with
``to_dict()`` / ``from_dict()``. Field names follow tarkov.dev where possible,
in snake_case. Map ids are tarkov.dev ``normalizedName`` values
(customs, woods, factory, shoreline, interchange, reserve, lighthouse,
streets-of-tarkov, ground-zero, the-lab, the-labyrinth, terminal).
"""
from __future__ import annotations

import dataclasses
import json
import types
import typing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

GAME_MODE = "regular"  # tarkov.dev gameMode for PvP

# Objective.type values (tarkov.dev TaskObjective.type)
MAP_BOUND_TYPES = {
    "shoot", "mark", "visit", "extract", "plantItem", "plantQuestItem",
    "findQuestItem", "useItem",
}
ANYWHERE_TYPES = {
    "giveItem", "findItem", "giveQuestItem", "buildWeapon", "skill",
    "traderLevel", "traderStanding", "taskStatus", "experience",
    "playerLevel", "sellItem",
}

# EFT log "Location:" ids -> map normalized names
LOG_LOCATION_TO_MAP = {
    "bigmap": "customs",
    "woods": "woods",
    "factory4_day": "factory",
    "factory4_night": "factory",
    "shoreline": "shoreline",
    "interchange": "interchange",
    "rezervbase": "reserve",
    "lighthouse": "lighthouse",
    "tarkovstreets": "streets-of-tarkov",
    "sandbox": "ground-zero",
    "sandbox_high": "ground-zero",
    "laboratory": "the-lab",
    "labyrinth": "the-labyrinth",
}


# --------------------------------------------------------------------------- #
# Generic (de)serialization
# --------------------------------------------------------------------------- #
class _Serializable:
    def to_dict(self) -> dict[str, Any]:
        return _encode(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]):
        return _decode(cls, data)


def _encode(value: Any) -> Any:
    if dataclasses.is_dataclass(value):
        return {f.name: _encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (set, frozenset)):
        return sorted(_encode(v) for v in value)
    if isinstance(value, (list, tuple)):
        return [_encode(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _encode(v) for k, v in value.items()}
    return value


def _decode(tp: Any, data: Any) -> Any:
    if data is None:
        return None
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin in (typing.Union, types.UnionType):
        non_none = [a for a in args if a is not type(None)]
        return _decode(non_none[0], data) if non_none else data
    if origin is list:
        return [_decode(args[0], v) for v in data] if args else list(data)
    if origin is set:
        return {_decode(args[0], v) for v in data} if args else set(data)
    if origin is dict:
        return {k: _decode(args[1], v) for k, v in data.items()} if args else dict(data)
    if isinstance(tp, type) and dataclasses.is_dataclass(tp):
        hints = typing.get_type_hints(tp)
        kwargs = {}
        for f in dataclasses.fields(tp):
            if f.name in data:
                kwargs[f.name] = _decode(hints[f.name], data[f.name])
        return tp(**kwargs)
    return data


# --------------------------------------------------------------------------- #
# Static game data
# --------------------------------------------------------------------------- #
@dataclass
class ItemRef(_Serializable):
    id: str
    name: str
    short_name: str = ""


@dataclass
class Objective(_Serializable):
    id: str
    task_id: str
    type: str                      # see MAP_BOUND_TYPES / ANYWHERE_TYPES
    description: str
    maps: list[str] = field(default_factory=list)  # empty = any map
    optional: bool = False
    count: int = 1
    found_in_raid: bool = False
    items: list[ItemRef] = field(default_factory=list)        # any of these satisfies it
    required_keys: list[list[ItemRef]] = field(default_factory=list)  # each inner list = alternatives
    zones: list[str] = field(default_factory=list)
    target: str = ""               # shoot: "Scavs", "PMC", "Any", boss name...
    using_weapon: list[str] = field(default_factory=list)     # names of allowed weapons
    wearing: list[list[str]] = field(default_factory=list)    # each inner list = one required gear set
    not_wearing: list[str] = field(default_factory=list)      # gear names / categories that must NOT be worn
    weapon_mods: list[str] = field(default_factory=list)      # required mods, e.g. "suppressor", "scope"
    distance: int | None = None                               # shoot: min distance in metres
    marker_item: ItemRef | None = None   # mark objectives (MS2000 marker etc.)
    quest_item: ItemRef | None = None    # findQuestItem / giveQuestItem / plantQuestItem

    @property
    def is_map_bound(self) -> bool:
        return self.type in MAP_BOUND_TYPES or (self.type not in ANYWHERE_TYPES and bool(self.maps))


@dataclass
class TaskRequirement(_Serializable):
    task_id: str
    statuses: list[str] = field(default_factory=lambda: ["complete"])  # complete|active|failed


@dataclass
class TraderRequirement(_Serializable):
    trader: str                    # trader normalized name, e.g. "prapor"
    requirement_type: str = "level"  # level|reputation|spent
    value: float = 1
    compare: str = ">="


@dataclass
class Task(_Serializable):
    id: str
    name: str
    normalized_name: str
    trader: str                    # trader normalized name
    map: str | None = None         # task-level map (None = multiple/any)
    min_level: int = 1
    experience: int = 0
    kappa_required: bool = False
    lightkeeper_required: bool = False
    wiki_link: str = ""
    prereqs: list[TaskRequirement] = field(default_factory=list)
    trader_reqs: list[TraderRequirement] = field(default_factory=list)
    objectives: list[Objective] = field(default_factory=list)
    reward_items: list[ItemRef] = field(default_factory=list)


@dataclass
class Price(_Serializable):
    vendor: str                    # "flea-market" or trader normalized name
    price_rub: int
    min_trader_level: int | None = None   # trader offers only
    task_unlock_id: str | None = None     # trader offer locked behind a quest


@dataclass
class Item(_Serializable):
    id: str
    name: str
    short_name: str = ""
    types: list[str] = field(default_factory=list)   # e.g. ["keys"], ["barter"]
    base_price: int = 0
    avg24h_price: int | None = None
    last_low_price: int | None = None
    min_level_for_flea: int | None = None
    buy_for: list[Price] = field(default_factory=list)
    sell_for: list[Price] = field(default_factory=list)
    wiki_link: str = ""
    updated: str = ""             # ISO timestamp of the price snapshot

    def ref(self) -> ItemRef:
        return ItemRef(self.id, self.name, self.short_name)


@dataclass
class Lock(_Serializable):
    key: ItemRef
    lock_type: str = "door"
    needs_power: bool = False


@dataclass
class MapInfo(_Serializable):
    id: str
    name: str
    normalized_name: str
    name_id: str = ""              # game location id, e.g. "bigmap"
    min_level: int | None = None
    locks: list[Lock] = field(default_factory=list)
    extracts: list[str] = field(default_factory=list)


@dataclass
class WikiInfo(_Serializable):
    task_id: str
    title: str
    guide: str = ""                # plain-text ==Guide== section
    objectives_text: str = ""
    url: str = ""
    fetched: str = ""


@dataclass
class Snapshot(_Serializable):
    """Everything static the app needs; data/sync.py produces it, fixtures use it."""
    game_mode: str = GAME_MODE
    fetched: str = ""
    flea_min_level: int = 15
    tasks: list[Task] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    maps: list[MapInfo] = field(default_factory=list)
    traders: list[str] = field(default_factory=list)

    def task_by_id(self) -> dict[str, Task]:
        return {t.id: t for t in self.tasks}

    def item_by_id(self) -> dict[str, Item]:
        return {i.id: i for i in self.items}

    def map_by_name(self) -> dict[str, MapInfo]:
        return {m.normalized_name: m for m in self.maps}


def load_snapshot(path: str | Path) -> Snapshot:
    return Snapshot.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


def save_snapshot(snapshot: Snapshot, path: str | Path) -> None:
    Path(path).write_text(json.dumps(snapshot.to_dict(), indent=1), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Player state
# --------------------------------------------------------------------------- #
@dataclass
class Profile(_Serializable):
    level: int = 1
    roubles: int = 0
    dollars: int = 0
    euros: int = 0
    trader_levels: dict[str, int] = field(default_factory=dict)  # trader -> LL (default 1)
    owned_keys: set[str] = field(default_factory=set)            # item ids
    flea_min_level: int = 15
    locked_traders: set[str] = field(default_factory=set)        # traders the Traders screen showed locked

    def trader_level(self, trader: str) -> int:
        return self.trader_levels.get(trader, 1)

    @property
    def flea_unlocked(self) -> bool:
        return self.level >= self.flea_min_level


@dataclass
class Progress(_Serializable):
    completed: set[str] = field(default_factory=set)   # task ids
    failed: set[str] = field(default_factory=set)
    started: set[str] = field(default_factory=set)
    objective_counts: dict[str, int] = field(default_factory=dict)  # objective id -> current count
    objectives_done: set[str] = field(default_factory=set)
    item_have: dict[str, int] = field(default_factory=dict)          # item id -> count you hold for quests

    def task_status(self, task_id: str) -> str:
        if task_id in self.completed:
            return "complete"
        if task_id in self.failed:
            return "failed"
        if task_id in self.started:
            return "active"
        return "none"


# --------------------------------------------------------------------------- #
# Planner / market outputs
# --------------------------------------------------------------------------- #
@dataclass
class BringItem(_Serializable):
    item: ItemRef
    count: int = 1
    reason: str = ""               # "key", "marker", "plant", "hand-in", "gear"
    task_ids: list[str] = field(default_factory=list)
    owned: bool = False


@dataclass
class RaidStep(_Serializable):
    kind: str                      # objective|extract|turnin|note|collect
    text: str
    task_id: str | None = None
    objective_id: str | None = None
    task_name: str = ""            # shown as [Task name]
    zone: str = ""
    done: bool = False
    tip: str = ""                  # short wiki guide hint


@dataclass
class RaidPlan(_Serializable):
    index: int                     # 1-based raid number in the route
    map: str                       # normalized map name
    map_name: str
    score: float = 0.0
    task_ids: list[str] = field(default_factory=list)
    bring: list[BringItem] = field(default_factory=list)
    steps: list[RaidStep] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)   # NOTE/WARNING lines


@dataclass
class FirLine(_Serializable):
    item: ItemRef
    need: int
    have: int = 0
    found_in_raid: bool = True
    task_ids: list[str] = field(default_factory=list)
    task_names: list[str] = field(default_factory=list)
    status: str = "available"      # available|locked|done
    first_raid: int | None = None  # earliest raid index on the route needing it

    @property
    def missing(self) -> int:
        return max(0, self.need - self.have)


@dataclass
class ShoppingLine(_Serializable):
    item: ItemRef
    count: int
    bucket: str                    # buy_now|buy_later|find_in_raid|dont_sell
    unit_price: int | None = None
    total: int | None = None
    source: str = ""               # vendor of best price
    flea_price: int | None = None
    trader_price: int | None = None
    trader: str = ""
    uses: int = 1                  # how many quests/raids use it
    first_raid: int | None = None
    reason: str = ""
    task_ids: list[str] = field(default_factory=list)


@dataclass
class LogEvent(_Serializable):
    kind: str          # quest_started|quest_failed|quest_completed|map_loaded|session_mode|flea_sold|raid_over
    timestamp: str
    data: dict[str, Any] = field(default_factory=dict)
    # data keys: quest_completed/... -> {"task_id"}; map_loaded -> {"location", "map"};
    # session_mode -> {"mode"}; flea_sold -> {"item_id", "count", "roubles"}
