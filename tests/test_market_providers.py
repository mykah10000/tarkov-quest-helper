import httpx

from tarkov_helper.market import providers
from tarkov_helper.market.providers import TarkovDevPrices, TarkovMarketPrices, best_buy, flea_price, trader_price
from tarkov_helper.models import Item, Price, Profile


def item(snapshot, iid):
    return snapshot.item_by_id()[iid]


def test_flea_locked_below_level_15(snapshot):
    p = Profile(level=10, roubles=1)
    # salewa: flea 22500 vs therapist LL2 26000 -> LL1 can't use trader; none
    assert best_buy(item(snapshot, "i_salewa"), p, set()) is None
    # scav vest: flea locked, ragman LL1 offer is legal
    b = best_buy(item(snapshot, "i_scavvest"), p, set())
    assert b.vendor == "ragman"


def test_flea_unlocked_picks_cheapest(snapshot):
    p = Profile(level=20)
    assert best_buy(item(snapshot, "i_scavvest"), p, set()).vendor == "flea-market"
    assert best_buy(item(snapshot, "i_mp133"), p, set()).vendor == "prapor"


def test_item_flea_level_requirement():
    it = Item("x", "X", buy_for=[Price("flea-market", 100)], min_level_for_flea=30)
    assert best_buy(it, Profile(level=20), set()) is None
    assert best_buy(it, Profile(level=30), set()).vendor == "flea-market"


def test_trader_level_gating(snapshot):
    it = item(snapshot, "i_salewa")
    p = Profile(level=5)
    assert trader_price(it, p, set()) is None
    p.trader_levels["therapist"] = 2
    assert trader_price(it, p, set()).price_rub == 26000


def test_task_unlock_gating(snapshot):
    cam = item(snapshot, "i_wificam")
    p = Profile(level=5, trader_levels={"mechanic": 2})
    assert best_buy(cam, p, set()) is None
    assert best_buy(cam, p, {"t_gunsmith1"}).vendor == "mechanic"


def test_flea_price(snapshot):
    assert flea_price(item(snapshot, "i_salewa")) == 22500
    assert flea_price(Item("x", "X", avg24h_price=5)) == 5
    assert flea_price(Item("x", "X")) is None


def test_tarkovdev_refresh_monkeypatched(snapshot, monkeypatch):
    import tarkov_helper.data.api as api
    old = Item("a", "A", last_low_price=1)
    new = Item("a", "A", last_low_price=99, avg24h_price=100, buy_for=[Price("flea-market", 99)])

    class FakeClient:
        def fetch_items(self):
            return [new]
    monkeypatch.setattr(api, "TarkovDevClient", FakeClient)
    out = TarkovDevPrices().refresh([old])
    assert out[0].last_low_price == 99 and out[0].avg24h_price == 100


def test_tarkov_market_mapping(monkeypatch):
    rows = [
        {"name": "Salewa first aid kit", "shortName": "Salewa", "bsgId": "other", "price": 25000, "avg24hPrice": 26000},
        {"name": "Morphine injector", "bsgId": "i_morphine", "price": 30000, "avg24hPrice": 0},
        {"name": "Nope", "bsgId": "zzz", "price": 1},
    ]
    seen = {}

    def fake_get(url, headers=None, timeout=None):
        seen["url"], seen["headers"] = url, headers
        return httpx.Response(200, json=rows, request=httpx.Request("GET", url))
    monkeypatch.setattr(providers.httpx if hasattr(providers, "httpx") else httpx, "get", fake_get)
    items = [Item("i_salewa", "Salewa first aid kit", avg24h_price=1, last_low_price=1),
             Item("i_morphine", "Whatever", avg24h_price=7, last_low_price=7),
             Item("i_unmatched", "Unmatched", last_low_price=3)]
    out = TarkovMarketPrices("KEY").refresh(items)
    assert seen["headers"] == {"x-api-key": "KEY"} and "tarkov-market.app" in seen["url"]
    assert (out[0].last_low_price, out[0].avg24h_price) == (25000, 26000)
    assert (out[1].last_low_price, out[1].avg24h_price) == (30000, 7)  # avg 0 ignored
    assert out[2].last_low_price == 3
