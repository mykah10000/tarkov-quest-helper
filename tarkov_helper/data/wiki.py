"""Fandom wiki (MediaWiki api.php) fetch + wikitext parsing. Owner: data worker."""
from __future__ import annotations

from tarkov_helper.models import WikiInfo

API = "https://escapefromtarkov.fandom.com/api.php"


def fetch_wiki(task_id: str, page_title: str) -> WikiInfo: raise NotImplementedError
def parse_wikitext(task_id: str, title: str, wikitext: str) -> WikiInfo: raise NotImplementedError
