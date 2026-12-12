"""EFT log tailing (read-only). Owner: tracking worker."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from tarkov_helper.models import LogEvent


def parse_notifications(text: str) -> list[LogEvent]: raise NotImplementedError
def parse_application(text: str) -> list[LogEvent]: raise NotImplementedError
def newest_session_dir(log_root: Path) -> Path | None: raise NotImplementedError


class LogWatcher:
    def __init__(self, log_root: Path, callback: Callable[[LogEvent], None], poll_interval: float = 2.0):
        raise NotImplementedError
    def poll_once(self) -> list[LogEvent]: raise NotImplementedError
    def start(self) -> None: raise NotImplementedError
    def stop(self) -> None: raise NotImplementedError
