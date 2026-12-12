"""Match OCR'd trader-screen lines ('... 1/3') to stored objectives. Owner: OCR worker."""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from tarkov_helper.models import Objective, Progress, Snapshot

_NOISE = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1", "S": "5", "s": "5", "B": "8"})
_COUNT_RE = re.compile(
    r"(?<![A-Za-z0-9])(?P<cur>[0-9OolIS|B]{1,4})\s*[/\\]\s*(?P<tot>[0-9OolIS|B]{1,4})[\s.,;:)\]]*$"
)


def _num(s: str) -> int | None:
    s = s.translate(_NOISE)
    return int(s) if s.isdigit() else None


def parse_progress_line(line: str) -> tuple[str, int, int] | None:
    """'Eliminate Scavs on Woods 4/15' -> ('Eliminate Scavs on Woods', 4, 15)."""
    if not line:
        return None
    m = _COUNT_RE.search(line.strip())
    if not m:
        return None
    cur, tot = _num(m.group("cur")), _num(m.group("tot"))
    if cur is None or tot is None or tot < 1 or cur > tot:
        return None
    text = line.strip()[: m.start()].strip(" \t-:;,")
    if not text:
        return None
    return text, cur, tot


# --------------------------------------------------------------------------- #
_STOP = {"the", "a", "an", "of", "in", "raid", "found", "fir", "item", "items", "to", "any", "at"}
_VERB_TYPES = [
    (("hand over", "handover", "give", "turn in", "deliver"), {"giveItem", "giveQuestItem"}),
    (("find", "obtain", "locate", "pick up"), {"findItem", "findQuestItem"}),
    (("eliminate", "kill", "neutralize", "destroy"), {"shoot"}),
    (("mark",), {"mark"}),
    (("survive", "extract"), {"extract"}),
    (("plant", "place", "stash"), {"plantItem", "plantQuestItem"}),
]


def _tokens(text: str) -> list[str]:
    t = re.sub(r"[^a-z0-9\s]", " ", text.lower().replace("-", " "))
    t = re.sub(r"\bfound in raid\b", " ", t)
    out = []
    for w in t.split():
        if w in _STOP or w.isdigit():
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def _type_hint(text: str) -> set[str] | None:
    low = text.lower()
    for words, types in _VERB_TYPES:
        if any(w in low for w in words):
            return types
    return None


def _text_score(a: list[str], b: list[str]) -> float:
    if not a or not b:
        return 0.0
    ratio = SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    sa, sb = set(a), set(b)
    overlap = len(sa & sb) / max(1, min(len(sa), len(sb)))
    jacc = len(sa & sb) / len(sa | sb)
    return 0.4 * ratio + 0.3 * overlap + 0.3 * jacc


@dataclass
class ObjectiveMatch:
    line: str
    objective_id: str
    task_id: str
    current: int
    total: int
    score: float
    description: str = ""


def _score(text: str, total: int, obj: Objective) -> float:
    toks = _tokens(text)
    score = _text_score(toks, _tokens(obj.description))
    for item in obj.items:
        names = {item.name.lower(), item.short_name.lower()} - {""}
        low = text.lower()
        if any(n in low for n in names):
            score += 0.12
            break
    if obj.count == total:
        score += 0.08
    hint = _type_hint(text)
    if hint is not None:
        score += 0.08 if obj.type in hint else -0.15
    return max(0.0, min(1.0, score))


def match_lines(lines: list[str], objectives: list[Objective], min_score: float = 0.6) -> list[ObjectiveMatch]:
    """Best objective per line (>= min_score); an objective is kept once (highest score)."""
    best: dict[int, ObjectiveMatch] = {}
    for li, line in enumerate(lines):
        parsed = parse_progress_line(line)
        if not parsed:
            continue
        text, cur, tot = parsed
        for obj in objectives:
            s = _score(text, tot, obj)
            if s >= min_score and (li not in best or s > best[li].score):
                best[li] = ObjectiveMatch(line, obj.id, obj.task_id, cur, tot, round(s, 3), obj.description)
    winner: dict[str, int] = {}
    for li, m in best.items():
        cur_w = winner.get(m.objective_id)
        if cur_w is None or m.score > best[cur_w].score:
            winner[m.objective_id] = li
    keep = sorted(winner.values())
    return [best[li] for li in keep]


def apply_matches(progress: Progress, matches: list[ObjectiveMatch], snapshot: Snapshot) -> list[str]:
    """Write matched counts into ``progress``; returns human-readable changes."""
    objs = {o.id: o for t in snapshot.tasks for o in t.objectives}
    tasks = snapshot.task_by_id()
    changes: list[str] = []
    for m in matches:
        obj = objs.get(m.objective_id)
        if obj is None:
            continue
        tname = tasks[obj.task_id].name if obj.task_id in tasks else obj.task_id
        prev = progress.objective_counts.get(obj.id)
        progress.objective_counts[obj.id] = m.current
        if prev != m.current:
            changes.append(f"{tname}: {obj.description} -> {m.current}/{m.total}")
        if m.current >= m.total and obj.id not in progress.objectives_done:
            progress.objectives_done.add(obj.id)
            changes.append(f"{tname}: objective complete ({obj.description})")
        if obj.type in ("giveItem", "findItem") and obj.items:
            iid = obj.items[0].id
            have = max(progress.item_have.get(iid, 0), m.current)
            if have != progress.item_have.get(iid):
                progress.item_have[iid] = have
                changes.append(f"Have {have} x {obj.items[0].name}")
    return changes
