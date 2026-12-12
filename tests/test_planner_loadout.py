from tarkov_helper.models import Objective
from tarkov_helper.planner.loadout import bring_list, compatible


def o(snapshot, tid, n=1):
    return next(x for x in snapshot.task_by_id()[tid].objectives if x.id == f"{tid}_o{n}")


def mk(id_, **kw):
    return Objective(id=id_, task_id="x", type="shoot", description="d", **kw)


def test_not_wearing_vs_wearing_armor():
    a = mk("a", not_wearing=["body armor"])
    b = mk("b", wearing=[["Scav Vest", "6B43 Zabralo-Sh body armor"]])
    assert not compatible(a, b) and not compatible(b, a)
    c = mk("c", wearing=[["Scav Vest"]])
    assert compatible(a, c)


def test_weapon_lists():
    a = mk("a", using_weapon=["Mosin", "SV-98"])
    assert not compatible(a, mk("b", using_weapon=["AKM"]))
    assert compatible(a, mk("c", using_weapon=["mosin"]))
    assert compatible(a, mk("d"))
    assert compatible(a, a)


def test_mods_stack():
    assert compatible(mk("a", weapon_mods=["suppressor"]), mk("b", weapon_mods=["scope"]))


def test_unprotected_vs_punisher(snapshot):
    assert compatible(o(snapshot, "t_unprotected"), o(snapshot, "t_punisher1"))


def test_bring_list_marker_and_key(snapshot, profile):
    profile.owned_keys.add("i_dorm220")
    items = bring_list([o(snapshot, "t_bpdepot"), o(snapshot, "t_chem1")], snapshot, profile)
    by_id = {b.item.id: b for b in items}
    assert by_id["i_ms2000"].count == 4 and by_id["i_ms2000"].reason == "marker"
    assert by_id["i_dorm220"].owned and by_id["i_dorm220"].reason == "key"


def test_bring_list_merges_markers(snapshot, profile):
    obj = o(snapshot, "t_bpdepot")
    items = bring_list([obj, obj], snapshot, profile)
    assert [b.count for b in items if b.item.id == "i_ms2000"] == [8]


def test_cheapest_key_alternative(snapshot, profile):
    obj = o(snapshot, "t_chem1")
    obj.required_keys = [[obj.required_keys[0][0], snapshot.item_by_id()["i_dorm114"].ref()]]
    (b,) = [x for x in bring_list([obj], snapshot, profile) if x.reason == "key"]
    assert b.item.id == "i_dorm220" and not b.owned
    profile.owned_keys.add("i_dorm114")
    (b,) = [x for x in bring_list([obj], snapshot, profile) if x.reason == "key"]
    assert b.item.id == "i_dorm114" and b.owned


def test_gear_and_quest_item(snapshot, profile):
    items = bring_list([o(snapshot, "t_unprotected"), o(snapshot, "t_punisher1"), o(snapshot, "t_dftp", 2),
                        o(snapshot, "t_tcamera")], snapshot, profile)
    reasons = {b.reason for b in items}
    assert {"gear", "plant"} <= reasons
    assert any("folder" in b.item.name.lower() for b in items)
    assert any(b.item.id == "i_wificam" for b in items)
