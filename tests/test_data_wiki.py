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
    assert prev == ["debut"] and task.map == "customs" and task.trader_reqs[0].value == 2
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


def test_wiki_fallback_tasks_links_graph():
    def page(i, title, text):
        return {"pageid": i, "title": title, "revisions": [{"slots": {"main": {"content": text}}}]}

    calls = []

    def handler(req: httpx.Request):
        calls.append(dict(req.url.params))
        if "gcmcontinue" not in req.url.params:
            return httpx.Response(200, json={"continue": {"gcmcontinue": "x", "continue": "gcmcontinue||"},
                                             "query": {"pages": [page(1, "Debut", DEBUT)]}})
        return httpx.Response(200, json={"query": {"pages": [page(2, "Checking", CHECKING), page(3, "Quests", "no infobox")]}})

    c = httpx.Client(transport=httpx.MockTransport(handler))
    tasks = {t.id: t for t in wiki.wiki_fallback_tasks(client=c, throttle=False)}
    assert set(tasks) == {"wiki:debut", "wiki:checking"} and len(calls) == 2
    assert [r.task_id for r in tasks["wiki:checking"].prereqs] == ["wiki:debut"]
    assert tasks["wiki:debut"].prereqs == []
