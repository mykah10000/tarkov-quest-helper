from tarkov_helper.models import WikiInfo
from tarkov_helper.planner.router import format_route, plan_route


def route(snapshot, profile, progress, n=10, wiki=None):
    return plan_route(snapshot, profile, progress, n, wiki)


def raid_of(raids, obj_id):
    for r in raids:
        if any(s.objective_id == obj_id for s in r.steps):
            return r
    return None


def test_route_has_raids(snapshot, profile, progress):
    raids = route(snapshot, profile, progress)
    assert len(raids) >= 3
    assert [r.index for r in raids] == list(range(1, len(raids) + 1))
    assert not progress.completed  # input not mutated


def test_first_raid_packs_multiple(snapshot, profile, progress):
    r = route(snapshot, profile, progress)[0]
    assert r.map
    real = [t for t in r.task_ids if any(s.task_id == t and s.kind == "objective" for s in r.steps)]
    assert len(real) >= 2


def test_delivery_find_before_plant(snapshot, profile, progress):
    raids = route(snapshot, profile, progress, 12)
    find, plant = raid_of(raids, "t_dftp_o1"), raid_of(raids, "t_dftp_o2")
    assert find and plant
    assert find.map == "customs" and plant.map == "factory"
    assert find.index < plant.index


def test_shootout_picnic_spans_woods_raids(snapshot, profile, progress):
    raids = route(snapshot, profile, progress, 15)
    picnic = [r for r in raids if any(s.objective_id == "t_picnic_o1" for s in r.steps)]
    assert len(picnic) >= 2
    assert all(r.map == "woods" for r in picnic)
    assert any("continue:" in s.text for r in picnic[:1] for s in r.steps if s.objective_id == "t_picnic_o1")
    assert not any("continue:" in s.text for s in picnic[-1].steps if s.objective_id == "t_picnic_o1")


def test_bp_depot_bring(snapshot, profile, progress):
    raids = route(snapshot, profile, progress, 20)
    r = raid_of(raids, "t_bpdepot_o1")
    assert r is not None
    ms = [b for b in r.bring if b.item.id == "i_ms2000"]
    assert ms and ms[0].count == 4
    chem = raid_of(raids, "t_chem1_o1")
    assert any(b.item.id == "i_dorm220" for b in chem.bring)


def test_owned_key_flag_and_no_warning(snapshot, profile, progress):
    profile.owned_keys.add("i_dorm220")
    raids = route(snapshot, profile, progress)
    chem = raid_of(raids, "t_chem1_o1")
    assert next(b for b in chem.bring if b.item.id == "i_dorm220").owned
    assert not any("dorm room 220" in n.lower() for n in chem.notes)


def test_tip_from_wiki(snapshot, profile, progress):
    wiki = {"t_debut": WikiInfo("t_debut", "Debut", guide="Kill scavs near the road. Second sentence.")}
    r = route(snapshot, profile, progress, 3, wiki)
    tips = [s.tip for x in r for s in x.steps if s.task_id == "t_debut" and s.tip]
    assert tips and tips[0] == "Kill scavs near the road."


def test_turnin_and_fir_notes(snapshot, profile, progress):
    raids = route(snapshot, profile, progress)
    turned = [s.task_name for r in raids for s in r.steps if s.kind == "turnin"]
    assert "Debut" in turned and "Shortage" not in turned   # FIR items not in hand yet
    assert any("Shortage" in n and "Salewa" in n and "FIR" in n for r in raids for n in r.notes)


def test_fir_turnin_listed_when_items_in_hand(snapshot, profile, progress):
    progress.item_have["i_salewa"] = 3
    raids = route(snapshot, profile, progress)
    turned = [s.task_name for r in raids for s in r.steps if s.kind == "turnin"]
    assert "Shortage" in turned


def test_blocked_when_nothing_to_do(snapshot, profile, progress):
    raids = route(snapshot, profile, progress, 100)
    last = raids[-1]
    assert last.map == "" and any(s.kind == "note" for s in last.steps)
    assert any("Mechanic LL2" in s.text for s in last.steps)


def test_format_route(snapshot, profile, progress):
    text = format_route(route(snapshot, profile, progress))
    assert "=== Raid 1" in text
    assert "[Debut]" in text
    assert "Bring:" in text or "1." in text
    assert "Turn in:" in text
    assert "Extract." in text


def test_objective_cap_per_raid(snapshot, profile, progress):
    from tarkov_helper.planner.router import plan_route
    raids = plan_route(snapshot, profile, progress, 10, max_objectives=2)
    for r in raids:
        objs = [s for s in r.steps if s.kind in ("objective",) and s.objective_id]
        assert len(objs) <= 2
