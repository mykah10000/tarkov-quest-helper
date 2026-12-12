"""Hand-built planner outputs for UI tests (no real planner needed)."""
from __future__ import annotations

from tarkov_helper.data.db import Database
from tarkov_helper.config import Settings
from tarkov_helper.models import (
    BringItem, FirLine, ItemRef, RaidPlan, RaidStep, ShoppingLine, Snapshot,
)


def fake_plan_route(snapshot, profile, progress, n_raids=10, wiki=None):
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
