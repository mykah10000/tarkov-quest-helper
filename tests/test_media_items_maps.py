"""Item pictures, maps and image caching (network-free)."""
from __future__ import annotations

import json
import threading
from pathlib import Path

import httpx

from tarkov_helper.data.media import (
    MediaStore, classify_marker, convert_map, normalize_map_name,
)

FIX = Path(__file__).parent / "fixtures" / "media"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32
CDN = "https://static.wikia.nocookie.net/g/images/"


def _store(tmp_path, handler, **kw):
    return MediaStore(tmp_path, client=httpx.Client(transport=httpx.MockTransport(handler)),
                      api_interval=0, image_interval=0, **kw)


# ---- images --------------------------------------------------------------- #
def test_image_download_cached(tmp_path):
    calls = []

    def handler(req):
        calls.append(str(req.url))
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
    s = _store(tmp_path, handler)
    url = CDN + "a.png/revision/latest?cb=1"
    p = s.image_path(url)
    assert p and p.suffix == ".png" and p.read_bytes() == PNG and p.parent.name == "images"
    assert s.image_path(url) == p and len(calls) == 1
    assert _store(tmp_path, handler, offline=True).image_path(url) == p     # offline hit
    assert not [f for f in p.parent.iterdir() if f.name.startswith(".tmp")]


def test_image_ext_from_url_and_failure(tmp_path):
    def handler(req):
        if "bad" in str(req.url):
            return httpx.Response(404)
        return httpx.Response(200, content=b"x", headers={"content-type": "application/octet-stream"})
    s = _store(tmp_path, handler)
    assert s.image_path(CDN + "pic.jpg/revision/latest?cb=1").suffix == ".jpg"
    assert s.image_path(CDN + "bad.png") is None


def test_concurrent_same_url_downloads_once(tmp_path):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
    s = _store(tmp_path, handler)
    out = []
    ts = [threading.Thread(target=lambda: out.append(s.image_path(CDN + "c.png"))) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(calls) == 1 and len({str(p) for p in out}) == 1 and out[0].read_bytes() == PNG


# ---- item images ---------------------------------------------------------- #
def test_item_images_batching_mapping_and_negative_cache(tmp_path):
    api_calls = []

    def handler(req):
        if req.url.host == "static.wikia.nocookie.net":
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        q = req.url.params
        api_calls.append(q["titles"])
        assert q["prop"] == "pageimages" and q["piprop"] == "thumbnail" and q["pithumbsize"] == "128"
        assert q["redirects"] == "1"
        assert len(q["titles"].split("|")) <= 50
        if "Item0" in q["titles"]:   # large batch
            return httpx.Response(200, json={"query": {"pages": {}}})
        return httpx.Response(200, json={"query": {
            "normalized": [{"from": "dorm room 220 key", "to": "Dorm room 220 key"}],
            "redirects": [{"from": "Salewa first aid kit", "to": "Salewa FAK"}],
            "pages": {
                "1": {"pageid": 1, "title": "MS2000 Marker", "thumbnail": {"source": CDN + "ms.png/revision/latest/scale-to-width-down/128?cb=1"}},
                "2": {"pageid": 2, "title": "Dorm room 220 key", "thumbnail": {"source": CDN + "dorm.png/revision/latest/scale-to-width-down/128?cb=1"}},
                "3": {"pageid": 3, "title": "Salewa FAK", "thumbnail": {"source": CDN + "fak.png/revision/latest/scale-to-width-down/128?cb=1"}},
                "-1": {"title": "Nothing here", "missing": ""},
                "4": {"pageid": 4, "title": "No Picture"},
            }}})
    s = _store(tmp_path, handler)
    names = ["MS2000 Marker", "dorm room 220 key", "Salewa first aid kit", "Nothing here", "No Picture"]
    got = s.item_images(names)
    assert set(got) == {"MS2000 Marker", "dorm room 220 key", "Salewa first aid kit"}
    assert all(p.read_bytes() == PNG for p in got.values())
    assert len(api_calls) == 1
    # negative cache: names without pictures aren't re-asked, nor are cached ones
    s2 = _store(tmp_path, handler)
    assert set(s2.item_images(names)) == set(got) and len(api_calls) == 1
    idx = json.loads((tmp_path / "items" / "index.json").read_text())
    assert idx["Nothing here"] is None and idx["MS2000 Marker"].startswith("https://")


def test_item_images_batches_of_50(tmp_path):
    api_calls = []

    def handler(req):
        api_calls.append(len(req.url.params["titles"].split("|")))
        return httpx.Response(200, json={"query": {"pages": {}}})
    s = _store(tmp_path, handler)
    assert s.item_images([f"Item{i}" for i in range(120)]) == {}
    assert api_calls == [50, 50, 20]


def test_item_images_error_not_negative_cached(tmp_path):
    state = {"fail": True}

    def handler(req):
        if state["fail"]:
            raise httpx.ConnectError("x")
        return httpx.Response(200, json={"query": {"pages": {"1": {"title": "A", "thumbnail": {"source": CDN + "a.png"}}}}}) \
            if req.url.host != "static.wikia.nocookie.net" else httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
    s = _store(tmp_path, handler)
    assert s.item_images(["A"]) == {}
    state["fail"] = False
    assert "A" in s.item_images(["A"])


# ---- maps ----------------------------------------------------------------- #
def test_classify_marker():
    assert classify_marker("PMC", "File:Interactive map extract icon.png") == "extract"
    assert classify_marker("Transit", "File:Interactive map pmc extract.png") == "extract"
    assert classify_marker("Scav", "File:Interactive map scav extract.png") == "extract"
    assert classify_marker("PMC", "File:Interactive map PMC Spawn icon.png") == "spawn"
    assert classify_marker("Scav", "File:Interactive map scav spawn.png") == "spawn"
    assert classify_marker("Sniper Scav", "File:Interactive map sniper scav icon.png") == "spawn"
    assert classify_marker("Boss", "File:x boss spawn.png") == "spawn"
    assert classify_marker("Cultists", "File:Interactive map cultist icon.png") == "spawn"
    assert classify_marker("Locked", "File:Interactive map locked door icon.png") == "locked"
    assert classify_marker("Key Spawn", "File:Interactive map key icon.png") == "key"
    assert classify_marker("Keycard Spawn", "File:Interactive map keycard icon.png") == "key"
    for n in ("Loose Loot", "Cache", "Weapon Box", "Safe", "Jacket", "Cash Register", "Computer", "Medbag"):
        assert classify_marker(n, "File:x.png") == "loot", n
    assert classify_marker("Lever", "File:Interactive map lever icon.png") == "other"
    assert classify_marker("Gun Emplacement", "File:Interactive map stationarygun icon.png") == "other"


def test_normalize_map_name():
    assert normalize_map_name("Streets of Tarkov") == "streets-of-tarkov"
    assert normalize_map_name("Map:Customs") == "customs"


def test_convert_map_origins():
    raw = {"mapBounds": [[0, 0], [100, 50]], "origin": "bottom-left", "coordinateOrder": "xy",
           "categories": [{"id": "1", "name": "PMC", "icon": "File:extract.png"}],
           "markers": [{"categoryId": "1", "position": [25, 10], "popup": {"title": "A", "description": "[[File:x.png|c]][[Y|z]]"}}]}
    m = convert_map("m", "Map:M", raw, "u", 1000, 500).markers[0]
    assert (m.x, m.y, m.group, m.title, m.description) == (250.0, 400.0, "extract", "A", "z")
    raw["origin"] = "top-left"
    assert convert_map("m", "t", raw, "u", 1000, 500).markers[0].y == 100.0
    raw["coordinateOrder"] = "yx"   # position is [y, x]
    m = convert_map("m", "t", raw, "u", 1000, 500).markers[0]
    assert (m.x, m.y) == (100.0, 250.0)


def _map_handler(calls):
    raw = (FIX / "map_customs.json").read_text(encoding="utf-8")

    def handler(req):
        if req.url.host == "static.wikia.nocookie.net":
            calls.append("img")
            return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})
        q = req.url.params
        calls.append(q["titles"])
        if q["prop"] == "revisions":
            assert q["titles"] == "Map:Customs" and q["rvslots"] == "main"
            return httpx.Response(200, json={"query": {"pages": {"1": {"revisions": [{"slots": {"main": {"*": raw}}}]}}}})
        assert q["titles"] == "File:Customs Interactive Map Base.png" and q["prop"] == "imageinfo"
        return httpx.Response(200, json={"query": {"pages": {"2": {"imageinfo": [
            {"url": CDN + "customs.png/revision/latest?cb=1", "width": 4097, "height": 2142}]}}}})
    return handler


def test_map_data_conversion_and_cache(tmp_path):
    calls = []
    s = _store(tmp_path, _map_handler(calls))
    md = s.map_data("customs")
    assert md and md.map == "customs" and md.title == "Map:Customs"
    assert (md.width, md.height) == (4097, 2142)
    groups = {m.group for m in md.markers}
    assert {"extract", "spawn", "locked", "key", "loot", "other"} <= groups
    ex = [m for m in md.markers if m.group == "extract"]
    assert {m.category for m in ex} == {"PMC", "Scav", "Transit"}
    assert all(0 <= m.x <= md.width and 0 <= m.y <= md.height for m in md.markers)
    # PMC spawn named "PMC" is a spawn, not an extract
    assert any(m.category == "PMC" and m.group == "spawn" for m in md.markers)
    # explicit conversion check: first PMC spawn raw position [2713, 586.5]
    sp = next(m for m in md.markers if m.title == "PMC Spawn")
    assert round(sp.x, 1) == round(2713 / 4097 * 4097, 1)
    assert round(sp.y, 1) == round((1 - 586.5 / 2142) * 2142, 1)
    n = len(calls)
    assert s.map_data("customs").markers[0] == md.markers[0] and len(calls) == n
    # image
    p = s.map_image_path("customs")
    assert p and p.read_bytes() == PNG
    assert s.map_image_path("customs") == p and calls.count("img") == 1
    assert s.map_data("nonexistent") is None
    assert MediaStore(tmp_path, offline=True).map_data("customs").width == 4097


def test_prefetch_counts_and_skips_cached(tmp_path):
    calls = []
    g_sections = json.loads((FIX / "delivery_sections.json").read_text())
    g_section = json.loads((FIX / "delivery_guide_section.json").read_text())
    mh = _map_handler(calls)

    def handler(req):
        if req.url.host == "static.wikia.nocookie.net":
            return mh(req)
        q = req.url.params
        if q.get("action") == "parse":
            return httpx.Response(200, json=g_sections if q.get("prop") == "sections" else g_section)
        return mh(req)
    s = _store(tmp_path, handler)
    n = s.prefetch([("t", "Delivery From the Past")], ["customs"])
    g = s.guide("t", "Delivery From the Past")
    n_imgs = len({b.image_url for b in g.blocks if b.kind == "image"})
    assert n == 1 + n_imgs + 1 + 1
    assert s.prefetch([("t", "Delivery From the Past")], ["customs"]) == 0
