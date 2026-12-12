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
    res = sync(db, client=make_client(router()))
    assert res.ok and not res.used_cache and (res.tasks, res.items, res.maps) == (2, 2, 2)
    assert db.get_meta("flea_min_level") == "20" and db.get_meta("tasks_updated") and db.get_meta("prices_updated")
    snap = db.load_snapshot()
    assert snap.traders == ["prapor", "therapist"]

    class Boom(TarkovDevClient):
        def query(self, q):
            raise AssertionError("should not be called")
    res = sync(db, client=Boom())
    assert res.ok and res.used_cache and res.tasks == 2


def test_stale_prices_only_refreshes_items(db):
    sync(db, client=make_client(router()))
    db.set_meta("prices_updated", "2000-01-01T00:00:00+00:00")
    seen = []
    res = sync(db, client=make_client(router(seen)))
    assert res.ok and len(seen) == 1 and "items(" in seen[0]


def test_prices_only_and_force(db):
    sync(db, client=make_client(router()))
    seen = []
    sync(db, force=True, prices_only=True, client=make_client(router(seen)))
    assert len(seen) == 1 and "items(" in seen[0]
    seen.clear()
    sync(db, force=True, client=make_client(router(seen)))
    assert any("tasks(" in q for q in seen) and any("items(" in q for q in seen)


def test_api_down_with_cache(db):
    sync(db, client=make_client(router()))
    res = sync(db, force=True, client=DownClient())
    assert res.ok and res.used_cache and res.tasks == 2
    assert "unavailable" in " ".join(res.messages)


def test_api_down_no_cache(db):
    res = sync(db, client=DownClient())
    assert not res.ok and "no cached data" in res.messages[0]


def test_api_down_no_cache_wiki_fallback(db, monkeypatch):
    monkeypatch.setattr(sync_mod, "wiki_fallback_tasks",
                        lambda: [Task(id="wiki:a", name="A", normalized_name="a", trader="prapor")])
    res = sync(db, allow_wiki_fallback=True, client=DownClient())
    assert res.ok and res.tasks == 1 and db.load_tasks()[0].id == "wiki:a"
    # without the flag and without force: not used
    db2 = Database(":memory:")
    assert not sync(db2, client=DownClient()).ok


def test_with_wiki_fetches_only_missing(db, monkeypatch):
    sync(db, client=make_client(router()))
    db.save_wiki(WikiInfo(task_id="t-debut", title="Debut"))
    fetched = []

    def fake(task_id, title):
        fetched.append(title)
        return WikiInfo(task_id=task_id, title=title, guide="g")

    monkeypatch.setattr(sync_mod, "fetch_wiki", fake)
    res = sync(db, with_wiki=True, client=make_client(router()))
    assert fetched == ["Gear Check"] and res.wiki == 1 and db.load_wiki("t-gear").guide == "g"
