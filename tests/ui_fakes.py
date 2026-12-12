"""Hand-built planner outputs for UI tests (no real planner needed)."""
from __future__ import annotations

from tarkov_helper.data.db import Database
from tarkov_helper.config import Settings
from tarkov_helper.models import (
    BringItem, FirLine, ItemRef, RaidPlan, RaidStep, ShoppingLine, Snapshot,
)


def fake_plan_route(snapshot, profile, progress, n_raids=10, wiki=None, **_kw):
    done = progress.objectives_done
    r1 = RaidPlan(
        index=1, map="customs", map_name="Customs", task_ids=["t_debut", "t_checking"],
        bring=[BringItem(ItemRef("i_dorm220", "Dorm room 220 key"), 1, "key", ["t_checking"]),
               BringItem(ItemRef("i_x", "MS2000 Marker"), 2, "marker")],
        steps=[
            RaidStep("objective", "Kill 5 Scavs", "t_debut", "t_debut_o1", "Debut", tip="Any weapon works",
                     done="t_debut_o1" in done),
            RaidStep("objective", "Find the data", "t_checking", "t_checking_o1", "Checking",
                     done="t_checking_o1" in done),
            RaidStep("extract", "Extract at ZB-1011"),
            RaidStep("turnin", "Hand in 2 Salewa"),
            RaidStep("note", "Watch out for Reshala", ),
        ],
        notes=["WARNING: boss spawns"])
    r2 = RaidPlan(index=2, map="woods", map_name="Woods", task_ids=["t_picnic"],
                  steps=[RaidStep("objective", "Mark the sawmill", "t_picnic", "t_picnic_o1", "Shootout Picnic"),
                         RaidStep("extract", "Extract at Outskirts")])
    return [r1, r2][:n_raids]


def fake_build_fir(snapshot, profile, progress, route=None, include_non_fir=True):
    have = progress.item_have.get("i_salewa", 0)
    return [FirLine(ItemRef("i_salewa", "Salewa FAK"), 3, have, True, ["t_shortage"], ["Shortage"], "available", 1),
            FirLine(ItemRef("i_bolts", "Bolts"), 2, 2, False, ["t_dftp"], ["Delivery from the Past"], "done")]


def fake_build_shopping(snapshot, profile, progress, route, fir_lines, horizon=5):
    return [ShoppingLine(ItemRef("i_dorm220", "Dorm room 220 key"), 1, "buy_now", 300_000, 300_000,
                         "flea-market", 300_000, None, "", 1, 1, "key for Checking"),
            ShoppingLine(ItemRef("i_salewa", "Salewa FAK"), 3, "find_in_raid", reason="FIR")]


def make_state(snapshot: Snapshot, **kw):
    from tarkov_helper.ui.state import AppState
    db = Database(":memory:")
    db.save_snapshot(snapshot)
    st = AppState(db, kw.pop("settings", Settings()),
                  plan_route=kw.pop("plan_route", fake_plan_route),
                  build_fir=kw.pop("build_fir", fake_build_fir),
                  build_shopping=kw.pop("build_shopping", fake_build_shopping), **kw)
    st.load()
    return st


# --------------------------------------------------------------------------- #
# Fake media store (same surface as tarkov_helper.data.media.MediaStore)
# --------------------------------------------------------------------------- #
class FakeMediaStore:
    """Returns canned guides/maps backed by tiny generated PNGs. Records calls and their threads."""

    def __init__(self, root, no_guide=("t_none",), failing=("t_boom",)):
        import threading
        from pathlib import Path
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.no_guide = set(no_guide)
        self.failing = set(failing)
        self.calls: list[tuple] = []
        self.threads: set = set()
        self.main_thread = threading.main_thread()
        self.prefetched: list[tuple] = []
        self._png_cache: dict[str, object] = {}

    def _note(self, *call):
        import threading
        self.calls.append(call)
        self.threads.add(threading.current_thread())

    def _png(self, name: str, w: int, h: int, color: str):
        from PySide6.QtGui import QColor, QImage
        p = self.root / name
        if not p.exists():
            img = QImage(w, h, QImage.Format.Format_RGB32)
            img.fill(QColor(color))
            assert img.save(str(p))
        return p

    def guide(self, task_id, title, refresh=False):
        from tarkov_helper.data.media import GuideBlock, QuestGuide
        self._note("guide", task_id)
        if task_id in self.failing:
            raise RuntimeError("network down")
        if task_id in self.no_guide:
            return None
        return QuestGuide(task_id, title, f"https://wiki.test/{title.replace(' ', '_')}", [
            GuideBlock("heading", f"Guide for {title}"),
            GuideBlock("text", "Go to the truck by the dorms and look inside."),
            GuideBlock("bullet", "Bring a flashlight."),
            GuideBlock("image", "truck", f"https://img.test/{task_id}_big.png", "The truck"),
            GuideBlock("image", "dorm", f"https://img.test/{task_id}_small.png", ""),
        ], "2026-01-01T00:00:00")

    def image_path(self, url):
        self._note("image_path", url)
        if url.endswith("_big.png"):
            return self._png(f"{abs(hash(url))}.png", 1200, 600, "#336699")
        return self._png(f"{abs(hash(url))}.png", 200, 100, "#993366")

    def item_images(self, names, size=128):
        self._note("item_images", tuple(names))
        return {n: self._png(f"item_{abs(hash(n))}.png", 64, 64, "#88aa44") for n in names if n != "No Picture"}

    def map_data(self, map_name, refresh=False):
        from tarkov_helper.data.media import MapData, MapMarker
        self._note("map_data", map_name)
        if map_name == "unknown":
            return None
        return MapData(map_name, map_name.title(), "https://img.test/map.png", 800, 600, [
            MapMarker(100, 100, "PMC", "extract", "ZB-1011", "Extract"),
            MapMarker(700, 120, "Locked", "locked", "Dorm room 220", "Locked door, needs key"),
            MapMarker(400, 300, "Key Spawn", "key", "Key spawn", "Dorm room 303 key may spawn here"),
            MapMarker(120, 500, "Spawn", "spawn", "PMC spawn", ""),
            MapMarker(650, 480, "Cache", "loot", "Stash", "Tarcone Directorate crate"),
            MapMarker(300, 520, "Other", "other", "Truck by the dorms", "Quest item location"),
        ])

    def map_image_path(self, map_name):
        self._note("map_image_path", map_name)
        return self._png("map.png", 800, 600, "#223322")

    def prefetch(self, quests, maps):
        self._note("prefetch")
        self.prefetched.append((list(quests), list(maps)))
        return len(quests) + len(maps)


# --------------------------------------------------------------------------- #
# Realistic data for card/screenshot tests: 8+ quests, long names, 3 raids
# --------------------------------------------------------------------------- #
def rich_state(**kw):
    """(state, task ids) with 3 raids (Woods/Interchange/Customs), mixed accepted/new quests."""
    from tarkov_helper.models import MapInfo, Objective, Progress, Task
    maps = [MapInfo(f"m_{n}", n.title(), n) for n in ("woods", "interchange", "customs", "shoreline")]

    def obj(tid, n, desc, maps_=(), typ="shoot", count=1, zones=(), keys=()):
        return Objective(f"{tid}_o{n}", tid, typ, desc, list(maps_), count=count, zones=list(zones),
                         required_keys=[[ItemRef(k, k.replace("k_", "").title() + " key")] for k in keys])

    long = "Test Drive - Part 1: Fuel the Experimental Machine With the Meticulously Gathered Alloy Components"
    tasks = [
        Task("q_picnic", "Shootout Picnic", "shootout picnic", "prapor", "woods", objectives=[
            obj("q_picnic", 1, "Eliminate Scavs on Woods", ["woods"], count=4),
            obj("q_picnic", 2, "Locate the sawmill foreman's hidden stash", ["woods"], "visit", zones=["Sawmill, behind the old shed"])]),
        Task("q_long", long, "long", "mechanic", "woods", objectives=[
            obj("q_long", 1, "Stash 3 Gas analyzers inside the old UAZ at the Woods checkpoint", ["woods"], "plant", 3,
                zones=["UAZ at the checkpoint"])]),
        Task("q_hunt", "The Huntsman Path - Secured Perimeter", "hunt", "jaeger", "woods", objectives=[
            obj("q_hunt", 1, "Mark the shed by the lake with an MS2000 Marker", ["woods"], "mark", zones=["Lake shed"], keys=["k_lake"])]),
        Task("q_new", "Gunsmith - Part 1", "gs1", "skier", "woods", objectives=[
            obj("q_new", 1, "Eliminate Scavs from 100 meters on Woods", ["woods"], count=5)]),
        Task("q_exh", "Exhaust Control Procedures", "exh", "ragman", "interchange", objectives=[
            obj("q_exh", 1, "Find the stolen cargo in a Kiba Arms outlet", ["interchange"], "findItem"),
            obj("q_exh", 2, "Hand over the found items", ["interchange"], "giveItem")]),
        Task("q_kiba", "Kiba Arms Outlet Infiltration and Liquidation", "kiba", "mechanic", "interchange", objectives=[
            obj("q_kiba", 1, "Locate the Goshan cash register", ["interchange"], "visit", zones=["Goshan"]),
            obj("q_kiba", 2, "Eliminate PMC operatives on Interchange", ["interchange"], count=3)]),
        Task("q_sani", "Sanitary Standards - Part 2", "sani", "therapist", "interchange", objectives=[
            obj("q_sani", 1, "Locate the pharmacy in Goshan", ["interchange"], "visit")]),
        Task("q_chk", "Checking", "chk", "prapor", "customs", objectives=[
            obj("q_chk", 1, "Find the data in dorm room 220", ["customs"], "findItem", keys=["k_dorm220"])]),
        Task("q_psc", "Punishment - Part 1", "psc", "peacekeeper", "customs", objectives=[
            obj("q_psc", 1, "Eliminate Scavs on Customs", ["customs"], count=7)]),
        Task("q_any", "Loyalty Buyout", "loy", "therapist", None, objectives=[
            obj("q_any", 1, "Hand over 4 Salewa FAK", [], "giveItem", 4)]),
        Task("q_done", "Debut", "debut", "prapor", None, objectives=[obj("q_done", 1, "Kill scavs", [], count=5)]),
    ]
    snap = Snapshot(tasks=tasks, maps=maps, traders=["prapor", "therapist", "skier", "peacekeeper", "mechanic",
                                                      "ragman", "jaeger"])

    def step(tid, n, text, zone="", tip=""):
        t = next(x for x in tasks if x.id == tid)
        return RaidStep("objective", text, tid, f"{tid}_o{n}", t.name, zone, tip=tip)

    def plan(snapshot, profile, progress, *_a, **_k):
        r1 = RaidPlan(1, "woods", "Woods", task_ids=["q_picnic", "q_long", "q_hunt", "q_new"], bring=[
            BringItem(ItemRef("k_lake", "Lake shed key"), 1, "key", ["q_hunt"], owned=False),
            BringItem(ItemRef("k_x", "ZB-014 key"), 1, "key", ["q_new"], owned=True),
            BringItem(ItemRef("m", "MS2000 Marker"), 1, "marker", ["q_hunt"]),
            BringItem(ItemRef("g", "Gas analyzer"), 3, "plant", ["q_long"])],
            steps=[step("q_picnic", 1, "Eliminate Scavs on Woods", tip="Sawmill and the lake are the busiest Scav spots."),
                   step("q_picnic", 2, "Locate the sawmill foreman's hidden stash", "Sawmill, behind the old shed"),
                   step("q_long", 1, "Stash 3 Gas analyzers inside the old UAZ at the Woods checkpoint", "UAZ at the checkpoint",
                        tip="The UAZ is the green one next to the checkpoint barrier."),
                   step("q_hunt", 1, "Mark the shed by the lake with an MS2000 Marker", "Lake shed"),
                   step("q_new", 1, "Eliminate Scavs from 100 meters on Woods"),
                   RaidStep("extract", "Extract at Outskirts or Scav Checkpoint"),
                   RaidStep("turnin", "Hand in", "q_exh", None, "Exhaust Control Procedures"),
                   RaidStep("turnin", "Hand in", "q_chk", None, "Checking"),
                   RaidStep("turnin", "Hand in", "q_sani", None, "Sanitary Standards - Part 2"),
                   RaidStep("collect", "3x Salewa FAK (FIR)"), RaidStep("collect", "2x Bolts (FIR)")],
            notes=["NOTE: New quests (unlocked by earlier turn-ins; accept them first): Skier: Gunsmith - Part 1",
                   "WARNING: Shturman spawns near the sawmill"])
        r2 = RaidPlan(2, "interchange", "Interchange", task_ids=["q_exh", "q_kiba", "q_sani"], steps=[
            step("q_exh", 1, "Find the stolen cargo in a Kiba Arms outlet"),
            step("q_exh", 2, "Hand over the found items"),
            step("q_kiba", 1, "Locate the Goshan cash register", "Goshan"),
            step("q_kiba", 2, "Eliminate PMC operatives on Interchange"),
            step("q_sani", 1, "Locate the pharmacy in Goshan"),
            RaidStep("extract", "Extract at Emercom")])
        r3 = RaidPlan(3, "customs", "Customs", task_ids=["q_chk", "q_psc"], bring=[
            BringItem(ItemRef("k_dorm220", "Dorm room 220 key"), 1, "key", ["q_chk"], owned=False)], steps=[
            step("q_chk", 1, "Find the data in dorm room 220"),
            step("q_psc", 1, "Eliminate Scavs on Customs"),
            RaidStep("extract", "Extract at ZB-1011")])
        return [r1, r2, r3]

    st = make_state(snap, plan_route=plan, **kw)
    p = st.progress
    p.started |= {"q_picnic", "q_long", "q_hunt", "q_exh", "q_kiba", "q_chk", "q_psc", "q_any"}
    p.completed.add("q_done")
    p.objective_counts["q_picnic_o1"] = 2
    p.objective_counts["q_psc_o1"] = 3
    p.objectives_done.add("q_exh_o1")
    st.db.save_progress(p)
    st.replan()
    return st
