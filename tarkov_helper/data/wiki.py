"""Fandom wiki (MediaWiki api.php) fetch + wikitext parsing. Owner: data worker.

Two jobs:

* ``fetch_wiki`` / ``parse_wikitext``: per-task guide + objectives text for the UI tips.
* ``wiki_fallback_tasks``: a *rough* quest graph built from the wiki's quest pages for
  when tarkov.dev is down and there is no cache. Its ids are ``"wiki:<normalized-name>"``.
  The game logs use BSG task ids (the same ones tarkov.dev exposes), so log-based
  progress tracking can NOT match these fallback ids; the fallback only supports
  manual progress marking and rough routing until a real sync succeeds.
"""
from __future__ import annotations

import html
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import httpx

from tarkov_helper.models import (
    Objective, Task, TaskRequirement, TraderRequirement, WikiInfo,
)

API = "https://escapefromtarkov.fandom.com/api.php"
WIKI_PAGE_URL = "https://escapefromtarkov.fandom.com/wiki/"
USER_AGENT = "tarkov-quest-helper/0.1 (personal companion app)"
MIN_INTERVAL = 1.0  # seconds between requests when fetching many pages

_last_request = 0.0


def _throttle(min_interval: float = MIN_INTERVAL) -> None:
    global _last_request
    wait = _last_request + min_interval - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_request = time.monotonic()


def _get(params: dict[str, Any], client: httpx.Client | None = None, throttle: bool = True) -> dict:
    if throttle:
        _throttle()
    own = client is None
    c = client or httpx.Client(timeout=30.0, headers={"User-Agent": USER_AGENT})
    try:
        resp = c.get(API, params=params, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        return resp.json()
    finally:
        if own:
            c.close()


# --------------------------------------------------------------------------- #
# Wikitext cleaning
# --------------------------------------------------------------------------- #
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_REF = re.compile(r"<ref\b[^>]*?/>|<ref\b[^>]*>.*?</ref>", re.S | re.I)
_TAG = re.compile(r"</?[a-zA-Z][^>]*>")
_TEMPLATE_INNER = re.compile(r"\{\{[^{}]*\}\}")
_FILE_LINK = re.compile(r"\[\[(?:File|Image|Category):[^\]]*\]\]", re.I)
_LINK = re.compile(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]")
_EXT_LINK = re.compile(r"\[(?:https?:)?//\S+\s+([^\]]+)\]")
_BARE_EXT = re.compile(r"\[(?:https?:)?//\S+\]")


def _strip_templates(s: str) -> str:
    prev = None
    while prev != s:
        prev = s
        s = _TEMPLATE_INNER.sub("", s)
    return s.replace("{{", "").replace("}}", "")


def _link_sub(m: re.Match) -> str:
    target, text = m.group(1), m.group(2)
    if text is not None and text.strip():
        return text
    target = target.split("#")[-1] if target.startswith("#") else target
    return target.lstrip(":")


def clean_text(s: str) -> str:
    """Wikitext fragment -> plain text (links resolved, templates/tags/quotes stripped)."""
    s = _COMMENT.sub("", s)
    s = _REF.sub("", s)
    s = _strip_templates(s)
    s = _FILE_LINK.sub("", s)
    s = _LINK.sub(_link_sub, s)
    s = _EXT_LINK.sub(r"\1", s)
    s = _BARE_EXT.sub("", s)
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = _TAG.sub("", s)
    s = s.replace("'''", "").replace("''", "")
    s = html.unescape(s)
    return s


def clean_block(text: str) -> str:
    """Clean a multi-line section; keeps bullet lines, drops blanks/headings noise."""
    text = _COMMENT.sub("", text)
    text = _REF.sub("", text)
    text = _strip_templates(text)  # multi-line templates (e.g. {{quote|...}}) go away whole
    out: list[str] = []
    for raw in text.splitlines():
        line = clean_text(raw).strip()
        if not line:
            continue
        m = re.match(r"^(\*+|#+|:+)\s*(.*)$", raw.strip())
        if m:
            body = clean_text(m.group(2)).strip()
            if not body:
                continue
            marker = m.group(1)
            if marker[0] == ":":
                out.append(body)
            else:
                line = f"{marker} {body}"
                out.append(line)
            continue
        if re.match(r"^=+.*=+$", line):  # sub-heading: keep its title text
            line = line.strip("= ").strip()
            if not line:
                continue
        out.append(line)
    return "\n".join(out)


_HEADING = re.compile(r"^(={2,6})\s*(.*?)\s*\1\s*$", re.M)


def split_sections(wikitext: str) -> dict[str, str]:
    """Level-2 sections: name(lowercased) -> raw wikitext (includes sub-sections)."""
    heads = [(m.start(), m.end(), len(m.group(1)), m.group(2).strip().lower()) for m in _HEADING.finditer(wikitext)]
    sections: dict[str, str] = {}
    for i, (_, end, level, name) in enumerate(heads):
        if level != 2:
            continue
        stop = len(wikitext)
        for nstart, _, nlevel, _ in heads[i + 1:]:
            if nlevel <= 2:
                stop = nstart
                break
        sections.setdefault(name, wikitext[end:stop])
    return sections


def parse_wikitext(task_id: str, title: str, wikitext: str) -> WikiInfo:
    secs = split_sections(wikitext)
    # trailing navbox/category lines belong to the last section; drop them
    def prep(name: str) -> str:
        raw = secs.get(name, "")
        raw = re.sub(r"\[\[(?:Category|[a-z]{2,3}(?:-[a-z]+)?):[^\]]*\]\]", "", raw, flags=re.I)
        return clean_block(raw)
    return WikiInfo(
        task_id=task_id,
        title=title,
        guide=prep("guide"),
        objectives_text=prep("objectives"),
        url=WIKI_PAGE_URL + quote(title.replace(" ", "_"), safe="_()!,'.-"),
        fetched=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )


def fetch_wiki(task_id: str, page_title: str, client: httpx.Client | None = None,
               throttle: bool = True) -> WikiInfo:
    data = _get({"action": "parse", "page": page_title, "prop": "wikitext",
                 "format": "json", "redirects": 1}, client, throttle)
    if "error" in data or "parse" not in data:
        raise LookupError(f"wiki page not found: {page_title!r}")
    parse = data["parse"]
    wt = parse["wikitext"]["*"] if isinstance(parse["wikitext"], dict) else parse["wikitext"]
    return parse_wikitext(task_id, parse.get("title", page_title), wt)


# --------------------------------------------------------------------------- #
# Fallback quest graph from the wiki
# --------------------------------------------------------------------------- #
# Map display names (as written on the wiki) -> tarkov.dev normalizedName. Matching is
# case-sensitive on purpose ("Reserve"/"Factory" also occur in item names in lowercase).
MAP_NAMES = {
    "Customs": "customs", "Woods": "woods", "Factory": "factory", "Shoreline": "shoreline",
    "Interchange": "interchange", "Reserve": "reserve", "Lighthouse": "lighthouse",
    "Streets of Tarkov": "streets-of-tarkov", "Ground Zero": "ground-zero",
    "The Lab": "the-lab", "Labs": "the-lab", "Labyrinth": "the-labyrinth",
    "The Labyrinth": "the-labyrinth", "Terminal": "terminal",
    # "Icebreaker" is a ship raid location introduced after 1.0; tarkov.dev's id for it is
    # unverified, "icebreaker" is our best guess.
    "Icebreaker": "icebreaker",
}
_MAP_RE = re.compile(r"\b(" + "|".join(sorted(map(re.escape, MAP_NAMES), key=len, reverse=True)) + r")\b")

# trader normalizedName -> estimated player level needed for a given loyalty level
LL_LEVEL = {1: 1, 2: 15, 3: 26, 4: 36}

# Wiki categories that mark non-permanent quests.
EXCLUDED_CATEGORIES = {"Historical content", "Event content", "Community Goal Quests"}
# Arena quests (given by "Ref") and test pages are not PvP quests.
PVP_TRADERS = {"prapor", "therapist", "skier", "peacekeeper", "mechanic", "ragman", "jaeger",
               "fence", "lightkeeper", "btr-driver"}


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _links(raw: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r"\[\[([^\]|#]*)", raw) if m.group(1).strip()]


def _maps_in(raw: str) -> list[str]:
    """Maps explicitly named in wikitext. Links to non-map pages (items...) are ignored."""
    def keep(m: re.Match) -> str:
        target = m.group(1).strip()
        return target if target in MAP_NAMES else ""
    s = _COMMENT.sub("", raw)
    s = _FILE_LINK.sub("", s)
    s = re.sub(r"\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]", keep, s)
    s = _strip_templates(s)
    out: list[str] = []
    for m in _MAP_RE.finditer(_TAG.sub("", s)):
        n = MAP_NAMES[m.group(1)]
        if n not in out:
            out.append(n)
    return out


def parse_infobox(wikitext: str) -> dict[str, str]:
    """Raw ``{{Infobox quest ...}}`` fields (key lowercased)."""
    m = re.search(r"\{\{\s*Infobox quest", wikitext, re.I)
    if not m:
        return {}
    depth, i = 0, m.start()
    end = len(wikitext)
    while i < len(wikitext):
        if wikitext.startswith("{{", i):
            depth += 1
            i += 2
        elif wikitext.startswith("}}", i):
            depth -= 1
            i += 2
            if depth == 0:
                end = i
                break
        else:
            i += 1
    body = wikitext[m.end():end - 2]
    fields: dict[str, str] = {}
    for part in re.split(r"\n\s*\|", "\n" + body):
        if "=" in part:
            k, v = part.split("=", 1)
            fields[k.strip().lower()] = v.strip()
    return fields


def _names_list(raw: str) -> list[str]:
    raw = _REF.sub("", _COMMENT.sub("", raw))
    links = _links(raw)
    if links:
        return links
    return [p.strip() for p in re.split(r"<br\s*/?>|,|\n|\*", clean_text(raw)) if p.strip()]


_NUM = re.compile(r"\b(\d[\d,]*)\b")
_FACTION = re.compile(r"^(?:BEAR|USEC)\s*:\s*", re.I)

# A prerequisite group = alternatives (any one satisfies); entries are (normalized name, status).
PrereqGroup = list[tuple[str, str]]


def parse_previous(raw: str) -> list[PrereqGroup]:
    """Infobox ``previous`` -> groups. Handles <br/>, "or", BEAR:/USEC: and Fail/Accept prefixes."""
    raw = _REF.sub("", _COMMENT.sub("", raw))
    groups: list[PrereqGroup] = []
    or_next = False
    prev_faction = False
    for tok in re.split(r"<br\s*/?>", raw):
        tok = tok.strip()
        if not tok:
            continue
        if tok.lower() == "or":
            or_next = True
            continue
        faction = bool(_FACTION.match(tok))
        tok = _FACTION.sub("", tok)
        if "#requirements" in tok.lower():  # "See requirements": handled by the section parser
            continue
        status = "complete"
        low = tok.lower()
        if low.startswith("fail"):
            status = "failed"
        elif low.startswith("accept"):
            status = "active"
        entries = [(normalize_name(n), status) for n in _links(tok)]
        if not entries:
            continue
        # BEAR/USEC lines are faction alternatives of each other
        if (or_next or (faction and prev_faction)) and groups:
            groups[-1].extend(entries)
        else:
            groups.append(entries)
        or_next = False
        prev_faction = faction
    return groups


_LL_LINE = re.compile(r"loyalty level\s*(\d)\s*with(.*)", re.I)


def parse_requirements(section: str) -> tuple[list[PrereqGroup], list[TraderRequirement]]:
    """==Requirements== section -> (quest prereqs, trader loyalty requirements)."""
    groups: list[PrereqGroup] = []
    traders: dict[str, int] = {}
    for line in section.splitlines():
        line = _REF.sub("", line)
        m = _LL_LINE.search(line)
        if m:
            lvl = int(m.group(1))
            for name in _links(m.group(2)):
                t = normalize_name(name)
                traders[t] = max(traders.get(t, 0), lvl)
            continue
        for name in _links(line):
            groups.append([(normalize_name(name), "complete")])
    return groups, [TraderRequirement(t, "level", v) for t, v in traders.items()]


def _parse_level(raw: str) -> int | None:
    raw = clean_text(raw)
    m = re.search(r"PvP\s*:\s*(\d+)", raw, re.I) or _NUM.search(raw)
    return int(m.group(1)) if m else None


def _count(text: str) -> int:
    num = _NUM.search(text)
    return int(num.group(1).replace(",", "")) if num else 1


def guess_objective(text: str, maps_hint: list[str]) -> dict[str, Any]:
    """Heuristic objective type from an objective bullet (cleaned text)."""
    low = text.lower().strip()
    fir = "found in raid" in low or "in raid" in low or "(fir)" in low
    res: dict[str, Any] = {"type": "visit", "count": 1, "found_in_raid": False, "target": ""}
    if low.startswith("reach"):
        if "loyalty level" in low:
            res.update(type="traderLevel", count=_count(text))
        elif "standing" in low or "reputation" in low:
            res.update(type="traderStanding")
        elif "skill" in low and "level" in low:
            res.update(type="skill")
        elif re.match(r"reach (?:the )?(?:pmc )?level\s*\d+", low):
            res.update(type="playerLevel", count=_count(text))
        elif re.search(r"\bskill\b", low):
            res.update(type="skill")
        else:
            res["type"] = "visit"
    elif "survive and extract" in low or low.startswith("extract") or "extract from" in low:
        res["type"] = "extract"
    elif low.startswith(("eliminate", "kill")) or low.startswith("locate and neutralize"):
        res["type"] = "shoot"
        res["count"] = _count(text)
        m = re.match(r"(?:eliminate|kill|locate and neutralize)\s+(?:any\s+)?(?:\d[\d,]*\s+)?(.*?)"
                     r"(?:\s+(?:on|at|in|while|using|with|from|within|without|that|located)\b.*)?$", low)
        tgt = (m.group(1).strip().title() if m and m.group(1) else "")
        res["target"] = "Any" if low.split()[1:2] == ["any"] and tgt in ("Targets", "Target", "") else (tgt or "Any")
    elif low.startswith("hand over") or low.startswith(("give", "bring")):
        res["type"] = "giveItem"
        res["count"] = _count(text)
        res["found_in_raid"] = fir
    elif low.startswith("sell"):
        res["type"] = "sellItem"
        res["count"] = _count(text)
    elif low.startswith("mark"):
        res["type"] = "mark"
    elif low.startswith(("modify", "build")):
        res["type"] = "buildWeapon"
    elif low.startswith(("stash", "place", "plant", "install", "launch")):
        res["type"] = "plantItem"
    elif low.startswith("locate and") and re.match(r"locate and (obtain|find|collect|pick)", low):
        res["type"] = "findQuestItem"
    elif low.startswith("obtain"):
        res["type"] = "findItem" if fir else "findQuestItem"
        res["count"] = _count(text)
        res["found_in_raid"] = fir
    elif low.startswith("find"):
        res["type"] = "findItem"
        res["count"] = _count(text)
        res["found_in_raid"] = fir
    elif low.startswith(("locate", "visit", "scout", "investigate", "check", "use the transit", "repair", "return")):
        res["type"] = "visit"
    elif not maps_hint:
        res["type"] = "findItem"
    return res


# types that only make sense on a specific map
_MAPPED = {"shoot", "mark", "visit", "extract", "plantItem", "plantQuestItem", "findQuestItem", "useItem"}


def parse_quest_page(title: str, wikitext: str):
    """-> (task, prereq groups, leads_to names) or None when the page isn't a quest.

    Prereq groups are unresolved ``[(normalized name, status), ...]`` alternatives; resolve them
    with :func:`link_quests` once all pages are known.
    """
    info = parse_infobox(wikitext)
    if not info:
        return None
    norm = normalize_name(title)
    tid = f"wiki:{norm}"
    trader = normalize_name((_names_list(info.get("given by", "")) or [""])[0])
    task_maps = _maps_in(info.get("location", ""))
    task = Task(
        id=tid, name=title, normalized_name=norm, trader=trader,
        map=task_maps[0] if len(task_maps) == 1 else None,
        wiki_link=WIKI_PAGE_URL + quote(title.replace(" ", "_"), safe="_()!,'.-"),
        kappa_required=clean_text(info.get("reqkappa", "")).strip().lower().startswith("yes"),
        lightkeeper_required=clean_text(info.get("reqlightkeeper", "")).strip().lower().startswith("yes"),
    )
    lvl = _parse_level(info.get("pmc level", ""))
    if lvl:
        task.min_level = lvl
    secs = split_sections(wikitext)
    groups = parse_previous(info.get("previous", ""))
    req_groups, req_traders = parse_requirements(secs.get("requirements", ""))
    groups += req_groups
    ll = _NUM.search(clean_text(info.get("ll requirement", "")))
    if ll and trader:
        task.trader_reqs.append(TraderRequirement(trader=trader, requirement_type="level", value=int(ll.group(1))))
    for r in req_traders:
        if all(x.trader != r.trader for x in task.trader_reqs):
            task.trader_reqs.append(r)
    n = 0
    for raw in secs.get("objectives", "").splitlines():
        raw = raw.strip()
        if not re.match(r"^\*(?!\*)", raw):  # top-level bullets only
            continue
        text = clean_text(raw.lstrip("*")).strip()
        if not text:
            continue
        n += 1
        o_maps = _maps_in(raw)
        g = guess_objective(text, o_maps)
        if not o_maps and g["type"] in _MAPPED and len(task_maps) == 1:
            o_maps = list(task_maps)  # objective omits the map but the quest has exactly one
        if g["type"] not in _MAPPED:
            o_maps = []
        task.objectives.append(Objective(
            id=f"{tid}:{n}", task_id=tid, type=g["type"], description=text, maps=o_maps,
            count=g["count"], found_in_raid=g["found_in_raid"], target=g["target"],
        ))
    leads = [normalize_name(p) for p in _names_list(info.get("leads to", ""))]
    return task, groups, leads


def link_quests(parsed) -> list[Task]:
    """Resolve prereq groups against the known quests, add leads-to edges, propagate levels."""
    by_norm = {t.normalized_name: t for t, _, _ in parsed}
    for t, groups, leads in parsed:
        for group in groups:
            for name, status in group:  # alternatives: first one that exists wins
                if name in by_norm and by_norm[name].id != t.id:
                    _add_prereq(t, by_norm[name].id, status)
                    break
        for nxt in leads:
            if nxt in by_norm:
                _add_prereq(by_norm[nxt], t.id, "complete")
    tasks = {t.id: t for t, _, _ in parsed}
    done: dict[str, int] = {}

    def level(t: Task, stack: tuple[str, ...] = ()) -> int:
        if t.id in done:
            return done[t.id]
        if t.id in stack:
            return t.min_level
        lv = t.min_level
        for r in t.trader_reqs:
            if r.requirement_type == "level":
                lv = max(lv, LL_LEVEL.get(int(r.value), 36 if r.value > 4 else 1))
        for p in t.prereqs:
            if p.task_id in tasks and "complete" in p.statuses:
                lv = max(lv, level(tasks[p.task_id], stack + (t.id,)))
        done[t.id] = t.min_level = lv
        return lv

    for t in tasks.values():
        level(t)
    return list(tasks.values())


def _add_prereq(task: Task, prereq_id: str, status: str = "complete") -> None:
    if prereq_id != task.id and all(r.task_id != prereq_id for r in task.prereqs):
        task.prereqs.append(TaskRequirement(prereq_id, [status]))


def _category_pages(client: httpx.Client, throttle: bool = True) -> list[tuple[str, str, set[str]]]:
    """(title, wikitext, categories) for every page in Category:Quests, 50 pages per request."""
    pages: dict[str, tuple[str, set[str]]] = {}
    params: dict[str, Any] = {
        "action": "query", "generator": "categorymembers", "gcmtitle": "Category:Quests",
        "gcmnamespace": 0, "gcmlimit": 50, "prop": "revisions|categories", "rvprop": "content",
        "rvslots": "main", "cllimit": "max", "format": "json", "formatversion": 2,
    }
    while True:
        data = _get(params, client, throttle)
        for p in (data.get("query") or {}).get("pages", []):
            content, cats = pages.get(p["title"], ("", set()))
            revs = p.get("revisions") or []
            if revs:
                slot = (revs[0].get("slots") or {}).get("main") or {}
                content = slot.get("content") or revs[0].get("content") or content
            cats = cats | {c["title"].removeprefix("Category:") for c in p.get("categories", [])}
            pages[p["title"]] = (content, cats)
        cont = data.get("continue")
        if not cont:
            return [(t, c, k) for t, (c, k) in pages.items()]
        params = {**params, **cont}


def is_permanent_pvp(task: Task, categories: set[str], wikitext: str) -> bool:
    if categories & EXCLUDED_CATEGORIES:
        return False
    if task.trader not in PVP_TRADERS or task.name == "Quests":
        return False
    loc = parse_infobox(wikitext).get("location", "")
    return "Arena" not in _links(loc)


def wiki_fallback_tasks(client: httpx.Client | None = None, throttle: bool = True) -> list[Task]:
    """Rough quest graph from Fandom (used only when tarkov.dev is down and no cache exists).

    Quality notes: the wiki has no per-quest player level, so ``min_level`` is estimated from
    loyalty-level requirements (LL2~15, LL3~26, LL4~36) and propagated along prerequisites.
    Alternative prerequisites ("A or B") keep only the first one that exists.
    """
    own = client is None
    c = client or httpx.Client(timeout=60.0, headers={"User-Agent": USER_AGENT})
    try:
        parsed = []
        for title, wt, cats in _category_pages(c, throttle):
            r = parse_quest_page(title, wt)
            if r and is_permanent_pvp(r[0], cats, wt):
                parsed.append(r)
        return link_quests(parsed)
    finally:
        if own:
            c.close()
