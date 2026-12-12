"""Wiki quests get their game ids from tarkov.dev's static JSON mirror (no network: mocked)."""
from __future__ import annotations

import httpx

from tarkov_helper.data import sync as S
from tarkov_helper.data.api import TarkovDevClient
from tarkov_helper.data.db import Database
from tarkov_helper.data.wiki import _maps_in
from tarkov_helper.models import Objective, Progress, Task, TaskRequirement

GAME_DEBUT = "5936d90786f7742b1420ba5b"
GAME_CHILD = "5936da9e86f7742d65037edf"


def _handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if url.endswith("/regular/tasks"):
        return httpx.Response(200, json={"data": {"tasks": {
            GAME_DEBUT: {"id": GAME_DEBUT, "name": f"{GAME_DEBUT} name", "normalizedName": "debut",
                         "minPlayerLevel": 1, "kappaRequired": True, "wikiLink": "https://x/wiki/Debut"},
            GAME_CHILD: {"id": GAME_CHILD, "name": f"{GAME_CHILD} name", "normalizedName": "checking",
                         "minPlayerLevel": 2},
        }}})
    if url.endswith("/regular/tasks_en"):
        return httpx.Response(200, json={"data": {f"{GAME_DEBUT} name": "Debut", f"{GAME_CHILD} name": "Checking"}})
    return httpx.Response(503, json={"errors": ["GraphQL server unavailable"]})


def _client():
    return TarkovDevClient(transport=httpx.MockTransport(_handler), retries=1, sleep=lambda s: None)


def test_fetch_static_tasks():
    tasks = {t.name: t for t in _client().fetch_static_tasks()}
    assert tasks["Debut"].id == GAME_DEBUT and tasks["Debut"].kappa_required
    assert tasks["Checking"].min_level == 2


def test_cached_wiki_ids_get_game_ids_and_progress_matches():
    db = Database(":memory:")
    debut = Task(id="wiki:debut", name="Debut", normalized_name="debut", trader="prapor", map="customs")
    debut.objectives = [Objective(id="wiki:debut:0", task_id="wiki:debut", type="shoot", description="Kill",
                                  maps=["customs"], count=5)]
    child = Task(id="wiki:checking", name="Checking", normalized_name="checking", trader="prapor",
                 prereqs=[TaskRequirement("wiki:debut")])
    db.save_tasks([debut, child])
    # progress written by the log watcher uses game ids; one old wiki-id entry is remapped
    db.save_progress(Progress(started={GAME_CHILD}, objective_counts={"wiki:debut:0": 3}))
    res = S.SyncResult(ok=True)
    S._attach_game_ids(db, res, client=_client())
    tasks = {t.name: t for t in db.load_tasks()}
    assert tasks["Debut"].id == GAME_DEBUT and tasks["Checking"].id == GAME_CHILD
    assert tasks["Checking"].prereqs[0].task_id == GAME_DEBUT
    assert tasks["Debut"].objectives[0].id == f"{GAME_DEBUT}:0"
    prog = db.load_progress()
    assert GAME_CHILD in prog.started and prog.objective_counts == {f"{GAME_DEBUT}:0": 3}
    assert any("game ids" in m for m in res.messages)
    # second call: nothing left on wiki ids -> no work, no error
    S._attach_game_ids(db, S.SyncResult(ok=True), client=_client())


def test_transit_map_is_not_the_objective_map():
    assert _maps_in("Plant the camera at the [[Woods]] transit on [[Lighthouse]]") == ["lighthouse"]
    assert _maps_in("Eliminate Scavs on [[Customs]] or [[Woods]]") == ["customs", "woods"]
    assert _maps_in("Use the [[Woods]] transit") == ["woods"]
