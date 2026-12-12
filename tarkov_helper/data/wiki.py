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
MAP_NAMES = {
    "customs": "customs", "woods": "woods", "factory": "factory", "shoreline": "shoreline",
    "interchange": "interchange", "reserve": "reserve", "lighthouse": "lighthouse",
    "streets of tarkov": "streets-of-tarkov", "ground zero": "ground-zero",
    "the lab": "the-lab", "labs": "the-lab", "lab": "the-lab", "labyrinth": "the-labyrinth",
    "the labyrinth": "the-labyrinth", "terminal": "terminal",
}


def normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _links(raw: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r"\[\[([^\]|#]*)", raw) if m.group(1).strip()]


def _maps_in(raw: str) -> list[str]:
    out: list[str] = []
    for name in _links(raw) + [p.strip() for p in clean_text(raw).split(",")]:
        n = MAP_NAMES.get(name.lower())
        if n and n not in out:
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


def guess_objective(text: str, maps_hint: list[str]) -> dict[str, Any]:
    """Heuristic objective type from an objective bullet (cleaned text)."""
    low = text.lower().strip()
    num = _NUM.search(text)
    count = int(num.group(1).replace(",", "")) if num else 1
    fir = "found in raid" in low or "in raid" in low or "(fir)" in low
    res: dict[str, Any] = {"type": "visit", "count": 1, "found_in_raid": False, "target": ""}
    if "survive and extract" in low or low.startswith("extract") or "extract from" in low:
        res["type"] = "extract"
    elif low.startswith(("eliminate", "kill")):
        res["type"] = "shoot"
        res["count"] = count
        m = re.match(r"(?:eliminate|kill)\s+(?:\d[\d,]*\s+)?(.*?)(?:\s+(?:on|at|in|while|using|with|from|within)\b.*)?$", low)
        res["target"] = (m.group(1).strip().title() if m and m.group(1) else "Any")
    elif low.startswith("hand over") or low.startswith("give"):
        res["type"] = "giveItem"
        res["count"] = count
        res["found_in_raid"] = fir
    elif low.startswith("mark"):
        res["type"] = "mark"
    elif low.startswith(("locate", "visit", "reach")):
        res["type"] = "visit"
    elif low.startswith(("stash", "place", "plant")):
        res["type"] = "plantItem"
    elif low.startswith("obtain"):
        res["type"] = "findItem" if fir else "findQuestItem"
        res["count"] = count
        res["found_in_raid"] = fir
    elif low.startswith("find"):
        res["type"] = "findItem"
        res["count"] = count
        res["found_in_raid"] = fir
    elif not maps_hint:
        res["type"] = "findItem"
    return res


def parse_quest_page(title: str, wikitext: str) -> tuple[Task, list[str], list[str]] | None:
    """-> (task, previous names, leads_to names) or None when the page isn't a quest."""
    info = parse_infobox(wikitext)
    if not info:
        return None
    norm = normalize_name(title)
    tid = f"wiki:{norm}"
    trader = (_names_list(info.get("given by", "")) or [""])[0].lower()
    trader = normalize_name(trader)
    maps = _maps_in(info.get("location", ""))
    task = Task(
        id=tid, name=title, normalized_name=norm, trader=trader,
        map=maps[0] if len(maps) == 1 else None,
        wiki_link=WIKI_PAGE_URL + quote(title.replace(" ", "_"), safe="_()!,'.-"),
    )
    ll = _NUM.search(clean_text(info.get("ll requirement", "")))
    if ll and trader:
        task.trader_reqs.append(TraderRequirement(trader=trader, requirement_type="level", value=int(ll.group(1))))
    objs = split_sections(wikitext).get("objectives", "")
    n = 0
    for raw in objs.splitlines():
        raw = raw.strip()
        if not re.match(r"^\*(?!\*)", raw):  # top-level bullets only
            continue
        text = clean_text(raw.lstrip("*")).strip()
        if not text:
            continue
        n += 1
        o_maps = _maps_in(raw) or list(maps)
        g = guess_objective(text, o_maps)
        task.objectives.append(Objective(
            id=f"{tid}:{n}", task_id=tid, type=g["type"], description=text, maps=o_maps,
            count=g["count"], found_in_raid=g["found_in_raid"], target=g["target"],
        ))
    previous = [normalize_name(p) for p in _names_list(info.get("previous", ""))]
    leads = [normalize_name(p) for p in _names_list(info.get("leads to", ""))]
    return task, previous, leads


# Arena quests (given by "Ref") and test pages are not PvP quests.
PVP_TRADERS = {"prapor", "therapist", "skier", "peacekeeper", "mechanic", "ragman", "jaeger",
               "fence", "lightkeeper", "btr-driver"}


def link_quests(parsed: list[tuple[Task, list[str], list[str]]]) -> list[Task]:
    by_norm = {t.normalized_name: t for t, _, _ in parsed}
    for t, previous, leads in parsed:
        for p in previous:
            if p in by_norm:
                _add_prereq(t, by_norm[p].id)
        for nxt in leads:
            if nxt in by_norm:
                _add_prereq(by_norm[nxt], t.id)
    return [t for t, _, _ in parsed]


def _add_prereq(task: Task, prereq_id: str) -> None:
    if prereq_id != task.id and all(r.task_id != prereq_id for r in task.prereqs):
        task.prereqs.append(TaskRequirement(prereq_id, ["complete"]))


def _category_pages(client: httpx.Client, throttle: bool = True) -> list[tuple[str, str]]:
    """(title, wikitext) for every page in Category:Quests, 50 pages per request."""
    pages: list[tuple[str, str]] = []
    params: dict[str, Any] = {
        "action": "query", "generator": "categorymembers", "gcmtitle": "Category:Quests",
        "gcmnamespace": 0, "gcmlimit": 50, "prop": "revisions", "rvprop": "content",
        "rvslots": "main", "format": "json", "formatversion": 2,
    }
    while True:
        data = _get(params, client, throttle)
        for p in (data.get("query") or {}).get("pages", []):
            revs = p.get("revisions") or []
            if revs:
                slot = (revs[0].get("slots") or {}).get("main") or {}
                content = slot.get("content") or revs[0].get("content") or ""
                pages.append((p["title"], content))
        cont = data.get("continue")
        if not cont:
            return pages
        params = {**params, **cont}


def wiki_fallback_tasks(client: httpx.Client | None = None, throttle: bool = True) -> list[Task]:
    """Rough quest graph from Fandom (used only when tarkov.dev is down and no cache exists)."""
    own = client is None
    c = client or httpx.Client(timeout=60.0, headers={"User-Agent": USER_AGENT})
    try:
        parsed = []
        for title, wt in _category_pages(c, throttle):
            r = parse_quest_page(title, wt)
            if r and r[0].trader in PVP_TRADERS:
                parsed.append(r)
        return link_quests(parsed)
    finally:
        if own:
            c.close()
