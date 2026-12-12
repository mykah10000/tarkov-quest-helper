"""Optional TarkovTracker sync (token API). Owner: tracking worker."""
from __future__ import annotations

from typing import Any

import httpx

from tarkov_helper.models import Progress

USER_AGENT = "tarkov-quest-helper/0.1"
LEGACY_BASE_URL = "https://tarkovtracker.io/api/v2"


class TarkovTrackerClient:
    def __init__(self, token: str, base_url: str = "https://api.tarkovtracker.org",
                 transport: httpx.BaseTransport | None = None, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
            transport=transport,
            timeout=timeout,
        )

    def close(self) -> None:
        self._client.close()

    def get_progress(self) -> dict:
        r = self._client.get("/progress")
        r.raise_for_status()
        data = r.json()
        return data if isinstance(data, dict) else {}

    def set_task(self, task_id: str, state: str) -> None:
        if state not in ("completed", "uncompleted", "failed"):
            raise ValueError(f"invalid task state: {state}")
        r = self._client.post(f"/progress/task/{task_id}", json={"state": state})
        r.raise_for_status()

    def set_level(self, level: int) -> None:
        r = self._client.post(f"/progress/level/{int(level)}")
        r.raise_for_status()

    def import_into(self, progress: Progress) -> Progress:
        """Merge remote task completion/failed flags into ``progress`` (in place)."""
        payload = self.get_progress()
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        rows: Any = data.get("tasksProgress")
        if rows is None:
            rows = data.get("tasks", [])
        if isinstance(rows, dict):
            rows = [{"id": k, **v} if isinstance(v, dict) else {"id": k, "complete": bool(v)} for k, v in rows.items()]
        if not isinstance(rows, list):
            return progress
        for row in rows:
            if not isinstance(row, dict):
                continue
            tid = row.get("id") or row.get("taskId")
            if not tid:
                continue
            tid = str(tid)
            if row.get("complete") or row.get("completed"):
                progress.completed.add(tid)
                progress.started.discard(tid)
                progress.failed.discard(tid)
            elif row.get("failed"):
                if tid not in progress.completed:
                    progress.failed.add(tid)
                    progress.started.discard(tid)
        return progress
