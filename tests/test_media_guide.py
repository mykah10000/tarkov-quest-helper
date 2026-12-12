"""Guide parsing + section discovery (network-free)."""
from __future__ import annotations

import json
from pathlib import Path

import httpx

from tarkov_helper.data.media import MediaStore, parse_guide_html

FIX = Path(__file__).parent / "fixtures" / "media"


def _load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_parse_real_guide_fixture():
    html = _load("delivery_guide_section.json")["parse"]["text"]["*"]
    blocks = parse_guide_html(html)
    imgs = [b for b in blocks if b.kind == "image"]
    assert len(imgs) == 7
    assert all(b.image_url.startswith("https://static.wikia.nocookie.net/") for b in imgs)
    assert all("data:" not in b.image_url for b in imgs)
    assert all("/scale-to-width-down/800" in b.image_url for b in imgs)
    assert any("Delivery_from_the_past_Customs.png" in b.image_url for b in imgs)
    assert any("Delivery_from_the_past_dropoff.png" in b.image_url for b in imgs)
    first = next(b for b in imgs if "Delivery_from_the_past_Customs" in b.image_url)
    assert first.caption == "Warehouse marked on map"
    texts = [b for b in blocks if b.kind == "text"]
    assert texts and texts[0].text.startswith("To begin, you need to have the")
    # "Guide" heading itself, edit-section junk and the quest-item table are gone
    full = " ".join(b.text for b in blocks)
    assert "[edit]" not in full and "Related Quest Items" not in full
    assert not any(b.kind == "heading" and b.text.lower() == "guide" for b in blocks)
    # gallery <li> are not bullets
    assert not any(b.kind == "bullet" and b.text == "" for b in blocks)
    # reading order: first text before first image
    assert blocks.index(texts[0]) < blocks.index(imgs[0])


SYNTH = """
<div class="mw-parser-output">
<h2><span class="mw-headline">Guide</span><span class="mw-editsection">[<a>edit</a>]</span></h2>
<h3><span class="mw-headline" id="A">Part A</span><span class="mw-editsection"><span>[</span>edit<span>]</span></span></h3>
<p>Go to <a href="/wiki/X">Customs</a>.<sup class="reference">[1]</sup> Then
 <b>run</b>.</p>
<ul><li>First <i>step</i><ul><li>Nested step</li></ul></li><li>Second</li></ul>
<figure class="thumb"><a class="image"><img alt="Map" src="data:image/gif;base64,AAAA" width="300" height="200"
 data-src="https://static.wikia.nocookie.net/g/images/a/ab/Map.png/revision/latest/scale-to-width-down/300?cb=1"></a>
<figcaption>The <b>map</b> spot</figcaption></figure>
<img alt="icon" width="20" src="https://static.wikia.nocookie.net/g/images/i.png/revision/latest?cb=2">
<img alt="Plain" width="400" src="https://static.wikia.nocookie.net/g/images/p.png/revision/latest?cb=3">
<table class="wikitable"><tr><td>Reward roubles</td></tr></table>
<script>var x=1;</script><style>.a{}</style>
<div class="wikia-gallery"><div class="wikia-gallery-item"><div class="thumb"><img alt="G1"
 data-src="https://static.wikia.nocookie.net/g/images/g.png/revision/latest?cb=4" width="200"></div>
<div class="lightbox-caption">Gallery caption</div></div></div>
</div>
"""


def test_parse_synthetic_structures():
    blocks = parse_guide_html(SYNTH)
    kinds = [(b.kind, b.text) for b in blocks]
    assert ("heading", "Part A") in kinds
    assert ("text", "Go to Customs. Then run.") in kinds
    assert ("bullet", "First step") in kinds and ("bullet", "Nested step") in kinds
    assert ("bullet", "Second") in kinds
    assert not any("Reward roubles" in t or "var x" in t or ".a{}" in t for _, t in kinds)
    imgs = [b for b in blocks if b.kind == "image"]
    assert [b.text for b in imgs][:2] == ["Map", "Plain"]
    assert imgs[0].image_url == "https://static.wikia.nocookie.net/g/images/a/ab/Map.png/revision/latest/scale-to-width-down/800?cb=1"
    assert imgs[0].caption == "The map spot"
    assert imgs[1].image_url.endswith("/revision/latest/scale-to-width-down/800?cb=3")
    assert not any(b.text == "icon" for b in imgs)   # tiny icon skipped
    assert all(b.caption == "" for b in imgs[1:2])


def _guide_transport(calls):
    sections = _load("delivery_sections.json")
    section = _load("delivery_guide_section.json")

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(dict(req.url.params))
        q = req.url.params
        assert req.headers["user-agent"].startswith("tarkov-quest-helper/")
        if q.get("prop") == "sections":
            return httpx.Response(200, json=sections)
        if q.get("section") == "4":
            return httpx.Response(200, json=section)
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def test_section_discovery_and_cache(tmp_path):
    calls: list[dict] = []
    store = MediaStore(tmp_path, client=httpx.Client(transport=_guide_transport(calls)), api_interval=0)
    g = store.guide("t1", "Delivery From the Past")
    assert g is not None and g.task_id == "t1"
    assert g.url == "https://escapefromtarkov.fandom.com/wiki/Delivery_From_the_Past"
    assert g.fetched and any(b.kind == "image" for b in g.blocks)
    assert [c.get("section") for c in calls] == [None, "4"]   # Guide is section 4, not 1
    assert calls[1]["prop"] == "text" and calls[1]["redirects"] == "1"
    n = len(calls)
    g2 = store.guide("t1", "Delivery From the Past")
    assert len(calls) == n                                    # served from disk
    assert [b.kind for b in g2.blocks] == [b.kind for b in g.blocks]
    # a new store (new process) also reads the cache, even offline
    off = MediaStore(tmp_path, offline=True)
    assert off.guide("t1", "Delivery From the Past") is not None
    store.guide("t1", "Delivery From the Past", refresh=True)
    assert len(calls) == n + 2


def test_missing_page_or_section_is_none_and_negative_cached(tmp_path):
    calls = []

    def handler(req):
        calls.append(1)
        if req.url.params.get("page") == "Nope":
            return httpx.Response(200, json={"error": {"code": "missingtitle"}})
        return httpx.Response(200, json={"parse": {"title": "Q", "sections": [{"line": "Objectives", "index": "1"}]}})
    store = MediaStore(tmp_path, client=httpx.Client(transport=httpx.MockTransport(handler)), api_interval=0)
    assert store.guide("a", "Nope") is None
    assert store.guide("b", "NoGuide") is None
    n = len(calls)
    assert store.guide("a", "Nope") is None and store.guide("b", "NoGuide") is None
    assert len(calls) == n


def test_network_error_returns_none_without_caching(tmp_path):
    def handler(req):
        raise httpx.ConnectError("down")
    store = MediaStore(tmp_path, client=httpx.Client(transport=httpx.MockTransport(handler)), api_interval=0)
    assert store.guide("a", "Whatever") is None
    assert not (tmp_path / "guides").exists() or not list((tmp_path / "guides").glob("*.json"))


def test_offline_never_touches_network(tmp_path):
    def handler(req):
        raise AssertionError("network used")
    store = MediaStore(tmp_path, client=httpx.Client(transport=httpx.MockTransport(handler)), offline=True)
    assert store.guide("a", "X") is None
    assert store.item_images(["A"]) == {}
    assert store.map_data("customs") is None
    assert store.image_path("https://static.wikia.nocookie.net/x.png") is None
    assert store.prefetch([("a", "X")], ["customs"]) == 0
