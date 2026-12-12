"""App settings (data/settings.json) and EFT log-folder detection. Owner: tracking worker."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from tarkov_helper.models import _Serializable

DEFAULT_SETTINGS_PATH = Path("data/settings.json")


@dataclass
class Settings(_Serializable):
    log_root: str = ""                       # EFT "Logs" folder; "" = auto-detect
    game_mode: str = "regular"
    tasks_refresh_hours: int = 24
    prices_refresh_minutes: int = 15
    route_length: int = 10
    hotkeys: dict[str, str] = field(default_factory=lambda: {
        "toggle_raid_card": "Ctrl+Shift+H",
        "ocr_profile": "Ctrl+Shift+P",
        "ocr_trader": "Ctrl+Shift+T",
    })
    ocr_regions: dict[str, list[int]] = field(default_factory=dict)  # name -> [x, y, w, h] in screen px
    ocr_monitor: int = 1
    raid_card_geometry: list[int] = field(default_factory=lambda: [40, 40, 380, 520])
    raid_card_click_through: bool = False
    raid_card_opacity: float = 0.85
    tarkovtracker_token: str = ""
    tarkovtracker_base_url: str = "https://api.tarkovtracker.org"
    tarkov_market_key: str = ""
    players_lookup_enabled: bool = False     # sends account id to players.tarkov.dev; off by default


def load_settings(path: Path = DEFAULT_SETTINGS_PATH) -> Settings:
    raise NotImplementedError


def save_settings(settings: Settings, path: Path = DEFAULT_SETTINGS_PATH) -> None:
    raise NotImplementedError


def detect_log_root() -> Path | None:
    """Find <install>/Logs (or <install>/build/Logs) via the registry
    (Uninstall\\EscapeFromTarkov, or 'Steam App 3932890'). Read-only."""
    raise NotImplementedError
