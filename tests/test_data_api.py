import json
from pathlib import Path

import httpx
import pytest

from tarkov_helper.data.api import ApiUnavailable, TarkovDevClient

FX = Path(__file__).parent / "fixtures" / "api"


def _load(name):
    return json.loads((FX / name).read_text(encoding="utf-8"))


def make_client(handler, **kw):
    return TarkovDevClient(transport=httpx.MockTransport(handler), backoff=0, sleep=lambda s: None, **kw)


def router(requests=None):
    misc = _load("misc.json")

    def handler(req: httpx.Request) -> httpx.Response:
        q = json.loads(req.content)["query"]
        if requests is not None:
            requests.append(q)
        assert "gameMode: regular" in q  # enum, unquoted
        if "tasks(" in q:
            return httpx.Response(200, json=_load("tasks.json"))
        if "items(" in q:
            return httpx.Response(200, json=_load("items.json"))
        if "maps(" in q:
            return httpx.Response(200, json=_load("maps.json"))
        if "fleaMarket" in q:
            return httpx.Response(200, json=misc["flea"])
        if "traders(" in q:
            return httpx.Response(200, json=misc["traders"])
        return httpx.Response(400)
    return handler


def test_fetch_tasks_mapping():
    c = make_client(router())
    tasks = {t.id: t for t in c.fetch_tasks()}
    assert set(tasks) == {"t-debut", "t-gear"}
    debut, gear = tasks["t-debut"], tasks["t-gear"]
    assert debut.trader == "prapor" and debut.map is None and debut.experience == 3000
    assert debut.objectives[0].target == "Scavs" and debut.objectives[0].count == 5
    assert debut.reward_items[0].short_name == "RUB"
    assert gear.map == "customs" and gear.kappa_required and gear.min_level == 10
    assert gear.prereqs[0].task_id == "t-debut" and gear.prereqs[0].statuses == ["complete", "active"]
    assert gear.trader_reqs[0].trader == "prapor" and gear.trader_reqs[0].value == 2
    shoot = gear.objectives[0]
    assert shoot.type == "shoot" and shoot.maps == ["customs"]
    assert shoot.target == "PMC, Raiders" and shoot.count == 3
    assert [[r.id for r in g] for g in shoot.required_keys] == [["k1", "k2"]]
    assert shoot.using_weapon == ["M4A1"]
    assert shoot.weapon_mods == ["Silencer A", "Silencer B"]
    assert shoot.wearing == [["Helmet X", "Vest Y"]]
    assert shoot.not_wearing == ["Cap Z"]
    assert shoot.distance == 50 and shoot.zones == ["Dorms"]
    give = gear.objectives[1]
    assert give.found_in_raid and give.count == 2 and give.items[0].id == "i-sw"
    mark = gear.objectives[2]
    assert mark.optional and mark.marker_item.short_name == "MS2000"
    assert mark.required_keys[0][0].id == "k3"
    assert gear.objectives[3].quest_item.id == "q1"
    assert gear.objectives[4].zones == ["z-bunker"]
    assert gear.objectives[5].zones == ["Crossroads"]
    assert gear.objectives[6].items[0].id == "bw"
    assert gear.objectives[7].type == "playerLevel" and gear.objectives[7].count == 1


def test_query_matches_schema_shapes():
    seen = []
    make_client(router(seen)).fetch_tasks()
    q = seen[0]
    assert "tasks(gameMode: regular, lang: en" in q
    for frag in ("... on TaskObjectiveShoot", "usingWeaponMods", "... on TaskObjectiveExtract { exitName }",
                 "... on TaskObjectiveUseItem", "finishRewards { items { item"):
        assert frag in q


def test_fetch_items_mapping():
    items = {i.id: i for i in make_client(router()).fetch_items()}
    sw = items["i-sw"]
    assert sw.types == ["provisions", "meds"] and sw.min_level_for_flea == 15
    assert [(p.vendor, p.price_rub) for p in sw.buy_for] == [("flea-market", 29000), ("therapist", 45000)]
    assert sw.buy_for[1].min_trader_level == 2 and sw.buy_for[1].task_unlock_id == "t-debut"
    assert [p.vendor for p in sw.sell_for] == ["therapist"]  # null priceRUB dropped
    k = items["k1"]
    assert k.avg24h_price is None and k.sell_for == [] and k.wiki_link == ""


def test_items_pagination():
    pages = []

    def handler(req):
        q = json.loads(req.content)["query"]
        import re
        off = int(re.search(r"offset: (\d+)", q).group(1))
        pages.append(off)
        rows = [{"id": f"i{n}", "name": "x", "basePrice": 1, "types": []} for n in range(off, min(off + 1000, 2300))]
        return httpx.Response(200, json={"data": {"items": rows}})

    items = make_client(handler).fetch_items()
    assert len(items) == 2300 and pages == [0, 1000, 2000]


def test_fetch_maps_and_flea_and_snapshot():
    c = make_client(router())
    maps = {m.normalized_name: m for m in c.fetch_maps()}
    assert maps["customs"].name_id == "bigmap" and maps["customs"].extracts == ["Crossroads", "ZB-1011"]
    assert len(maps["customs"].locks) == 1 and maps["customs"].locks[0].key.id == "k1"
    assert maps["woods"].min_level is None
    assert c.fetch_flea_min_level() == 20
    snap = c.fetch_snapshot()
    assert snap.flea_min_level == 20 and snap.traders == ["prapor", "therapist"]
    assert len(snap.tasks) == 2 and len(snap.items) == 2 and len(snap.maps) == 2 and snap.game_mode == "regular"


def test_errors_without_data_raise_and_retry():
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(200, json=_load("misc.json")["down"])

    c = make_client(handler)
    with pytest.raises(ApiUnavailable):
        c.fetch_tasks()
    assert len(calls) == 3


def test_network_error_raises_and_recovers():
    state = {"n": 0}

    def handler(req):
        state["n"] += 1
        if state["n"] < 3:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json=_load("misc.json")["flea"])

    assert make_client(handler).fetch_flea_min_level() == 20

    def dead(req):
        raise httpx.ConnectTimeout("t")
    with pytest.raises(ApiUnavailable):
        make_client(dead).fetch_maps()


def test_flea_min_level_defaults_to_15_on_failure():
    c = make_client(lambda req: httpx.Response(200, json=_load("misc.json")["down"]))
    assert c.fetch_flea_min_level() == 15
