from pathlib import Path

import httpx

from tarkov_helper.data import wiki

FX = Path(__file__).parent / "fixtures"
DEBUT = (FX / "wiki_debut.txt").read_text(encoding="utf-8")
CHECKING = (FX / "wiki_checking.txt").read_text(encoding="utf-8")


def test_parse_debut():
    info = wiki.parse_wikitext("t1", "Debut", DEBUT)
    assert info.task_id == "t1" and info.title == "Debut"
    assert info.url.endswith("/wiki/Debut")
    assert info.objectives_text == "* Eliminate 5 Scavs on Woods, Ground Zero, Interchange, or Customs"
    assert info.guide.splitlines()[0].startswith("In this quest you have to kill 5 Scavs on Woods")
    assert "Patch note" not in info.guide and "<ref" not in info.guide
    assert "* Use any weapon, e.g. the Mosin rifle." in info.guide
    assert "Navbox" not in info.guide and "Category" not in info.guide and "cs:" not in info.guide
    assert "'''" not in info.guide and "{{" not in info.guide


def test_clean_text():
    s = "[[A|b]] [[C]] <font color=\"green\">'''+0.1'''</font> {{x|{{y}}}}z ''i'' [https://e.x link]"
    assert wiki.clean_text(s) == "b C +0.1 z i link"


def test_missing_sections():
    info = wiki.parse_wikitext("t", "X", "just text")
    assert info.guide == "" and info.objectives_text == ""


def test_fetch_wiki_follows_redirect_title():
    def handler(req: httpx.Request):
        assert req.url.params["redirects"] == "1" and req.url.params["action"] == "parse"
        assert "tarkov-quest-helper" in req.headers["user-agent"]
        return httpx.Response(200, json={"parse": {"title": "Debut", "wikitext": {"*": DEBUT}}})

    c = httpx.Client(transport=httpx.MockTransport(handler))
    info = wiki.fetch_wiki("t1", "debut", client=c, throttle=False)
    assert info.title == "Debut" and "Scavs" in info.objectives_text


def test_parse_infobox_and_quest_page():
    fields = wiki.parse_infobox(DEBUT)
    assert fields["given by"] == "[[Prapor]]" and fields["ll requirement"] == "1"
    task, prev, leads = wiki.parse_quest_page("Debut", DEBUT)
    assert task.id == "wiki:debut" and task.trader == "prapor" and task.map is None
    assert task.trader_reqs[0].value == 1
    assert leads == ["checking"] and prev == []
    o = task.objectives[0]
    assert o.type == "shoot" and o.count == 5 and o.target == "Scavs"
    assert set(o.maps) == {"woods", "ground-zero", "interchange", "customs"}


def test_objective_type_guessing():
    task, prev, _ = wiki.parse_quest_page("Checking", CHECKING)
    assert prev == [[("debut", "complete")]] and task.map == "customs" and task.trader_reqs[0].value == 2
    types = [(o.type, o.count, o.found_in_raid) for o in task.objectives]
    assert types == [
        ("findItem", 1, False),
        ("giveItem", 2, True),
        ("mark", 1, False),
        ("plantItem", 1, False),
        ("extract", 1, False),
    ]
    assert wiki.guess_objective("Obtain the Folder", [])["type"] == "findQuestItem"
    assert wiki.guess_objective("Locate the bunker", ["customs"])["type"] == "visit"


PUNISHER = (FX / "wiki_punisher.txt").read_text(encoding="utf-8")
COLLECTOR = (FX / "wiki_collector.txt").read_text(encoding="utf-8")


def test_previous_alternatives_and_factions():
    assert wiki.parse_previous("[[A]]<br/>or<br/>[[B]]") == [[("a", "complete"), ("b", "complete")]]
    assert wiki.parse_previous("[[A]]<br/>[[B]]") == [[("a", "complete")], [("b", "complete")]]
    assert wiki.parse_previous("BEAR: Accept [[A]]<br/>USEC: Accept [[B]]") == [[("a", "active"), ("b", "active")]]
    assert wiki.parse_previous("Fail [[A]]<br/>[[C]]") == [[("a", "failed")], [("c", "complete")]]
    assert wiki.parse_previous("[[X#Requirements|See requirements]]") == []


def test_punisher_objective_types_and_maps():
    task, groups, _ = wiki.parse_quest_page("The Punisher - Part 1", PUNISHER)
    assert task.kappa_required and groups == [[("debut", "complete"), ("luxurious-life", "complete")]]
    shoot, visit, ll, lvl = task.objectives
    assert (shoot.type, shoot.count, shoot.target, shoot.maps) == ("shoot", 25, "Scavs", ["customs"])
    assert visit.type == "visit" and visit.maps == ["customs"]  # item link "Factory exit key" is not a map
    assert ll.type == "traderLevel" and ll.count == 3 and ll.maps == []
    assert lvl.type == "playerLevel" and lvl.count == 20 and lvl.maps == []


def test_collector_requirements_and_types():
    task, groups, _ = wiki.parse_quest_page("Collector", COLLECTOR)
    assert task.min_level == 40
    assert {(r.trader, r.value) for r in task.trader_reqs} == {("prapor", 4), ("therapist", 4), ("btr-driver", 4)}
    assert groups == [[("debut", "complete")], [("luxurious-life", "complete")]]
    give, shoot, transit, sell = task.objectives
    assert (give.type, give.found_in_raid, give.maps) == ("giveItem", True, [])
    assert (shoot.type, shoot.count, shoot.target, shoot.maps) == ("shoot", 5, "Any", [])
    assert transit.type == "visit" and transit.maps == ["woods", "customs"]
    assert sell.type == "sellItem" and sell.maps == []


def test_link_quests_levels_and_alternatives():
    parsed = [wiki.parse_quest_page(t, w) for t, w in (("Debut", DEBUT), ("The Punisher - Part 1", PUNISHER),
                                                       ("Collector", COLLECTOR))]
    tasks = {t.name: t for t in wiki.link_quests(parsed)}
    # "Debut or Luxurious Life": Luxurious Life is unknown, so Debut is picked
    assert [p.task_id for p in tasks["The Punisher - Part 1"].prereqs] == ["wiki:debut"]
    assert tasks["The Punisher - Part 1"].min_level == 15   # LL2 estimate
    assert tasks["Collector"].min_level == 40 and tasks["Debut"].min_level == 1


OVERVIEW = (FX / "wiki_quests_overview.txt").read_text(encoding="utf-8")
COLLECTOR_FULL = (FX / "wiki_collector_full.txt").read_text(encoding="utf-8")
BGCHECK = (FX / "wiki_background_check.txt").read_text(encoding="utf-8")


def test_quests_overview_rows():
    rows = wiki.parse_quests_overview(OVERVIEW)
    assert [(r.name, r.trader, r.order) for r in rows] == [
        ("Debut", "prapor", 0), ("Luxurious Life", "prapor", 1), ("Background Check", "prapor", 2),
        ("Shooting Cans", "prapor", 3), ("Collector", "fence", 4), ("Chemical - Part 3", "fence", 5),
        ("Gladiator Life - Part 1", "ref", 6)]
    assert "Eliminate 5" in rows[0].objectives and "Not a quest" not in OVERVIEW.split("==Operational")[0]


def test_item_link_extraction():
    task, _, _ = wiki.parse_quest_page("Background Check", BGCHECK, trader="prapor")
    watch, key, hand, mark, plant, folder, fir, use_key = task.objectives
    assert watch.quest_item.id == "wiki-item:bronze-pocket-watch-on-a-chain" and watch.maps == ["customs"]
    assert key.optional and key.required_keys[0][0].id == "wiki-item:machinery-key"
    assert hand.type == "giveItem" and hand.items[0].name == "Bronze pocket watch on a chain"
    assert mark.marker_item.name == "MS2000 Marker"
    assert plant.type == "plantItem" and plant.items[0].id == "wiki-item:wi-fi-camera"
    assert folder.quest_item.name == "Secure Folder 0022"
    assert fir.count == 3 and fir.found_in_raid and fir.items[0].name == "Salewa first aid kit"
    assert use_key.required_keys == [[wiki.wiki_item_ref("Dorm room 114 key")]]


def _mock_wiki(pages: dict[str, str]):
    def handler(req: httpx.Request):
        q = req.url.params
        if q["action"] == "parse":
            return httpx.Response(200, json={"parse": {"title": "Quests", "wikitext": {"*": OVERVIEW}}})
        titles = q["titles"].split("|")
        out = [{"title": t, "revisions": [{"slots": {"main": {"content": pages[t]}}}]} if t in pages
               else {"title": t, "missing": True} for t in titles]
        return httpx.Response(200, json={"query": {"pages": out}})
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_wiki_quests_graph_kappa_and_fallback_rows():
    pages = {"Collector": COLLECTOR_FULL, "Debut": DEBUT, "Background Check": BGCHECK}
    tasks, infos = wiki.wiki_quests(client=_mock_wiki(pages), throttle=False)
    by = {t.name: t for t in tasks}
    assert [t.name for t in tasks] == ["Debut", "Luxurious Life", "Background Check", "Shooting Cans",
                                       "Collector", "Chemical - Part 3"]  # Ref/Arena dropped, order kept
    assert wiki.wiki_quest_list(client=_mock_wiki(pages), throttle=False)[0] == ("Debut", "prapor", 0)
    col = by["Collector"]
    assert col.min_level == 40 and col.trader == "fence"
    assert {p.task_id for p in col.prereqs} == {"wiki:chemical-part-3", "wiki:debut"}
    assert by["Debut"].kappa_required and by["Chemical - Part 3"].kappa_required and col.kappa_required
    assert not by["Luxurious Life"].kappa_required and not any(t.lightkeeper_required for t in tasks)
    # page missing -> built from the overview row (objective bullets, no guide)
    lux = by["Luxurious Life"]
    assert lux.id not in infos and [o.type for o in lux.objectives] == ["visit", "findQuestItem", "giveItem"]
    assert lux.objectives[2].items[0].name == "Bottle of Le Jean wine"
    assert "Collect things." in infos["wiki:collector"].guide
