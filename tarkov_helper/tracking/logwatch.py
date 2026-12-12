"""EFT log tailing (read-only). Owner: tracking worker.

Files are only ever opened for reading ('rb'); nothing is written or locked.
Account ids found in logs are carried in event data but never logged or printed.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Callable

from tarkov_helper.models import LOG_LOCATION_TO_MAP, LogEvent

_LINE_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}(?:\.\d+)?)(?: [+-]\d{2}:\d{2})?\|"
)
_GOT_RE = re.compile(r"Got notification \| (\w+)")
_MODE_RE = re.compile(r"Session mode: (\w+)")
_LOC_RE = re.compile(r"TRACE-NetworkGameCreate.*?Location: ([^,\s']+)")
_PROFILE_RE = re.compile(r"SelectProfile ProfileId:\S+ AccountId:(\S+)")
_QUEST_TYPES = {10: "quest_started", 11: "quest_failed", 12: "quest_completed"}
_SESSION_DIR_RE = re.compile(r"^log_(\d{4})\.(\d{2})\.(\d{2})_")


def _iso(line_match: re.Match) -> str:
    return f"{line_match.group(1)}T{line_match.group(2)}"


def _location_event(ts: str, kind: str, location: str) -> LogEvent:
    return LogEvent(kind, ts, {"location": location, "map": LOG_LOCATION_TO_MAP.get(location.lower())})


class _NotificationParser:
    """Incremental parser; feed complete lines. JSON blocks may span feeds."""

    def __init__(self) -> None:
        self._ts: str | None = None
        self._type: str | None = None
        self._buf: list[str] = []

    def feed_line(self, line: str) -> list[LogEvent]:
        line = line.rstrip("\r\n")
        out: list[LogEvent] = []
        m = _LINE_RE.match(line)
        if m:
            out.extend(self._finish())  # a new log line ends any unterminated block
            g = _GOT_RE.search(line)
            if g:
                self._ts, self._type, self._buf = _iso(m), g.group(1), []
            return out
        if self._type is None:
            return out
        self._buf.append(line)
        if line == "}":
            out.extend(self._finish())
        return out

    def flush(self) -> list[LogEvent]:
        return self._finish()

    def _finish(self) -> list[LogEvent]:
        ts, ntype, buf = self._ts, self._type, self._buf
        self._ts = self._type = None
        self._buf = []
        if ts is None or ntype is None or not buf:
            return []
        try:
            obj = json.loads("\n".join(buf))
        except ValueError:
            return []
        return _notification_events(ts, ntype, obj) if isinstance(obj, dict) else []


def _notification_events(ts: str, ntype: str, obj: dict) -> list[LogEvent]:
    try:
        if ntype == "RagfairOfferSold":
            item = obj.get("handbookId")
            if not item:
                return []
            return [LogEvent("flea_sold", ts, {"item_id": str(item), "count": int(obj.get("count", 1) or 1), "roubles": 0})]
        if ntype == "UserMatchOver":
            loc = obj.get("location")
            return [_location_event(ts, "raid_over", str(loc))] if loc else []
        msg = obj.get("message")
        if isinstance(msg, dict):
            kind = _QUEST_TYPES.get(msg.get("type"))
            tpl = str(msg.get("templateId") or "").split()
            if kind and tpl:
                return [LogEvent(kind, ts, {"task_id": tpl[0]})]
    except (TypeError, ValueError):
        pass
    return []


class _ApplicationParser:
    def feed_line(self, line: str) -> list[LogEvent]:
        m = _LINE_RE.match(line)
        if not m:
            return []
        ts = _iso(m)
        mode = _MODE_RE.search(line)
        if mode:
            return [LogEvent("session_mode", ts, {"mode": mode.group(1)})]
        prof = _PROFILE_RE.search(line)
        if prof:
            return [LogEvent("session_profile", ts, {"account_id": prof.group(1)})]
        loc = _LOC_RE.search(line)
        if loc:
            return [_location_event(ts, "map_loaded", loc.group(1))]
        return []

    def flush(self) -> list[LogEvent]:
        return []


def _parse(parser, text: str) -> list[LogEvent]:
    events: list[LogEvent] = []
    for line in text.splitlines():
        events.extend(parser.feed_line(line))
    events.extend(parser.flush())
    return events


def parse_notifications(text: str) -> list[LogEvent]:
    return _parse(_NotificationParser(), text)


def parse_application(text: str) -> list[LogEvent]:
    return _parse(_ApplicationParser(), text)


# --------------------------------------------------------------------------- #
# Session folders
# --------------------------------------------------------------------------- #
def _session_dirs(log_root: Path) -> list[Path]:
    try:
        return sorted(
            (p for p in Path(log_root).iterdir() if p.is_dir() and p.name.startswith("log_")),
            key=lambda p: p.name,
        )
    except OSError:
        return []


def newest_session_dir(log_root: Path) -> Path | None:
    dirs = _session_dirs(log_root)
    return dirs[-1] if dirs else None


def _file_role(path: Path) -> str | None:
    name = path.name.lower()
    if not name.endswith(".log"):
        return None
    if "application" in name:
        return "application"
    if "notifications" in name:
        return "notifications"
    return None


def _session_files(session: Path) -> list[tuple[Path, str]]:
    try:
        files = sorted(session.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    out = []
    for f in files:
        role = _file_role(f)
        if role and f.is_file():
            out.append((f, role))
    return out


def _read_text(path: Path) -> str:
    try:
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _merge_session(session: Path) -> list[LogEvent]:
    """Events of one whole session, in time order, quest events tagged with mode."""
    app: list[LogEvent] = []
    notif: list[LogEvent] = []
    for f, role in _session_files(session):
        text = _read_text(f)
        (app if role == "application" else notif).extend(
            parse_application(text) if role == "application" else parse_notifications(text)
        )
    merged = sorted(app + notif, key=lambda e: e.timestamp)  # stable: app first on ties
    mode = None
    for e in merged:
        if e.kind == "session_mode":
            mode = e.data.get("mode")
        else:
            e.data["session_mode"] = mode
    return merged


def import_history(log_root: Path, since: str) -> list[LogEvent]:
    """Quest events from Regular-mode sessions dated >= ``since`` (YYYY-MM-DD)."""
    out: list[LogEvent] = []
    for session in _session_dirs(log_root):
        m = _SESSION_DIR_RE.match(session.name)
        if not m or f"{m.group(1)}-{m.group(2)}-{m.group(3)}" < since[:10]:
            continue
        for e in _merge_session(session):
            if e.kind.startswith("quest_") and str(e.data.get("session_mode")).lower() == "regular":
                out.append(e)
    return out


# --------------------------------------------------------------------------- #
# Watcher
# --------------------------------------------------------------------------- #
class LogWatcher:
    def __init__(self, log_root: Path, callback: Callable[[LogEvent], None], poll_interval: float = 2.0):
        self.log_root = Path(log_root)
        self.callback = callback
        self.poll_interval = poll_interval
        self.mode: str | None = None
        self._session: Path | None = None
        self._offsets: dict[Path, int] = {}
        self._parsers: dict[Path, object] = {}
        self._initialized = False
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # -- internals -------------------------------------------------------- #
    def _init_baseline(self, session: Path) -> None:
        """Skip existing content; only recover the current session mode."""
        for f, role in _session_files(session):
            try:
                self._offsets[f] = f.stat().st_size
            except OSError:
                continue
            if role == "application":
                for e in parse_application(_read_text(f)):
                    if e.kind == "session_mode":
                        self.mode = e.data.get("mode")

    def _read_new(self, path: Path, role: str) -> list[LogEvent]:
        try:
            size = path.stat().st_size
        except OSError:
            return []
        offset = self._offsets.get(path, 0)
        if size < offset:  # truncated / replaced
            offset = 0
            self._parsers.pop(path, None)
        if size == offset:
            self._offsets[path] = offset
            return []
        try:
            with open(path, "rb") as fh:
                fh.seek(offset)
                raw = fh.read(size - offset)
        except OSError:
            return []
        cut = raw.rfind(b"\n")
        if cut < 0:
            return []  # no complete line yet; retry next poll
        self._offsets[path] = offset + cut + 1
        parser = self._parsers.get(path)
        if parser is None:
            parser = self._parsers[path] = _ApplicationParser() if role == "application" else _NotificationParser()
        events: list[LogEvent] = []
        for line in raw[: cut + 1].decode("utf-8", errors="replace").splitlines():
            events.extend(parser.feed_line(line))
        return events

    def _finalize(self, events: list[LogEvent]) -> list[LogEvent]:
        out = []
        for e in events:
            if e.kind == "session_mode":
                self.mode = e.data.get("mode")
                out.append(e)
                continue
            e.data["session_mode"] = self.mode
            if e.kind.startswith("quest_") and str(self.mode).lower() == "pve":
                continue
            out.append(e)
        return out

    # -- public ----------------------------------------------------------- #
    def poll_once(self) -> list[LogEvent]:
        with self._lock:
            session = newest_session_dir(self.log_root)
            if session is None:
                return []
            if not self._initialized:
                self._initialized = True
                self._session = session
                self._init_baseline(session)
                return []
            if session != self._session:
                self._session = session
                self.mode = None
                self._offsets.clear()
                self._parsers.clear()
            app_events: list[LogEvent] = []
            notif_events: list[LogEvent] = []
            for f, role in _session_files(session):
                (app_events if role == "application" else notif_events).extend(self._read_new(f, role))
            # application first so the session mode is known before quest events
            return self._finalize(app_events + notif_events)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                for e in self.poll_once():
                    try:
                        self.callback(e)
                    except Exception:
                        pass
            except Exception:
                pass
            self._stop.wait(self.poll_interval)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.poll_once()  # baseline: skip existing content
        self._thread = threading.Thread(target=self._run, name="LogWatcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
            self._thread = None
