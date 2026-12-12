"""Builds tests/fixtures/snapshot.json — a SMALL, SYNTHETIC dataset for unit tests.

Quest names are real but objectives, ids and prices are simplified approximations,
chosen to exercise the planner: prerequisites, multiple maps, keys, markers,
planting, gear/weapon constraints, FIR hand-ins, trader vs flea offers.
Run:  python tests/fixtures/make_snapshot.py
"""
from __future__ import annotations

from pathlib import Path

from tarkov_helper.models import (
    Item, ItemRef, Lock, MapInfo, Objective, Price, Snapshot, Task, TaskRequirement,
    TraderRequirement, save_snapshot,
)

I = {
    "salewa": Item("i_salewa", "Salewa first aid kit", "Salewa", ["meds"], 21000, 24000, 22500, 15,
                   [Price("flea-market", 22500), Price("therapist", 26000, 2)], [Price("therapist", 12000)]),
    "morphine": Item("i_morphine", "Morphine injector", "Morphine", ["meds", "injectors"], 17000, 31000, 29000, 15,
                     [Price("flea-market", 29000)], [Price("therapist", 9000)]),
    "ms2000": Item("i_ms2000", "MS2000 Marker", "MS2000", ["barter"], 30000, 38000, 36000, 15,
                   [Price("flea-market", 36000), Price("skier", 41000, 1)], [Price("skier", 15000)]),
    "dorm220": Item("i_dorm220", "Dorm room 220 key", "D220", ["keys"], 8000, 15000, 12000, 15,
                    [Price("flea-market", 12000)], [Price("prapor", 3000)]),
    "dorm114": Item("i_dorm114", "Dorm room 114 key", "D114", ["keys"], 9000, 22000, 20000, 15,
                    [Price("flea-market", 20000)], [Price("prapor", 3500)]),
    "scavvest": Item("i_scavvest", "Scav Vest", "Scav", ["rig"], 6000, 9000, 8000, 15,
                     [Price("flea-market", 8000), Price("ragman", 9500, 1)], [Price("ragman", 3000)]),
    "mp133": Item("i_mp133", "MP-133 12ga pump-action shotgun", "MP-133", ["gun"], 16000, 22000, 20000, 15,
                  [Price("flea-market", 20000), Price("prapor", 19000, 1)], [Price("prapor", 8000)]),
    "iskra": Item("i_iskra", "Iskra ration pack", "Iskra", ["food"], 12000, 19000, 18000, 15,
                  [Price("flea-market", 18000)], [Price("jaeger", 6000)]),
    "wifi_cam": Item("i_wificam", "WI-FI Camera", "Camera", ["barter"], 60000, 95000, 90000, 15,
                     [Price("flea-market", 90000), Price("mechanic", 98000, 2, "t_gunsmith1")], [Price("mechanic", 30000)]),
    "kiba": Item("i_kiba", "KIBA Arms outer door key", "KIBA out", ["keys"], 50000, 140000, 130000, 15,
                 [Price("flea-market", 130000)], [Price("prapor", 20000)]),
    "suppressor": Item("i_supp", "Kiba Arms 12ga suppressor", "Supp", ["mods"], 18000, 25000, 24000, 15,
                       [Price("flea-market", 24000), Price("peacekeeper", 23000, 1)], [Price("mechanic", 7000)]),
}
R = {k: v.ref() for k, v in I.items()}


def obj(task, n, type_, desc, **kw):
    return Objective(id=f"{task}_o{n}", task_id=task, type=type_, description=desc, **kw)


ANY4 = ["customs", "woods", "interchange", "ground-zero"]

TASKS = [
    Task("t_debut", "Debut", "debut", "prapor", None, 1, 3000, True, False,
         "https://escapefromtarkov.fandom.com/wiki/Debut",
         objectives=[obj("t_debut", 1, "shoot", "Eliminate 5 Scavs on Woods, Ground Zero, Interchange or Customs",
                         maps=ANY4, count=5, target="Scavs")]),
    Task("t_checking", "Checking", "checking", "prapor", "customs", 2, 4000, True, False,
         prereqs=[TaskRequirement("t_debut")],
         objectives=[
             obj("t_checking", 1, "findQuestItem", "Locate and obtain the bronze pocket watch on Customs",
                 maps=["customs"], zones=["Truck by the dorms"], quest_item=ItemRef("q_watch", "Bronze pocket watch")),
             obj("t_checking", 2, "giveQuestItem", "Hand over the pocket watch",
                 quest_item=ItemRef("q_watch", "Bronze pocket watch")),
         ]),
    Task("t_picnic", "Shootout Picnic", "shootout-picnic", "prapor", "woods", 3, 5000, True, False,
         prereqs=[TaskRequirement("t_debut")],
         objectives=[obj("t_picnic", 1, "shoot", "Eliminate 15 Scavs on Woods", maps=["woods"], count=15, target="Scavs")]),
    Task("t_dftp", "Delivery from the Past", "delivery-from-the-past", "prapor", None, 5, 7000, True, False,
         prereqs=[TaskRequirement("t_checking")],
         objectives=[
             obj("t_dftp", 1, "findQuestItem", "Obtain the secure folder 0022 in the Tarcone Director's office on Customs",
                 maps=["customs"], zones=["Tarcone Director's office"],
                 quest_item=ItemRef("q_folder22", "Secure folder 0022")),
             obj("t_dftp", 2, "plantQuestItem", "Stash the folder in the break room on Factory",
                 maps=["factory"], zones=["Factory break room"], quest_item=ItemRef("q_folder22", "Secure folder 0022")),
             obj("t_dftp", 3, "extract", "Survive and extract from Factory", maps=["factory"]),
         ]),
    Task("t_bpdepot", "BP Depot", "bp-depot", "prapor", "customs", 6, 8000, True, False,
         prereqs=[TaskRequirement("t_dftp")],
         objectives=[obj("t_bpdepot", 1, "mark", "Locate and mark the fuel tanks with an MS2000 Marker on Customs",
                         maps=["customs"], count=4, zones=["Fuel tanks"], marker_item=R["ms2000"])]),
    Task("t_shortage", "Shortage", "shortage", "therapist", None, 1, 2500, True, False,
         objectives=[
             obj("t_shortage", 1, "findItem", "Find 3 Salewa first aid kits in raid", count=3, found_in_raid=True, items=[R["salewa"]]),
             obj("t_shortage", 2, "giveItem", "Hand over 3 Salewa first aid kits", count=3, found_in_raid=True, items=[R["salewa"]]),
         ]),
    Task("t_sanitary1", "Sanitary Standards - Part 1", "sanitary-standards-part-1", "therapist", "customs", 3, 5000, True, False,
         prereqs=[TaskRequirement("t_shortage")],
         objectives=[
             obj("t_sanitary1", 1, "findQuestItem", "Obtain the gas analyzer on Customs",
                 maps=["customs"], zones=["Dorms"], quest_item=ItemRef("q_gasan", "Gas analyzer (quest)")),
             obj("t_sanitary1", 2, "giveQuestItem", "Hand over the gas analyzer", quest_item=ItemRef("q_gasan", "Gas analyzer (quest)")),
         ]),
    Task("t_painkiller", "Painkiller", "painkiller", "therapist", None, 6, 6000, True, False,
         prereqs=[TaskRequirement("t_shortage")],
         objectives=[obj("t_painkiller", 1, "giveItem", "Hand over 4 morphine injectors", count=4,
                         found_in_raid=True, items=[R["morphine"]])]),
    Task("t_chem1", "Chemical - Part 1", "chemical-part-1", "skier", "customs", 4, 6000, True, False,
         objectives=[
             obj("t_chem1", 1, "findQuestItem", "Obtain the chemical container in dorm room 220 on Customs",
                 maps=["customs"], zones=["Dorm room 220"], required_keys=[[R["dorm220"]]],
                 quest_item=ItemRef("q_chem", "Chemical container")),
             obj("t_chem1", 2, "giveQuestItem", "Hand over the container", quest_item=ItemRef("q_chem", "Chemical container")),
         ]),
    Task("t_supplier", "Supplier", "supplier", "skier", None, 2, 3000, False, False,
         objectives=[obj("t_supplier", 1, "giveItem", "Hand over 1 Scav Vest (found in raid)", count=1,
                         found_in_raid=True, items=[R["scavvest"]])]),
    Task("t_gunsmith1", "Gunsmith - Part 1", "gunsmith-part-1", "mechanic", None, 2, 4000, True, False,
         objectives=[obj("t_gunsmith1", 1, "buildWeapon", "Modify an MP-133 to comply with the given specifications",
                         items=[R["mp133"]])]),
    Task("t_intro", "Introduction", "introduction", "jaeger", "woods", 2, 3500, True, False,
         objectives=[obj("t_intro", 1, "visit", "Locate Jaeger's camp at the specified spot on Woods",
                         maps=["woods"], zones=["Jaeger's camp"])]),
    Task("t_acq", "Acquaintance", "acquaintance", "jaeger", None, 3, 4000, True, False,
         prereqs=[TaskRequirement("t_intro")],
         objectives=[obj("t_acq", 1, "giveItem", "Hand over 2 Iskra ration packs", count=2, found_in_raid=True, items=[R["iskra"]])]),
    Task("t_unprotected", "The Survivalist Path - Unprotected but Dangerous", "unprotected-but-dangerous", "jaeger",
         "reserve", 12, 9000, True, False,
         prereqs=[TaskRequirement("t_acq")],
         objectives=[obj("t_unprotected", 1, "shoot", "Eliminate 5 Scavs on Reserve without wearing body armor",
                         maps=["reserve"], count=5, target="Scavs", not_wearing=["body armor"])]),
    Task("t_punisher1", "The Punisher - Part 1", "the-punisher-part-1", "prapor", "shoreline", 10, 8000, True, False,
         prereqs=[TaskRequirement("t_bpdepot")],
         objectives=[obj("t_punisher1", 1, "shoot", "Eliminate 6 Scavs on Shoreline with a suppressed weapon",
                         maps=["shoreline"], count=6, target="Scavs", weapon_mods=["suppressor"])]),
    Task("t_tcamera", "Wi-Fi Camera Setup", "wifi-camera-setup", "mechanic", "customs", 8, 7000, False, True,
         prereqs=[TaskRequirement("t_gunsmith1")], trader_reqs=[TraderRequirement("mechanic", "level", 2)],
         objectives=[obj("t_tcamera", 1, "plantItem", "Place a WI-FI Camera overlooking the dorms on Customs",
                         maps=["customs"], zones=["Dorms roof"], items=[R["wifi_cam"]])]),
    Task("t_kiba", "Gunsmith - KIBA check", "kiba-check", "mechanic", "interchange", 9, 6000, False, False,
         prereqs=[TaskRequirement("t_gunsmith1")],
         objectives=[obj("t_kiba", 1, "visit", "Check the KIBA Arms store on Interchange",
                         maps=["interchange"], zones=["KIBA Arms"], required_keys=[[R["kiba"]]])]),
]

MAPS = [
    MapInfo("m_customs", "Customs", "customs", "bigmap", None,
            [Lock(R["dorm220"]), Lock(R["dorm114"])], ["ZB-1011", "Crossroads", "Old Gas Station"]),
    MapInfo("m_woods", "Woods", "woods", "Woods", None, [], ["Outskirts", "UN Roadblock"]),
    MapInfo("m_factory", "Factory", "factory", "factory4_day", None, [], ["Gate 3", "Cellars"]),
    MapInfo("m_shoreline", "Shoreline", "shoreline", "Shoreline", None, [], ["Tunnel", "Road to Customs"]),
    MapInfo("m_interchange", "Interchange", "interchange", "Interchange", None, [Lock(R["kiba"])], ["Emercom", "Railway"]),
    MapInfo("m_reserve", "Reserve", "reserve", "RezervBase", None, [], ["Bunker Hermetic Door"]),
    MapInfo("m_gz", "Ground Zero", "ground-zero", "Sandbox", None, [], ["Emercom Checkpoint"]),
]


def build() -> Snapshot:
    return Snapshot(
        fetched="2026-12-12T00:00:00+00:00",
        flea_min_level=15,
        tasks=TASKS,
        items=list(I.values()),
        maps=MAPS,
        traders=["prapor", "therapist", "fence", "skier", "peacekeeper", "mechanic", "ragman", "jaeger", "ref", "lightkeeper"],
    )


if __name__ == "__main__":
    out = Path(__file__).with_name("snapshot.json")
    save_snapshot(build(), out)
    print(f"wrote {out}")
