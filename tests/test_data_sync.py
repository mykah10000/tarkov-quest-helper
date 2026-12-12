import httpx
import pytest

from tarkov_helper.data import sync as sync_mod
from tarkov_helper.data.api import ApiUnavailable, TarkovDevClient
from tarkov_helper.data.db import Database
from tarkov_helper.data.sync import sync
from tarkov_helper.models import Task, WikiInfo
from tests.test_data_api import make_client, router


class DownClient(TarkovDevClient):
    def __init__(self):
        super().__init__(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"errors": ["down"]})),
                         backoff=0, sleep=lambda s: None)


@pytest.fixture
def db():
    d = Database(":memory:")
    yield d
    d.close()


def test_initial_sync_then_fresh_skips(db):
    res = sync(db, quest_source="tarkov.dev", client=make_client(router()))
    assert res.ok and not res.used_cache and (res.tasks, res.items, res.maps) == (2, 2, 2)
    assert db.get_meta("flea_min_level") == "20" and db.get_meta("tasks_updated") and db.get_meta("prices_updated")
    snap = db.load_snapshot()
    assert snap.traders == ["prapor", "therapist"]

    class Boom(TarkovDevClient):
        def query(self, q):
            raise AssertionError("should not be called")
    res = sync(db, quest_source="tarkov.dev", client=Boom())
    assert res.ok and res.used_cache and res.tasks == 2


def test_stale_prices_only_refreshes_items(db):
    sync(db, quest_source="tarkov.dev", client=make_client(router()))
    db.set_meta("prices_updated", "2000-01-01T00:00:00+00:00")
    seen = []
    res = sync(db, quest_source="tarkov.dev", client=make_client(router(seen)))
    assert res.ok and len(seen) == 1 and "items(" in seen[0]


def test_prices_only_and_force(db):
    sync(db, quest_source="tarkov.dev", client=make_client(router()))
    seen = []
    sync(db, force=True, prices_only=True, quest_source="tarkov.dev", client=make_client(router(seen)))
    assert len(seen) == 1 and "items(" in seen[0]
    seen.clear()
    sync(db, force=True, quest_source="tarkov.dev", client=make_client(router(seen)))
    assert any("tasks(" in q for q in seen) and any("items(" in q for q in seen)


def test_api_down_with_cache(db):
    sync(db, quest_source="tarkov.dev", client=make_client(router()))
    res = sync(db, force=True, quest_source="tarkov.dev", client=DownClient())
    assert res.ok and res.used_cache and res.tasks == 2
    assert "unavailable" in " ".join(res.messages)


def test_api_down_no_cache(db):
    res = sync(db, quest_source="tarkov.dev", client=DownClient())
    assert not res.ok and "no cached data" in res.messages[0]


def test_api_down_no_cache_wiki_fallback(db, monkeypatch):
    monkeypatch.setattr(sync_mod, "wiki_fallback_tasks",
                        lambda: [Task(id="wiki:a", name="A", normalized_name="a", trader="prapor")])
    res = sync(db, allow_wiki_fallback=True, quest_source="tarkov.dev", client=DownClient())
    assert res.ok and res.tasks == 1 and db.load_tasks()[0].id == "wiki:a"
    # without the flag and without force: not used
    db2 = Database(":memory:")
    assert not sync(db2, quest_source="tarkov.dev", client=DownClient()).ok


def test_with_wiki_fetches_only_missing(db, monkeypatch):
    sync(db, quest_source="tarkov.dev", client=make_client(router()))
    db.save_wiki(WikiInfo(task_id="t-debut", title="Debut"))
    fetched = []

    def fake(task_id, title):
        fetched.append(title)
        return WikiInfo(task_id=task_id, title=title, guide="g")

    monkeypatch.setattr(sync_mod, "fetch_wiki", fake)
    res = sync(db, with_wiki=True, quest_source="tarkov.dev", client=make_client(router()))
    assert fetched == ["Gear Check"] and res.wiki == 1 and db.load_wiki("t-gear").guide == "g"


# ---- wiki-primary ---------------------------------------------------------------------------
from pathlib import Path

from tarkov_helper.data import merge
from tarkov_helper.data.wiki import parse_quest_page
from tarkov_helper.models import ItemRef, Progress

FX = Path(__file__).parent / "fixtures"
OVERVIEW = (FX / "wiki_quests_overview.txt").read_text(encoding="utf-8")
PAGES = {"Collector": (FX / "wiki_collector_full.txt").read_text(encoding="utf-8"),
         "Debut": (FX / "wiki_debut.txt").read_text(encoding="utf-8"),
         "Background Check": (FX / "wiki_background_check.txt").read_text(encoding="utf-8")}


def wiki_client():
    def handler(req):
        if req.url.params["action"] == "parse":
            return httpx.Response(200, json={"parse": {"title": "Quests", "wikitext": {"*": OVERVIEW}}})
        out = [{"title": t, "revisions": [{"slots": {"main": {"content": PAGES[t]}}}]} if t in PAGES
               else {"title": t, "missing": True} for t in req.url.params["titles"].split("|")]
        return httpx.Response(200, json={"query": {"pages": out}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_wiki_primary_api_down_builds_placeholders(db):
    res = sync(db, force=True, client=DownClient(), wiki_client=wiki_client())
    assert res.ok and res.tasks == 6 and res.wiki == 3
    assert any("unavailable" in m for m in res.messages)
    ids = {t.id for t in db.load_tasks()}
    assert "wiki:debut" in ids
    items = {i.id: i for i in db.load_items()}
    assert items["wiki-item:machinery-key"].types == ["keys"] and items["wiki-item:antique-axe"].types == []
    assert items["wiki-item:antique-axe"].buy_for == []
    assert {m.normalized_name for m in db.load_maps()} >= {"customs", "woods"}
    assert db.load_wiki("wiki:collector").guide == "Collect things."
    assert db.get_meta("prices_updated") is None  # placeholders are not a price refresh


def test_wiki_primary_enriches_from_api_and_remaps_progress(db):
    # first run: API down, progress recorded against wiki ids
    sync(db, force=True, client=DownClient(), wiki_client=wiki_client())
    db.save_progress(Progress(completed={"wiki:debut"}, objectives_done={"wiki:debut:1"},
                              objective_counts={"wiki:debut:1": 3}, item_have={"wiki-item:salewa-first-aid-kit": 2}))
    # second run: API up (fixture has tasks t-debut / t-gear and item i-sw "Salewa first aid kit")
    api = make_client(router())
    res = sync(db, force=True, client=api, wiki_client=wiki_client())
    assert res.ok
    tasks = {t.name: t for t in db.load_tasks()}
    assert tasks["Debut"].id == "t-debut"            # BSG id adopted
    assert tasks["Debut"].wiki_link and tasks["Collector"].id == "wiki:collector"  # unmatched keep wiki ids
    assert {p.task_id for p in tasks["Collector"].prereqs} == {"wiki:chemical-part-3", "t-debut"}
    ids = [i.id for o in tasks["Chemical - Part 3"].objectives for i in o.items]
    assert ids == ["i-sw"]                            # wiki-item resolved to the real item id
    prog = db.load_progress()
    assert prog.completed == {"t-debut"} and prog.objectives_done == {"t-debut:1"}
    assert prog.objective_counts == {"t-debut:1": 3} and prog.item_have == {"i-sw": 2}
    # ids stay stable when the API goes down again
    sync(db, force=True, client=DownClient(), wiki_client=wiki_client())
    assert {t.name: t.id for t in db.load_tasks()}["Debut"] == "t-debut"
    assert db.load_wiki("t-debut") is not None


def test_remap_progress_and_apply_maps_units():
    p = Progress(completed={"wiki:a", "x"}, failed={"wiki:b"}, started={"wiki:c"})
    assert merge.remap_progress(p, {"wiki:a": "A", "wiki:b": "B"}, {})
    assert p.completed == {"A", "x"} and p.failed == {"B"} and p.started == {"wiki:c"}
    assert not merge.remap_progress(p, {}, {})
    t, _, _ = parse_quest_page("Background Check", PAGES["Background Check"], trader="prapor")
    merge.apply_id_maps([t], {t.id: "BSG"}, {"wiki-item:machinery-key": "k9"})
    assert t.id == "BSG" and t.objectives[0].id == "BSG:1" and t.objectives[0].task_id == "BSG"
    assert t.objectives[1].required_keys[0][0] == ItemRef("k9", "Machinery key")


def test_wiki_down_with_cache_and_without(db):
    def dead(req):
        raise httpx.ConnectError("x")
    dead_wiki = httpx.Client(transport=httpx.MockTransport(dead))
    res = sync(db, force=True, client=DownClient(), wiki_client=dead_wiki)
    assert not res.ok
    sync(db, force=True, client=DownClient(), wiki_client=wiki_client())
    res = sync(db, force=True, client=DownClient(), wiki_client=dead_wiki)
    assert res.ok and res.used_cache and res.tasks == 6
