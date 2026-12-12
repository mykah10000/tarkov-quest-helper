"""Wiki guide content, item pictures and interactive-map data, cached on disk.

Contract between the media (data) worker and the UI worker. Everything here may hit
the network the first time and must be called OFF the GUI thread; results are cached
under ``cache_dir`` so later calls are instant and work offline.

Sources (escapefromtarkov.fandom.com, CC BY-NC-SA):
- Quest Guide section: api.php?action=parse&page=<Quest>&prop=sections (find "Guide"), then
  action=parse&page=<Quest>&section=<n>&prop=text -> HTML with text + screenshots.
- Item pictures: action=query&titles=A|B&prop=pageimages&piprop=thumbnail&pithumbsize=<px>.
- Maps: pages "Map:Customs", "Map:Woods", ... (content model interactivemap, JSON with
  mapImage, mapBounds [[0,0],[W,H]], origin "bottom-left", coordinateOrder "xy",
  categories [{id,name,icon}], markers [{categoryId, position:[x,y], popup:{title,description}}]).
  The map image URL comes from action=query&titles=File:<mapImage>&prop=imageinfo&iiprop=url|size.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CACHE = Path("data/cache")

# normalized map name -> wiki interactive map page
MAP_PAGES = {
    "customs": "Map:Customs", "factory": "Map:Factory", "ground-zero": "Map:Ground Zero",
    "icebreaker": "Map:Icebreaker", "interchange": "Map:Interchange", "lighthouse": "Map:Lighthouse",
    "reserve": "Map:Reserve", "shoreline": "Map:Shoreline", "streets-of-tarkov": "Map:Streets of Tarkov",
    "terminal": "Map:Terminal", "the-lab": "Map:The Lab", "the-labyrinth": "Map:The Labyrinth",
    "woods": "Map:Woods",
}


@dataclass
class GuideBlock:
    kind: str                 # "heading" | "text" | "bullet" | "image"
    text: str = ""            # plain text (heading/text/bullet) or alt text (image)
    image_url: str = ""       # full https URL of the image (kind == "image")
    caption: str = ""         # image caption, if any


@dataclass
class QuestGuide:
    task_id: str
    title: str                # wiki page title
    url: str                  # https://escapefromtarkov.fandom.com/wiki/<title>
    blocks: list[GuideBlock] = field(default_factory=list)
    fetched: str = ""         # ISO timestamp


@dataclass
class MapMarker:
    x: float                  # pixel x in the map IMAGE (origin top-left), already converted
    y: float                  # pixel y in the map IMAGE (origin top-left), already converted
    category: str             # category name, e.g. "PMC" (extract), "Locked", "Key Spawn", "Cache"
    group: str = ""           # "extract" | "spawn" | "locked" | "key" | "loot" | "other"
    title: str = ""
    description: str = ""


@dataclass
class MapData:
    map: str                  # normalized map name
    title: str                # wiki page title
    image_url: str
    width: int                # map image size in px
    height: int
    markers: list[MapMarker] = field(default_factory=list)


class MediaStore:
    """Disk-cached access to guides, images and maps. Thread-safe for concurrent reads."""

    def __init__(self, cache_dir: Path | str = DEFAULT_CACHE, client=None, offline: bool = False):
        raise NotImplementedError

    def guide(self, task_id: str, title: str, refresh: bool = False) -> QuestGuide | None:
        """Guide section of the quest page (cached JSON). None if the page/section doesn't exist."""
        raise NotImplementedError

    def image_path(self, url: str) -> Path | None:
        """Download (once) and return the local file for an image URL. None on failure/offline-miss."""
        raise NotImplementedError

    def item_images(self, names: list[str], size: int = 128) -> dict[str, Path]:
        """Wiki page name -> local thumbnail file for each item that has a picture (batched, cached)."""
        raise NotImplementedError

    def map_data(self, map_name: str, refresh: bool = False) -> MapData | None:
        """Interactive map for a normalized map name (cached JSON). None if unknown."""
        raise NotImplementedError

    def map_image_path(self, map_name: str) -> Path | None:
        raise NotImplementedError

    def prefetch(self, quests: list[tuple[str, str]], maps: list[str]) -> int:
        """Warm the cache for (task_id, title) quests and maps; returns items fetched. Throttled."""
        raise NotImplementedError
