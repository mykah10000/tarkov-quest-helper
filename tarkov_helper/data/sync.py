"""Refresh logic: tasks/maps daily, prices every N minutes, wiki lazily. Owner: data worker."""
from __future__ import annotations

from dataclasses import dataclass, field

from tarkov_helper.data.db import Database


@dataclass
class SyncResult:
    ok: bool
    used_cache: bool = False
    tasks: int = 0
    items: int = 0
    maps: int = 0
    wiki: int = 0
    messages: list[str] = field(default_factory=list)


def sync(db: Database, force: bool = False, prices_only: bool = False, with_wiki: bool = False) -> SyncResult:
    raise NotImplementedError
