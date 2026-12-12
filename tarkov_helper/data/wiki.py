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
from typing import Any, NamedTuple
from urllib.parse import quote

import httpx

from tarkov_helper.models import (
    ItemRef, Objective, Task, TaskRequirement, TraderRequirement, WikiInfo,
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
        raw = re.sub(r"\{\|.*?\n\|\}", "", raw, flags=re.S)  # wikitables (item lists) are not tips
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
    text = _TAG.sub("", s)
    out: list[str] = []
    transit_only: set[str] = set()   # "the Woods transit on Lighthouse": Woods is a destination, not the map
    plain: set[str] = set()
    for m in _MAP_RE.finditer(text):
        n = MAP_NAMES[m.group(1)]
        if n not in out:
            out.append(n)
        if re.match(r"\s+(transit|transition)", text[m.end():], re.I):
            transit_only.add(n)
        else:
            plain.add(n)
    dropped = transit_only - plain
    if dropped and len(out) > len(dropped):
        out = [n for n in out if n not in dropped]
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
    elif low.startswith("mark") or low.startswith("locate and mark"):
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



# --------------------------------------------------------------------------- #
# Objective building (shared by quest pages and the Quests overview table)
# --------------------------------------------------------------------------- #
# Link targets that are never items (maps, traders, factions, bosses, generic wiki pages).
NON_ITEM_LINKS = {
    "scavs", "scav", "pmc", "pmcs", "usec", "bear", "raiders", "rogues", "cultists", "exp",
    "found in raid", "prapor", "therapist", "skier", "peacekeeper", "mechanic", "ragman", "jaeger",
    "fence", "lightkeeper", "btr driver", "ref", "tagilla", "reshala", "killa", "glukhar", "shturman",
    "sanitar", "zryachiy", "kaban", "kollontay", "partisan", "knight", "big pipe", "birdeye", "goons",
    "the goons", "bosses", "boss", "cultist priest", "legion", "loyalty levels", "hideout", "flea market",
    "skills", "stash", "quests", "trading", "experience", "game modes", "scav karma", "intelligence center",
    "the wedge", "wedge", "tarkov", "labyrinth", "arena", "weapon mods", "armor", "headwear", "body armor",
}
_KEY_RE = re.compile(r"(?:\bkeys?$|\bkeycard\b|\bkey card\b|\bkey \(|\baccess card\b)", re.I)


def _is_item_target(target: str) -> bool:
    t = target.strip()
    return bool(t) and t not in MAP_NAMES and t.lower() not in NON_ITEM_LINKS and ":" not in t


def is_key_name(name: str) -> bool:
    return bool(_KEY_RE.search(name.strip()))


def wiki_item_ref(target: str) -> ItemRef:
    return ItemRef(f"wiki-item:{normalize_name(target)}", target.strip())


_LINK_FULL = re.compile(r"\[\[([^\]|#]*)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")


def _item_targets(raw: str) -> list[str]:
    out: list[str] = []
    for m in _LINK_FULL.finditer(_FILE_LINK.sub("", raw)):
        t = m.group(1).strip()
        if _is_item_target(t) and t not in out:
            out.append(t)
    return out


def _text_without_links(raw: str) -> str:
    return clean_text(_LINK_FULL.sub(" ", _FILE_LINK.sub("", raw)))


def build_objectives(tid: str, objectives_wikitext: str, task_maps: list[str]) -> list[Objective]:
    """Top-level bullets (and ``**`` bullets marked Optional) -> Objectives with item refs."""
    out: list[Objective] = []
    for raw in objectives_wikitext.splitlines():
        raw = raw.strip()
        m = re.match(r"^(\*+)\s*(.*)$", raw)
        if not m:
            continue
        body = m.group(2)
        text = clean_text(body).strip()
        if not text:
            continue
        optional = bool(re.search(r"\boptional\b", text, re.I))
        if len(m.group(1)) > 1 and not optional:
            continue  # detail sub-bullet
        text = re.sub(r"^\(\s*optional\s*\)\s*", "", text, flags=re.I).strip()
        o_maps = _maps_in(body)
        g = guess_objective(text, o_maps)
        if not o_maps and g["type"] in _MAPPED and len(task_maps) == 1:
            o_maps = list(task_maps)
        if g["type"] not in _MAPPED:
            o_maps = []
        obj = Objective(
            id=f"{tid}:{len(out) + 1}", task_id=tid, type=g["type"], description=text, maps=o_maps,
            optional=optional, count=g["count"], found_in_raid=g["found_in_raid"], target=g["target"],
        )
        targets = _item_targets(body)
        keys = [t for t in targets if is_key_name(t)]
        others = [t for t in targets if not is_key_name(t)]
        typ = obj.type
        if typ == "shoot":
            obj.count = _count(_text_without_links(body))
            obj.using_weapon = [t for t in others]
        elif typ in ("giveItem", "findItem", "sellItem"):
            obj.count = _count(_text_without_links(body))
            obj.items = [wiki_item_ref(t) for t in others + keys] if typ != "findItem" else \
                [wiki_item_ref(t) for t in others]
            if typ == "findItem":
                obj.required_keys = [[wiki_item_ref(t)] for t in keys]
        elif typ == "findQuestItem":
            if others:
                obj.quest_item = wiki_item_ref(others[0])
            obj.required_keys = [[wiki_item_ref(t)] for t in keys]
        elif typ == "mark":
            pick = next((t for t in others if re.search(r"marker|ms ?2000", t, re.I)), others[0] if others else None)
            if pick:
                obj.marker_item = wiki_item_ref(pick)
            obj.required_keys = [[wiki_item_ref(t)] for t in keys]
        elif typ in ("plantItem", "buildWeapon"):
            obj.items = [wiki_item_ref(t) for t in others[:1]]
            obj.required_keys = [[wiki_item_ref(t)] for t in keys]
        else:
            obj.required_keys = [[wiki_item_ref(t)] for t in keys]
        out.append(obj)
    return out


# types that only make sense on a specific map
_MAPPED = {"shoot", "mark", "visit", "extract", "plantItem", "plantQuestItem", "findQuestItem", "useItem"}


def parse_quest_page(title: str, wikitext: str, trader: str | None = None):
    """-> (task, prereq groups, leads_to names) or None when the page isn't a quest.

    Prereq groups are unresolved ``[(normalized name, status), ...]`` alternatives; resolve them
    with :func:`link_quests` once all pages are known.
    """
    info = parse_infobox(wikitext)
    if not info:
        return None
    norm = normalize_name(title)
    tid = f"wiki:{norm}"
    trader = trader or normalize_name((_names_list(info.get("given by", "")) or [""])[0])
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
    task.objectives = build_objectives(tid, secs.get("objectives", ""), task_maps)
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


# --------------------------------------------------------------------------- #
# Wiki as the primary quest source: the "Quests" overview page is the list of CURRENT quests
# --------------------------------------------------------------------------- #
QUESTS_PAGE = "Quests"


class QuestRow(NamedTuple):
    name: str
    trader: str          # normalized
    order: int           # position in the overview (trader tab order, then table order)
    objectives: str      # raw wikitext of the objectives cell


def parse_quests_overview(wikitext: str) -> list[QuestRow]:
    """Parse the per-trader tabber tables on the ``Quests`` page."""
    start = wikitext.find("==List of Quests==")
    if start < 0:
        start = 0
    m_end = re.search(r"\n==[^=]", wikitext[start + 10:])
    body = wikitext[start: start + 10 + m_end.start()] if m_end else wikitext[start:]
    traders = [normalize_name(t) for t in re.findall(r"class=wds-tabs__tab-label\|([^\]|]+)\]\]", body)]
    parts = re.split(r'<div class="wds-tab__content[^>]*>', body)[1:]
    rows: list[QuestRow] = []
    seen: set[str] = set()
    for idx, part in enumerate(parts):
        trader = traders[idx] if idx < len(traders) else ""
        for chunk in re.split(r"\n\|-[^\n]*\n", part):
            cells = [c for c in re.split(r"(?m)^\|(?!\})", chunk)[1:]]
            if len(cells) < 2:
                continue
            link = re.search(r"\[\[([^\]|#]+)", cells[0])
            if not link:
                continue
            name = link.group(1).strip()
            key = normalize_name(name)
            if key in seen:
                continue
            seen.add(key)
            rows.append(QuestRow(name, trader, len(rows), cells[1]))
    return rows


def _fetch_quests_overview(client: httpx.Client, throttle: bool = True) -> list[QuestRow]:
    data = _get({"action": "parse", "page": QUESTS_PAGE, "prop": "wikitext", "format": "json",
                 "redirects": 1}, client, throttle)
    if "parse" not in data:
        raise LookupError("wiki page not found: Quests")
    wt = data["parse"]["wikitext"]
    return parse_quests_overview(wt["*"] if isinstance(wt, dict) else wt)


def wiki_quest_list(client: httpx.Client | None = None, throttle: bool = True) -> list[tuple[str, str, int]]:
    """Current quests as ``(name, trader normalized, order)`` from the Quests overview page."""
    own = client is None
    c = client or httpx.Client(timeout=60.0, headers={"User-Agent": USER_AGENT})
    try:
        return [(r.name, r.trader, r.order) for r in _fetch_quests_overview(c, throttle)]
    finally:
        if own:
            c.close()


def fetch_pages(titles: list[str], client: httpx.Client, throttle: bool = True) -> dict[str, tuple[str, str]]:
    """Wikitext for many titles, 50 per request (redirects followed).

    -> {normalized requested title: (real title, wikitext)}; missing pages are absent.
    """
    out: dict[str, tuple[str, str]] = {}
    for i in range(0, len(titles), 50):
        batch = titles[i:i + 50]
        data = _get({"action": "query", "titles": "|".join(batch), "redirects": 1, "prop": "revisions",
                     "rvprop": "content", "rvslots": "main", "format": "json", "formatversion": 2},
                    client, throttle)
        q = data.get("query") or {}
        back: dict[str, str] = {}  # real title -> requested title
        for r in (q.get("redirects") or []) + (q.get("normalized") or []):
            back[r["to"]] = back.get(r["from"], r["from"])
        for pg in q.get("pages", []):
            revs = pg.get("revisions") or []
            if pg.get("missing") or not revs:
                continue
            slot = (revs[0].get("slots") or {}).get("main") or {}
            content = slot.get("content") or revs[0].get("content") or ""
            requested = back.get(pg["title"], pg["title"])
            out[normalize_name(requested)] = (pg["title"], content)
    return out


def task_from_overview(row: QuestRow) -> Task:
    """Minimal Task from an overview row (used when the quest page can't be fetched)."""
    norm = normalize_name(row.name)
    tid = f"wiki:{norm}"
    task = Task(id=tid, name=row.name, normalized_name=norm, trader=row.trader,
                wiki_link=WIKI_PAGE_URL + quote(row.name.replace(" ", "_"), safe="_()!,'.-"))
    task.objectives = build_objectives(tid, row.objectives, [])
    return task


def ancestors(tasks: dict[str, Task], roots: list[str]) -> set[str]:
    """All task ids reachable from ``roots`` through completed-status prerequisites (roots included)."""
    seen: set[str] = set()
    stack = list(roots)
    while stack:
        tid = stack.pop()
        if tid in seen or tid not in tasks:
            continue
        seen.add(tid)
        stack.extend(r.task_id for r in tasks[tid].prereqs)
    return seen


def mark_kappa_lightkeeper(tasks: list[Task]) -> None:
    by_id = {t.id: t for t in tasks}
    collector = [t.id for t in tasks if t.normalized_name == "collector"]
    for tid in ancestors(by_id, collector):
        by_id[tid].kappa_required = True
    lk_roots = [r.task_id for t in tasks if t.trader == "lightkeeper" for r in t.prereqs]
    for tid in ancestors(by_id, lk_roots):
        by_id[tid].lightkeeper_required = True


def wiki_quests(client: httpx.Client | None = None, throttle: bool = True,
                rows: list[QuestRow] | None = None) -> tuple[list[Task], dict[str, WikiInfo]]:
    """Build the current quest list from the wiki.

    Returns ``(tasks in overview order, {task id: WikiInfo})``. Every quest page is fetched in
    50-page batches; the Guide/Objectives text is kept so the UI needs no second crawl. A quest
    whose page is missing falls back to its overview row. Ids are ``wiki:<normalized-name>``
    (``data.merge`` swaps in tarkov.dev's BSG ids when available).
    """
    own = client is None
    c = client or httpx.Client(timeout=60.0, headers={"User-Agent": USER_AGENT})
    try:
        rows = rows if rows is not None else _fetch_quests_overview(c, throttle)
        rows = [r for r in rows if r.trader in PVP_TRADERS]
        try:
            pages = fetch_pages([r.name for r in rows], c, throttle)
        except (httpx.HTTPError, ValueError, KeyError):
            pages = {}
        parsed = []
        infos: dict[str, WikiInfo] = {}
        for r in rows:
            page = pages.get(normalize_name(r.name))
            res = parse_quest_page(r.name, page[1], trader=r.trader) if page else None
            if res:
                task, groups, leads = res
                if not task.objectives:
                    task.objectives = build_objectives(task.id, r.objectives, [])
                infos[task.id] = parse_wikitext(task.id, page[0], page[1])
            else:
                task, groups, leads = task_from_overview(r), [], []
            parsed.append((task, groups, leads))
        tasks = link_quests(parsed)
        mark_kappa_lightkeeper(tasks)
        return tasks, infos
    finally:
        if own:
            c.close()


def wiki_fallback_tasks(client: httpx.Client | None = None, throttle: bool = True) -> list[Task]:
    """Quest graph from the wiki only (see :func:`wiki_quests`)."""
    return wiki_quests(client, throttle)[0]
