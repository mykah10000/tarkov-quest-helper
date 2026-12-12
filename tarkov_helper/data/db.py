"""SQLite storage. Static data is stored as JSON blobs per row (keeps the schema
stable while tarkov.dev evolves); player state lives in small tables.

Usage:
    db = Database("data/tarkov.db")
    db.save_snapshot(snapshot)
    snap = db.load_snapshot()
    db.save_profile(profile); db.load_profile()
    db.save_progress(progress); db.load_progress()
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from tarkov_helper.models import (
    Item, MapInfo, Profile, Progress, Snapshot, Task, WikiInfo,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, name TEXT, trader TEXT, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS items (id TEXT PRIMARY KEY, name TEXT, data TEXT NOT NULL, updated TEXT);
CREATE TABLE IF NOT EXISTS maps (normalized_name TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS wiki (task_id TEXT PRIMARY KEY, data TEXT NOT NULL, fetched TEXT);
CREATE TABLE IF NOT EXISTS profile (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS progress (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS event_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, kind TEXT, data TEXT);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path = "data/tarkov.db"):
        self.path = Path(path)
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---- meta ---------------------------------------------------------------
    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
        self.conn.commit()

    def delete_meta(self, key: str) -> None:
        self.conn.execute("DELETE FROM meta WHERE key=?", (key,))
        self.conn.commit()

    # ---- static data --------------------------------------------------------
    def save_tasks(self, tasks: Iterable[Task]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM tasks")
            self.conn.executemany(
                "INSERT INTO tasks(id, name, trader, data) VALUES (?, ?, ?, ?)",
                [(t.id, t.name, t.trader, json.dumps(t.to_dict())) for t in tasks],
            )
            self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('tasks_updated', ?)", (_now(),))

    def save_items(self, items: Iterable[Item]) -> None:
        """Upsert items (prices refresh more often than tasks)."""
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO items(id, name, data, updated) VALUES (?, ?, ?, ?)",
                [(i.id, i.name, json.dumps(i.to_dict()), i.updated or _now()) for i in items],
            )
            self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('prices_updated', ?)", (_now(),))

    def save_maps(self, maps: Iterable[MapInfo]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM maps")
            self.conn.executemany(
                "INSERT INTO maps(normalized_name, data) VALUES (?, ?)",
                [(m.normalized_name, json.dumps(m.to_dict())) for m in maps],
            )

    def save_snapshot(self, snap: Snapshot) -> None:
        self.save_tasks(snap.tasks)
        self.save_items(snap.items)
        self.save_maps(snap.maps)
        self.set_meta("game_mode", snap.game_mode)
        self.set_meta("fetched", snap.fetched or _now())
        self.set_meta("flea_min_level", str(snap.flea_min_level))
        self.set_meta("traders", json.dumps(snap.traders))

    def load_tasks(self) -> list[Task]:
        return [Task.from_dict(json.loads(r[0])) for r in self.conn.execute("SELECT data FROM tasks")]

    def load_items(self) -> list[Item]:
        return [Item.from_dict(json.loads(r[0])) for r in self.conn.execute("SELECT data FROM items")]

    def load_maps(self) -> list[MapInfo]:
        return [MapInfo.from_dict(json.loads(r[0])) for r in self.conn.execute("SELECT data FROM maps")]

    def load_snapshot(self) -> Snapshot:
        return Snapshot(
            game_mode=self.get_meta("game_mode", "regular") or "regular",
            fetched=self.get_meta("fetched", "") or "",
            flea_min_level=int(self.get_meta("flea_min_level", "15") or 15),
            tasks=self.load_tasks(),
            items=self.load_items(),
            maps=self.load_maps(),
            traders=json.loads(self.get_meta("traders", "[]") or "[]"),
        )

    def count(self, table: str) -> int:
        """Row count of tasks/items/maps/wiki (cheap; no JSON decoding)."""
        if table not in ("tasks", "items", "maps", "wiki"):
            raise ValueError(table)
        return self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def has_data(self) -> bool:
        return self.conn.execute("SELECT 1 FROM tasks LIMIT 1").fetchone() is not None

    # ---- wiki ---------------------------------------------------------------
    def save_wiki(self, info: WikiInfo) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO wiki(task_id, data, fetched) VALUES (?, ?, ?)",
                (info.task_id, json.dumps(info.to_dict()), info.fetched or _now()),
            )

    def load_wiki(self, task_id: str) -> WikiInfo | None:
        row = self.conn.execute("SELECT data FROM wiki WHERE task_id=?", (task_id,)).fetchone()
        return WikiInfo.from_dict(json.loads(row[0])) if row else None

    def load_all_wiki(self) -> dict[str, WikiInfo]:
        return {
            w.task_id: w
            for w in (WikiInfo.from_dict(json.loads(r[0])) for r in self.conn.execute("SELECT data FROM wiki"))
        }

    # ---- player state -------------------------------------------------------
    def save_profile(self, profile: Profile) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO profile VALUES ('profile', ?)", (json.dumps(profile.to_dict()),))

    def load_profile(self) -> Profile:
        row = self.conn.execute("SELECT value FROM profile WHERE key='profile'").fetchone()
        return Profile.from_dict(json.loads(row[0])) if row else Profile()

    def save_progress(self, progress: Progress) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO progress VALUES ('progress', ?)", (json.dumps(progress.to_dict()),))

    def load_progress(self) -> Progress:
        row = self.conn.execute("SELECT value FROM progress WHERE key='progress'").fetchone()
        return Progress.from_dict(json.loads(row[0])) if row else Progress()

    def log_event(self, kind: str, data: dict, ts: str | None = None) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO event_log(ts, kind, data) VALUES (?, ?, ?)", (ts or _now(), kind, json.dumps(data))
            )
