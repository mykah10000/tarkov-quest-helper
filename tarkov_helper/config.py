"""App settings (data/settings.json) and EFT log-folder detection. Owner: tracking worker."""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from tarkov_helper.models import _Serializable

DEFAULT_SETTINGS_PATH = Path("data/settings.json")


@dataclass
class Settings(_Serializable):
    log_root: str = ""                       # EFT "Logs" folder; "" = auto-detect
    game_mode: str = "regular"
    quest_source: str = "wiki"               # "wiki" (Fandom Quests page, primary) | "tarkov.dev"
    tasks_refresh_hours: int = 24
    prices_refresh_minutes: int = 15
    route_length: int = 10
    route_active_only: bool = True   # plan the quests you've accepted first
    hotkeys: dict[str, str] = field(default_factory=lambda: {
        "toggle_raid_card": "Ctrl+Shift+H",
        "ocr_profile": "Ctrl+Shift+P",
        "ocr_trader": "Ctrl+Shift+T",
        "toggle_guide": "Ctrl+Shift+G",
    })
    ocr_regions: dict[str, list[int]] = field(default_factory=dict)  # name -> [x, y, w, h] in screen px
    ocr_monitor: int = 1                     # legacy; OCR now captures game_screen
    game_screen: str = ""                    # QScreen name the game runs on; "" = primary
    raid_card_screen: str = ""               # "" = same as game screen
    main_window_screen: str = ""             # "" = a monitor other than the game's, if any
    main_window_geometry: list[int] = field(default_factory=list)
    guide_geometry: list[int] = field(default_factory=list)   # [] = right half of the game screen
    guide_opacity: float = 0.95
    minimize_to_tray: bool = False           # closing the window hides it instead of quitting
    raid_card_geometry: list[int] = field(default_factory=list)   # [] = top-left of the raid card screen
    raid_card_click_through: bool = False
    raid_card_opacity: float = 0.85
    tarkovtracker_token: str = ""
    tarkovtracker_base_url: str = "https://api.tarkovtracker.org"
    tarkov_market_key: str = ""
    players_lookup_enabled: bool = False     # sends account id to players.tarkov.dev; off by default
    wipe_date: str = "2025-11-15"            # log sessions older than this are ignored for history import


def load_settings(path: Path = DEFAULT_SETTINGS_PATH) -> Settings:
    """Load settings; missing file/keys -> defaults, unknown keys ignored."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Settings()
    if not isinstance(data, dict):
        return Settings()
    try:
        settings = Settings.from_dict(data)
    except (TypeError, ValueError, AttributeError):
        return Settings()
    settings.hotkeys = {**Settings().hotkeys, **(settings.hotkeys or {})}   # new hotkeys get defaults
    return settings


def save_settings(settings: Settings, path: Path = DEFAULT_SETTINGS_PATH) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings.to_dict(), indent=2), encoding="utf-8")


_UNINSTALL = r"SOFTWARE\{wow}Microsoft\Windows\CurrentVersion\Uninstall\{name}"
REGISTRY_SUBKEYS = [
    _UNINSTALL.format(wow="WOW6432Node\\", name="EscapeFromTarkov"),
    _UNINSTALL.format(wow="", name="EscapeFromTarkov"),
    _UNINSTALL.format(wow="WOW6432Node\\", name="Steam App 3932890"),
    _UNINSTALL.format(wow="", name="Steam App 3932890"),
]


def read_install_location(subkey: str) -> str | None:
    """Read HKLM\\<subkey> 'InstallLocation' (read-only). None if unavailable."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, "InstallLocation")
        return str(value) if value else None
    except OSError:
        return None


def detect_log_root(reader: Callable[[str], str | None] = read_install_location) -> Path | None:
    """Find <install>/Logs (or <install>/build/Logs) via the registry
    (Uninstall\\EscapeFromTarkov, or 'Steam App 3932890'). Read-only.
    ``reader`` maps a HKLM subkey to its InstallLocation (injectable for tests)."""
    for subkey in REGISTRY_SUBKEYS:
        try:
            install = reader(subkey)
        except OSError:
            install = None
        if not install:
            continue
        base = Path(install.strip().strip('"'))
        for candidate in (base / "Logs", base / "build" / "Logs"):
            if candidate.is_dir():
                return candidate
    return None
