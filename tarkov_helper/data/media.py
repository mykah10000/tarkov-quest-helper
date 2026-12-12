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

import hashlib
import json
import logging
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

log = logging.getLogger(__name__)

API = "https://escapefromtarkov.fandom.com/api.php"
WIKI_PAGE_URL = "https://escapefromtarkov.fandom.com/wiki/"
USER_AGENT = "tarkov-quest-helper/0.1 (personal companion app)"
API_INTERVAL = 1.0      # seconds between wiki API calls
IMAGE_INTERVAL = 0.2    # seconds between CDN downloads while prefetching (~5/s)
GUIDE_IMAGE_WIDTH = 800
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


# --------------------------------------------------------------------------- #
# Guide HTML parsing
# --------------------------------------------------------------------------- #
_VOID = {"br", "img", "hr", "meta", "link", "input", "wbr", "source", "col"}
_SKIP_TAGS = {"script", "style", "table", "sup", "noscript", "svg"}
_SKIP_CLASSES = {
    "mw-editsection", "reference", "references", "navbox", "infobox", "portable-infobox",
    "toc", "mw-references", "noprint", "hatnote", "mbox", "message-box", "banner",
}
_SCALE_RE = re.compile(r"/revision/latest(?:/scale-to-width-down/\d+)?(?=\?|$)")
_WS = re.compile(r"\s+")


def _scale_url(url: str, width: int = GUIDE_IMAGE_WIDTH) -> str:
    """Request a readable width from the Fandom image CDN."""
    return _SCALE_RE.sub(f"/revision/latest/scale-to-width-down/{width}", url, count=1)


def _clean(text: str) -> str:
    return _WS.sub(" ", text.replace("\xa0", " ")).strip()


class _GuideParser(HTMLParser):
    def __init__(self, width: int = GUIDE_IMAGE_WIDTH):
        super().__init__(convert_charrefs=True)
        self.width = width
        self.blocks: list[GuideBlock] = []
        self._stack: list[tuple[str, bool]] = []   # (tag, is_skip)
        self._skip = 0
        self._kind = ""            # kind of the open text buffer
        self._buf: list[str] = []
        self._caption_tag = ""     # tag name of the open caption element
        self._caption_depth = 0
        self._caption_buf: list[str] = []
        self._caption_for: GuideBlock | None = None
        self._last_image: GuideBlock | None = None

    # -- helpers
    def _flush(self) -> None:
        text = _clean("".join(self._buf))
        self._buf = []
        kind, self._kind = self._kind, ""
        if not text:
            return
        if kind == "heading":
            if text.lower() == "guide":
                return
            self.blocks.append(GuideBlock("heading", text))
        elif kind == "bullet":
            self.blocks.append(GuideBlock("bullet", text))
        else:
            self.blocks.append(GuideBlock("text", text))

    def _begin(self, kind: str) -> None:
        self._flush()
        self._kind = kind

    @staticmethod
    def _classes(attrs: dict) -> str:
        return (attrs.get("class") or "").lower()

    # -- parser callbacks
    def handle_starttag(self, tag, attrs_list):
        attrs = {k: (v or "") for k, v in attrs_list}
        cls = self._classes(attrs)
        if tag == "img":
            self._image(attrs)
            return
        if tag == "br":
            if not self._skip:
                self._buf.append(" ")
            return
        if tag in _VOID:
            return
        skip = tag in _SKIP_TAGS or bool(_SKIP_CLASSES.intersection(cls.split()))
        self._stack.append((tag, skip))
        if skip:
            self._skip += 1
        if self._skip:
            return
        if tag in ("h2", "h3", "h4"):
            self._begin("heading")
        elif tag == "p":
            self._begin("text")
        elif tag == "li":
            if "gallerybox" in cls:
                self._flush()
            else:
                self._begin("bullet")
        elif tag == "figcaption" or "gallerytext" in cls or "thumbcaption" in cls:
            self._flush()
            self._caption_tag, self._caption_depth = tag, 1
            self._caption_buf = []
            self._caption_for = self._last_image
        elif self._caption_tag and tag == self._caption_tag:
            self._caption_depth += 1
        elif tag in ("ul", "ol", "div", "figure"):
            self._flush()

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        # pop to the matching open tag (tolerant of the wiki's sloppy nesting)
        idx = next((i for i in range(len(self._stack) - 1, -1, -1) if self._stack[i][0] == tag), None)
        if idx is None:
            return
        popped = self._stack[idx:]
        del self._stack[idx:]
        was_skipping = self._skip > 0
        for _, sk in popped:
            if sk:
                self._skip -= 1
        if was_skipping and self._skip:
            return
        if self._caption_tag and tag == self._caption_tag:
            self._caption_depth -= 1
            if self._caption_depth <= 0:
                cap = _clean("".join(self._caption_buf))
                if self._caption_for is not None and cap:
                    self._caption_for.caption = cap
                self._caption_tag, self._caption_buf, self._caption_for = "", [], None
            return
        if tag in ("h2", "h3", "h4", "p", "li", "ul", "ol", "div"):
            self._flush()

    def handle_data(self, data):
        if self._skip:
            return
        if self._caption_tag:
            self._caption_buf.append(data)
        else:
            self._buf.append(data)

    def _image(self, attrs: dict) -> None:
        if self._skip:
            return
        url = attrs.get("data-src") or ""
        if not url:
            src = attrs.get("src") or ""
            url = "" if src.startswith("data:") else src
        if not url or url.startswith("data:"):
            return
        if url.startswith("//"):
            url = "https:" + url
        if not url.startswith("http"):
            return
        w = attrs.get("width", "")
        if w.isdigit() and int(w) < 40:
            return
        self._flush()
        blk = GuideBlock("image", _clean(attrs.get("alt", "")), _scale_url(url, self.width))
        self.blocks.append(blk)
        self._last_image = blk
        # a figure/gallery caption that follows belongs to this image
        if self._caption_tag:
            self._caption_for = blk

    def close(self):
        super().close()
        self._flush()


def parse_guide_html(html_text: str, width: int = GUIDE_IMAGE_WIDTH) -> list[GuideBlock]:
    """Turn a Fandom ``action=parse`` section HTML into ordered GuideBlocks."""
    p = _GuideParser(width)
    p.feed(html_text)
    p.close()
    return p.blocks


# --------------------------------------------------------------------------- #
# Map helpers
# --------------------------------------------------------------------------- #
_LOOT_WORDS = (
    "loot", "box", "crate", "cache", "register", "computer", "body", "drawer", "jacket", "med",
    "safe", "bag", "suitcase", "toolbox", "case", "stash", "pc", "shelf", "bin", "cabinet", "backpack",
)
_SPAWN_NAMES = {"sniper scav", "boss", "cultists", "cultist", "rogues", "raiders", "pmc spawn", "scav spawn"}


def classify_marker(name: str, icon: str) -> str:
    """Marker group from a category's name + icon file name."""
    n, i = name.lower().strip(), icon.lower()
    if "extract" in i or "extract" in n:
        return "extract"
    if "spawn" in i or n in _SPAWN_NAMES:
        return "spawn"
    if "locked" in n or "locked" in i:
        return "locked"
    if "key" in n or "key" in i:
        return "key"
    if n in ("lever", "gun emplacement") or "lever" in i or "stationarygun" in i:
        return "other"
    if any(w in n for w in _LOOT_WORDS):
        return "loot"
    return "other"


_WIKI_FILE = re.compile(r"\[\[(?:File|Image):[^\]]*\]\]", re.I)
_WIKI_LINK = re.compile(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]")
_TAGS = re.compile(r"<[^>]+>")


def _plain(s: str) -> str:
    s = _WIKI_FILE.sub("", s or "")
    s = _WIKI_LINK.sub(lambda m: (m.group(2) or m.group(1) or ""), s)
    return _clean(_TAGS.sub(" ", s).replace("'''", "").replace("''", ""))


def normalize_map_name(name: str) -> str:
    n = _WS.sub("-", name.strip().lower().replace("_", " "))
    if n.startswith("map:"):
        n = n[4:]
    return n


def convert_map(map_name: str, title: str, raw: dict, image_url: str, width: int, height: int) -> MapData:
    """Interactive-map JSON -> MapData with markers converted to image pixels (origin top-left)."""
    (x0, y0), (x1, y1) = raw.get("mapBounds") or [[0, 0], [width, height]]
    bw, bh = (x1 - x0) or 1, (y1 - y0) or 1
    origin = (raw.get("origin") or "bottom-left").lower()
    swap = (raw.get("coordinateOrder") or "xy").lower() == "yx"
    cats = {str(c.get("id")): c for c in raw.get("categories") or []}
    out: list[MapMarker] = []
    for m in raw.get("markers") or []:
        pos = m.get("position") or []
        if len(pos) < 2:
            continue
        a, b = float(pos[0]), float(pos[1])
        x, y = (b, a) if swap else (a, b)
        px = (x - x0) / bw * width
        fy = (y - y0) / bh
        py = (fy if origin.startswith("top") else 1 - fy) * height
        cat = cats.get(str(m.get("categoryId")), {})
        cname = cat.get("name", "")
        popup = m.get("popup") or {}
        out.append(MapMarker(
            x=round(px, 1), y=round(py, 1), category=cname,
            group=classify_marker(cname, cat.get("icon", "")) if cat else "other",
            title=_plain(popup.get("title", "")) or cname,
            description=_plain(popup.get("description", "")),
        ))
    return MapData(map_name, title, image_url, width, height, out)


# --------------------------------------------------------------------------- #
# MediaStore
# --------------------------------------------------------------------------- #
_CT_EXT = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/webp": ".webp",
    "image/gif": ".gif", "image/svg+xml": ".svg",
}
_MISSING = "__missing__"


def _sha1(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MediaStore:
    """Disk-cached access to guides, images and maps. Thread-safe for concurrent reads."""

    def __init__(self, cache_dir: Path | str = DEFAULT_CACHE, client=None, offline: bool = False,
                 api_interval: float = API_INTERVAL, image_interval: float = IMAGE_INTERVAL):
        self.cache_dir = Path(cache_dir)
        self.offline = offline
        self._client = client
        self._own_client = False
        self.api_interval = api_interval
        self.image_interval = image_interval
        self._tlock = threading.Lock()
        self._last = {"api": 0.0, "img": 0.0}
        self._locks_guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._index_lock = threading.Lock()
        self._index: dict[str, str | None] | None = None

    # -- infrastructure ---------------------------------------------------- #
    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def _http(self):
        with self._locks_guard:
            if self._client is None:
                self._client = httpx.Client(timeout=30.0, headers={"User-Agent": USER_AGENT},
                                            follow_redirects=True)
                self._own_client = True
            return self._client

    def close(self) -> None:
        with self._locks_guard:
            if self._own_client and self._client is not None:
                self._client.close()
            self._client, self._own_client = None, False

    def _throttle(self, kind: str, interval: float) -> None:
        if interval <= 0:
            return
        with self._tlock:
            wait = self._last[kind] + interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[kind] = time.monotonic()

    def _api(self, params: dict) -> dict | None:
        """One wiki API call (throttled). None when offline or on any error."""
        if self.offline:
            return None
        self._throttle("api", self.api_interval)
        try:
            resp = self._http().get(API, params={**params, "format": "json"},
                                    headers={"User-Agent": USER_AGENT})
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else None
        except (httpx.HTTPError, ValueError, OSError) as e:
            log.warning("wiki api call failed (%s): %s", params.get("action"), e)
            return None

    @staticmethod
    def _write_atomic(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f".tmp-{uuid.uuid4().hex}-{path.name}"
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def _write_json(self, path: Path, obj) -> None:
        self._write_atomic(path, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    @staticmethod
    def _read_json(path: Path):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    # -- images ------------------------------------------------------------ #
    def _cached_image(self, url: str) -> Path | None:
        d = self.cache_dir / "images"
        if not d.is_dir():
            return None
        for p in d.glob(_sha1(url) + ".*"):
            return p
        return None

    def _download(self, url: str, throttle: bool = False) -> tuple[Path | None, bool]:
        """(path, fetched_from_network)."""
        with self._lock_for("img:" + url):
            hit = self._cached_image(url)
            if hit is not None:
                return hit, False
            if self.offline:
                return None, False
            if throttle:
                self._throttle("img", self.image_interval)
            try:
                resp = self._http().get(url, headers={"User-Agent": USER_AGENT}, follow_redirects=True)
                resp.raise_for_status()
                body = resp.content
            except (httpx.HTTPError, OSError) as e:
                log.warning("image download failed %s: %s", url, e)
                return None, False
            if not body:
                return None, False
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            ext = _CT_EXT.get(ctype)
            if ext is None:
                m = re.search(r"\.(png|jpe?g|gif|webp|svg)(?:$|[/?])", urlparse(url).path + "?", re.I)
                ext = "." + m.group(1).lower().replace("jpeg", "jpg") if m else ".img"
            path = self.cache_dir / "images" / (_sha1(url) + ext)
            try:
                self._write_atomic(path, body)
            except OSError as e:
                log.warning("cannot write image cache %s: %s", path, e)
                return None, False
            return path, True

    def image_path(self, url: str) -> Path | None:
        """Download (once) and return the local file for an image URL. None on failure/offline-miss."""
        if not url:
            return None
        hit = self._cached_image(url)
        if hit is not None:
            return hit
        return self._download(url)[0]

    # -- guides ------------------------------------------------------------ #
    def _guide_file(self, title: str) -> Path:
        return self.cache_dir / "guides" / (_sha1(title) + ".json")

    def _load_guide(self, task_id: str, title: str) -> tuple[bool, QuestGuide | None]:
        """(cached?, guide). A cached negative gives (True, None)."""
        data = self._read_json(self._guide_file(title))
        if not isinstance(data, dict):
            return False, None
        if data.get(_MISSING):
            return True, None
        try:
            blocks = [GuideBlock(**b) for b in data.get("blocks", [])]
            return True, QuestGuide(task_id, data.get("title", title), data.get("url", ""),
                                    blocks, data.get("fetched", ""))
        except TypeError:
            return False, None

    def guide(self, task_id: str, title: str, refresh: bool = False) -> QuestGuide | None:
        """Guide section of the quest page (cached JSON). None if the page/section doesn't exist."""
        try:
            return self._guide(task_id, title, refresh)
        except Exception as e:  # never raise to the caller
            log.warning("guide(%s) failed: %s", title, e)
            return None

    def _guide(self, task_id: str, title: str, refresh: bool) -> QuestGuide | None:
        if not refresh:
            cached, g = self._load_guide(task_id, title)
            if cached:
                return g
        if self.offline:
            return None
        base = {"action": "parse", "page": title, "redirects": 1}
        secs = self._api({**base, "prop": "sections"})
        if secs is None:
            return None
        if "error" in secs or "parse" not in secs:
            self._write_json(self._guide_file(title), {_MISSING: True, "fetched": _now()})
            return None
        parse = secs["parse"]
        idx = next((s.get("index") for s in parse.get("sections", [])
                    if _clean(re.sub(r"<[^>]+>", "", str(s.get("line", "")))).lower() == "guide"), None)
        resolved = parse.get("title") or title
        if not idx:
            self._write_json(self._guide_file(title), {_MISSING: True, "fetched": _now()})
            return None
        sec = self._api({**base, "section": idx, "prop": "text", "disablelimitreport": 1})
        if sec is None:
            return None
        text = ((sec.get("parse") or {}).get("text") or {}).get("*")
        if not text:
            return None
        guide = QuestGuide(task_id, resolved, WIKI_PAGE_URL + quote(resolved.replace(" ", "_"), safe="_()',:"),
                           parse_guide_html(text), _now())
        self._write_json(self._guide_file(title), {
            "title": guide.title, "url": guide.url, "fetched": guide.fetched,
            "blocks": [asdict(b) for b in guide.blocks],
        })
        return guide

    # -- item pictures ----------------------------------------------------- #
    def _index_path(self) -> Path:
        return self.cache_dir / "items" / "index.json"

    def _load_index(self) -> dict:
        if self._index is None:
            data = self._read_json(self._index_path())
            self._index = data if isinstance(data, dict) else {}
        return self._index

    def item_images(self, names: list[str], size: int = 128) -> dict[str, Path]:
        """Wiki page name -> local thumbnail file for each item that has a picture (batched, cached)."""
        try:
            return self._item_images(names, size)
        except Exception as e:
            log.warning("item_images failed: %s", e)
            return {}

    def _item_images(self, names: list[str], size: int) -> dict[str, Path]:
        key = (lambda n: n) if size == 128 else (lambda n: f"{n}@{size}")
        wanted = list(dict.fromkeys(n for n in names if n and n.strip()))
        with self._index_lock:
            index = self._load_index()
            todo = [n for n in wanted if key(n) not in index]
        if todo and not self.offline:
            for i in range(0, len(todo), 50):
                batch = todo[i:i + 50]
                data = self._api({"action": "query", "titles": "|".join(batch), "prop": "pageimages",
                                  "piprop": "thumbnail", "pithumbsize": size, "redirects": 1})
                if not data or "query" not in data:
                    continue            # network error: no negative caching
                q = data["query"]
                norm = {d["from"]: d["to"] for d in q.get("normalized", [])}
                redir = {d["from"]: d["to"] for d in q.get("redirects", [])}
                by_title = {p.get("title"): p for p in (q.get("pages") or {}).values()}
                with self._index_lock:
                    for n in batch:
                        t = norm.get(n, n)
                        t = redir.get(t, t)
                        t = norm.get(t, t) if t not in by_title else t
                        page = by_title.get(t) or by_title.get(n)
                        thumb = ((page or {}).get("thumbnail") or {}).get("source")
                        self._index[key(n)] = thumb or None
                    self._write_json(self._index_path(), self._index)
        out: dict[str, Path] = {}
        with self._index_lock:
            urls = {n: self._load_index().get(key(n)) for n in wanted}
        for n, url in urls.items():
            if url:
                p = self.image_path(url)
                if p is not None:
                    out[n] = p
        return out

    # -- maps -------------------------------------------------------------- #
    def _map_file(self, name: str) -> Path:
        return self.cache_dir / "maps" / f"{name}.json"

    def _load_map(self, name: str) -> MapData | None:
        data = self._read_json(self._map_file(name))
        if not isinstance(data, dict):
            return None
        try:
            markers = [MapMarker(**m) for m in data.pop("markers", [])]
            return MapData(markers=markers, **data)
        except TypeError:
            return None

    def map_data(self, map_name: str, refresh: bool = False) -> MapData | None:
        """Interactive map for a normalized map name (cached JSON). None if unknown."""
        try:
            return self._map_data(map_name, refresh)
        except Exception as e:
            log.warning("map_data(%s) failed: %s", map_name, e)
            return None

    def _map_data(self, map_name: str, refresh: bool) -> MapData | None:
        name = normalize_map_name(map_name)
        title = MAP_PAGES.get(name)
        if title is None:
            return None
        if not refresh:
            m = self._load_map(name)
            if m is not None:
                return m
        if self.offline:
            return None
        data = self._api({"action": "query", "prop": "revisions", "rvprop": "content",
                          "rvslots": "main", "titles": title})
        if not data:
            return None
        pages = (data.get("query") or {}).get("pages") or {}
        page = next(iter(pages.values()), {})
        try:
            raw = json.loads(page["revisions"][0]["slots"]["main"]["*"])
        except (KeyError, IndexError, ValueError, TypeError):
            log.warning("no interactive-map JSON on %s", title)
            return None
        image = raw.get("mapImage") or ""
        info = self._api({"action": "query", "titles": "File:" + image,
                          "prop": "imageinfo", "iiprop": "url|size"})
        ipages = ((info or {}).get("query") or {}).get("pages") or {}
        ii = next(iter(ipages.values()), {}).get("imageinfo") or []
        if not ii:
            log.warning("no imageinfo for %s", image)
            return None
        md = convert_map(name, title, raw, ii[0]["url"], int(ii[0]["width"]), int(ii[0]["height"]))
        self._write_json(self._map_file(name), {
            "map": md.map, "title": md.title, "image_url": md.image_url,
            "width": md.width, "height": md.height, "markers": [asdict(m) for m in md.markers],
        })
        return md

    def map_image_path(self, map_name: str) -> Path | None:
        md = self.map_data(map_name)
        return self.image_path(md.image_url) if md else None

    # -- prefetch ---------------------------------------------------------- #
    def prefetch(self, quests: list[tuple[str, str]], maps: list[str]) -> int:
        """Warm the cache for (task_id, title) quests and maps; returns items fetched. Throttled."""
        n = 0
        for task_id, title in quests:
            try:
                cached, g = self._load_guide(task_id, title)
                if not cached:
                    g = self.guide(task_id, title)
                    if self._load_guide(task_id, title)[0]:
                        n += 1
                for b in (g.blocks if g else []):
                    if b.kind == "image" and b.image_url:
                        n += self._download(b.image_url, throttle=True)[1]
            except Exception as e:
                log.warning("prefetch quest %s failed: %s", title, e)
        for m in maps:
            try:
                name = normalize_map_name(m)
                had = self._load_map(name) is not None
                md = self.map_data(name)
                if md is None:
                    continue
                n += 0 if had else 1
                n += self._download(md.image_url, throttle=True)[1]
            except Exception as e:
                log.warning("prefetch map %s failed: %s", m, e)
        return n
