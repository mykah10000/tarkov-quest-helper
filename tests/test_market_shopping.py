from tarkov_helper.market.shopping import build_shopping_list, format_shopping
from tarkov_helper.models import BringItem, FirLine, ItemRef, Profile, Progress, RaidPlan


def ref(snapshot, iid):
    return snapshot.item_by_id()[iid].ref()


def raid(idx, *bring):
    return RaidPlan(index=idx, map="customs", map_name="Customs", bring=list(bring))


def key(snapshot, iid, tasks, **kw):
    return BringItem(ref(snapshot, iid), 1, "key", list(tasks), **kw)


def by_item(lines, iid, bucket=None):
    return [l for l in lines if l.item.id == iid and (bucket is None or l.bucket == bucket)]


def test_budget_split(snapshot):
    snapshot.item_by_id()["i_kiba"].buy_for[0].price_rub = 350_000
    prof = Profile(level=20, roubles=100_000)  # reserve 10k -> budget 90k
    route = [raid(1, key(snapshot, "i_dorm220", ["t_chem1"]), BringItem(ref(snapshot, "i_ms2000"), 2, "marker", ["t_bpdepot"])),
             raid(2, key(snapshot, "i_kiba", ["t_kiba"]))]
    lines = build_shopping_list(snapshot, prof, Progress(), route, [], horizon=5)
    # dorm220: prapor? trader price 3000 not in buy_for; flea 12000
    assert by_item(lines, "i_dorm220")[0].bucket == "buy_now"
    ms = by_item(lines, "i_ms2000")[0]
    assert ms.count == 2 and ms.unit_price == 36000 and ms.bucket == "buy_now"
    kiba = by_item(lines, "i_kiba")[0]
    assert kiba.bucket == "buy_later" and "over budget" in kiba.reason
    assert "find in raid" in kiba.reason  # very expensive single-use key
    total = sum(l.total for l in lines if l.bucket == "buy_now")
    assert total <= 90_000


def test_reserve_capped_at_50k(snapshot):
    prof = Profile(level=20, roubles=2_000_000)
    route = [raid(1, key(snapshot, "i_kiba", ["t_kiba"]))]
    lines = build_shopping_list(snapshot, prof, Progress(), route, [])
    assert lines[0].bucket == "buy_now"
    prof.roubles = 130_000 + 49_999  # budget = 130000 - ... reserve 17,999 -> 161,999 > 130,000
    assert build_shopping_list(snapshot, prof, Progress(), route, [])[0].bucket == "buy_now"
    prof.roubles = 140_000  # reserve 14k -> budget 126k < 130k
    assert build_shopping_list(snapshot, prof, Progress(), route, [])[0].bucket == "buy_later"


def test_later_and_unpurchasable(snapshot):
    prof = Profile(level=20, roubles=1_000_000)
    snapshot.item_by_id()["i_salewa"].buy_for = []
    route = [raid(1, BringItem(ref(snapshot, "i_salewa"), 1, "gear", ["t1"])),
             raid(9, key(snapshot, "i_dorm114", ["t_x"]))]
    lines = build_shopping_list(snapshot, prof, Progress(), route, [], horizon=3)
    s = by_item(lines, "i_salewa")[0]
    assert s.bucket == "buy_later" and "not purchasable" in s.reason
    d = by_item(lines, "i_dorm114")[0]
    assert d.bucket == "buy_later" and d.reason == "needed in raid 9"


def test_owned_and_unknown_skipped(snapshot):
    prof = Profile(level=20, roubles=1_000_000, owned_keys={"i_dorm220"})
    route = [raid(1, key(snapshot, "i_dorm220", ["a"]),
                   BringItem(ref(snapshot, "i_dorm114"), 1, "key", ["a"], owned=True),
                   BringItem(ItemRef("q_unknown", "Quest thing"), 1, "plant", ["a"]))]
    assert build_shopping_list(snapshot, prof, Progress(), route, []) == []


def test_fir_lines(snapshot):
    prof = Profile(level=20, roubles=1_000_000)
    fir = [
        FirLine(ref(snapshot, "i_salewa"), need=3, have=1, found_in_raid=True, task_ids=["t_shortage"], first_raid=1),
        FirLine(ref(snapshot, "i_morphine"), need=4, have=0, found_in_raid=True, task_ids=["t_painkiller"]),
        FirLine(ref(snapshot, "i_scavvest"), need=1, have=0, found_in_raid=False, task_ids=["t_supplier"], first_raid=1),
    ]
    lines = build_shopping_list(snapshot, prof, Progress(), [], fir)
    fi = by_item(lines, "i_salewa", "find_in_raid")[0]
    assert fi.count == 2
    assert by_item(lines, "i_salewa", "dont_sell")
    assert by_item(lines, "i_morphine", "find_in_raid")[0].count == 4
    assert by_item(lines, "i_morphine", "dont_sell")
    vest = by_item(lines, "i_scavvest")
    assert [l.bucket for l in vest] == ["buy_now"]


def test_multi_use_key_ranked_first_and_aggregated(snapshot):
    prof = Profile(level=20, roubles=200_000)  # budget 180k
    route = [raid(1, key(snapshot, "i_dorm114", ["a"]), key(snapshot, "i_dorm220", ["a"]),
                   key(snapshot, "i_kiba", ["b"])),
             raid(2, key(snapshot, "i_dorm220", ["c"]))]
    lines = build_shopping_list(snapshot, prof, Progress(), route, [])
    d220 = by_item(lines, "i_dorm220")[0]
    assert d220.uses == 2 and d220.count == 1 and d220.first_raid == 1
    assert d220.bucket == "buy_now" and "multi-use" in d220.reason
    assert d220.task_ids == ["a", "c"]
    order = [l.item.id for l in lines if l.bucket == "buy_now"]
    assert order[0] == "i_dorm220"  # same raid, more uses beats cheaper


def test_consumables_sum(snapshot):
    prof = Profile(level=20, roubles=10_000_000)
    route = [raid(1, BringItem(ref(snapshot, "i_ms2000"), 2, "marker", ["a"])),
             raid(2, BringItem(ref(snapshot, "i_ms2000"), 1, "marker", ["b"]))]
    l = build_shopping_list(snapshot, prof, Progress(), route, [])[0]
    assert l.count == 3 and l.total == 108_000 and l.uses == 2


def test_format(snapshot):
    prof = Profile(level=20, roubles=100_000)
    route = [raid(1, key(snapshot, "i_dorm220", ["t"]), key(snapshot, "i_kiba", ["u"]))]
    fir = [FirLine(ref(snapshot, "i_salewa"), need=3, have=1, found_in_raid=True)]
    text = format_shopping(build_shopping_list(snapshot, prof, Progress(), route, fir), prof.roubles)
    for s in ("BUY NOW", "BUY LATER", "FIND IN RAID", "DON'T SELL", "12,000 ₽", "130,000 ₽", "remaining", "100,000 ₽"):
        assert s in text
    assert "remaining after buy-now: 88,000 ₽" in text
