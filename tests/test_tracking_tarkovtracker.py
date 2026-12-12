import json

import httpx
import pytest

from tarkov_helper.models import Progress
from tarkov_helper.tracking.tarkovtracker import TarkovTrackerClient


def _client(handler, base="https://api.tarkovtracker.org"):
    return TarkovTrackerClient("TOK", base, transport=httpx.MockTransport(handler))


def test_headers_and_calls():
    seen = []

    def handler(req: httpx.Request):
        seen.append(req)
        if req.method == "GET":
            return httpx.Response(200, json={"data": {"tasksProgress": []}})
        return httpx.Response(200, json={})

    c = _client(handler, "https://tarkovtracker.io/api/v2")
    c.get_progress()
    c.set_task("abc", "completed")
    c.set_level(12)
    assert str(seen[0].url) == "https://tarkovtracker.io/api/v2/progress"
    assert seen[0].headers["authorization"] == "Bearer TOK"
    assert seen[0].headers["user-agent"] == "tarkov-quest-helper/0.1"
    assert str(seen[1].url).endswith("/progress/task/abc")
    assert json.loads(seen[1].content) == {"state": "completed"}
    assert seen[2].method == "POST" and str(seen[2].url).endswith("/progress/level/12")
    with pytest.raises(ValueError):
        c.set_task("abc", "bogus")


def test_http_error():
    c = _client(lambda r: httpx.Response(401))
    with pytest.raises(httpx.HTTPStatusError):
        c.get_progress()


def test_import_into():
    body = {"data": {"tasksProgress": [
        {"id": "a", "complete": True, "failed": False},
        {"id": "b", "complete": False, "failed": True},
        {"id": "c", "complete": False, "failed": False},
        "junk", {"complete": True},
    ]}}
    c = _client(lambda r: httpx.Response(200, json=body))
    p = Progress(started={"a"})
    c.import_into(p)
    assert p.completed == {"a"} and p.failed == {"b"} and not p.started


def test_import_into_defensive():
    for body in ([], {"data": None}, {"data": {"tasksProgress": "x"}}, {}):
        c = _client(lambda r, b=body: httpx.Response(200, json=b))
        assert c.import_into(Progress()) == Progress()
