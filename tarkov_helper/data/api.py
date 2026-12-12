"""tarkov.dev GraphQL client. Owner: data worker."""
from __future__ import annotations

from tarkov_helper.models import Item, MapInfo, Snapshot, Task

ENDPOINT = "https://api.tarkov.dev/graphql"


class ApiUnavailable(RuntimeError):
    """Raised when tarkov.dev is down / returns errors; callers fall back to cache."""


class TarkovDevClient:
    def __init__(self, game_mode: str = "regular", timeout: float = 60.0, endpoint: str = ENDPOINT):
        raise NotImplementedError

    def fetch_tasks(self) -> list[Task]: raise NotImplementedError
    def fetch_items(self) -> list[Item]: raise NotImplementedError
    def fetch_maps(self) -> list[MapInfo]: raise NotImplementedError
    def fetch_flea_min_level(self) -> int: raise NotImplementedError
    def fetch_snapshot(self) -> Snapshot: raise NotImplementedError
