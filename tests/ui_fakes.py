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
