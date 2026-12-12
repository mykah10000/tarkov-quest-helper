"""GUI entry point: run_gui(db_path, settings_path). Owner: UI worker."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from tarkov_helper.config import Settings
from tarkov_helper.data.db import Database
from tarkov_helper.ui.guide_window import GuideWindow
from tarkov_helper.ui.hotkeys import GlobalHotkeys
from tarkov_helper.ui.main_window import MainWindow
from tarkov_helper.ui.raid_card import RaidCard
from tarkov_helper.ui.state import AppState
from tarkov_helper.ui.style import apply_style, make_app_icon


@dataclass
class GuiContext:
    app: QApplication
    state: AppState
    window: MainWindow
    card: RaidCard
    guide: GuideWindow
    hotkeys: GlobalHotkeys
    tray: QSystemTrayIcon | None
    quit_action: Any = None
    services: Any = None


def _load_settings(settings_path: Path) -> Settings:
    try:
        from tarkov_helper.config import load_settings
        return load_settings(settings_path)
    except NotImplementedError:
        return Settings()
    except Exception:
        return Settings()


def _make_media(db_path):
    """MediaStore next to the database (cache dir: <db dir>/cache); None if it can't be created."""
    if str(db_path) == ":memory:":
        return None
    try:
        from tarkov_helper.data.media import MediaStore
        return MediaStore(cache_dir=Path(db_path).parent / "cache")
    except Exception:  # noqa: BLE001 - guides are optional (e.g. ":memory:" paths, stub store)
        return None


def build_gui(db_path="data/tarkov.db", settings_path="data/settings.json", *,
              register_hotkeys: bool = True, with_tray: bool = True, **state_kwargs) -> GuiContext:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Tarkov Quest Helper")
    app.setQuitOnLastWindowClosed(False)
    apply_style(app)
    icon = make_app_icon()
    app.setWindowIcon(icon)

    settings_path = Path(settings_path)
    db = Database(db_path)
    settings = _load_settings(settings_path)
    state = AppState(db, settings, settings_path, **state_kwargs)
    state.media = _make_media(db_path)
    state.load()

    window = MainWindow(state)
    card = RaidCard(state)
    guide = GuideWindow(state)
    window.raid_card_requested.connect(card.show_card)
    window.guide_requested.connect(guide.show_guide)

    hotkeys = GlobalHotkeys(app)
    hotkeys.registration_failed.connect(
        lambda name, text, why: state.message.emit(f"Hotkey {text or name} not registered: {why}"))

    def on_hotkey(name: str) -> None:
        if name == "toggle_raid_card":
            card.toggle()
        elif name == "toggle_guide":
            guide.toggle()
        elif name in ("ocr_profile", "ocr_trader"):
            state.request(name)
    hotkeys.triggered.connect(on_hotkey)
    state.settings_changed.connect(lambda: hotkeys.register_all(state.settings.hotkeys))
    if register_hotkeys:
        hotkeys.register_all(settings.hotkeys)

    tray = None
    quit_action = None
    if with_tray and QSystemTrayIcon.isSystemTrayAvailable():
        tray = QSystemTrayIcon(icon, app)
        menu = QMenu()
        menu.addAction("Show window", window.show_and_raise)
        menu.addAction("Toggle raid card", card.toggle)
        menu.addAction("Toggle quest guide", guide.toggle)
        _add_screen_menus(menu, window, card, state)
        quit_action = menu.addAction("Quit")
        quit_action.triggered.connect(lambda: _quit(ctx))
        tray.setContextMenu(menu)
        tray.setToolTip("Tarkov Quest Helper")
        tray.activated.connect(lambda reason: window.show_and_raise()
                               if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        tray.show()
        window.close_to_tray = True
        state._tray_menu = menu  # keep alive

    ctx = GuiContext(app, state, window, card, guide, hotkeys, tray, quit_action)

    # ===================== integration hooks (lead plugs in here) =====================
    # 1. Log watcher (runs in its own thread). Post events to the GUI thread safely:
    #       watcher = LogWatcher(Path(settings.log_root) or detect_log_root(),
    #                            callback=state.event_received.emit)   # queued -> handle_log_event
    #       watcher.start();  state.set_log_status("log watcher: running")
    #    Stop it in `_quit` / app.aboutToQuit.
    # 2. Sync timer: QTimer calling data.sync.sync(db) (prices_only=True every
    #    settings.prices_refresh_minutes, full every tasks_refresh_hours), then state.load().
    #    Also set state.hooks["sync_now"] = lambda: ...
    # 3. OCR handlers: state.hooks["ocr_profile"], ["ocr_trader"], ["ocr_calibrate"]
    #    (hotkeys ocr_profile/ocr_trader call state.request(name) -> the same hooks).
    # 4. Log-folder auto-detect: state.hooks["detect_log_root"] = config.detect_log_root
    #    (the Settings tab falls back to calling it directly when no hook is set).
    # ===================================================================================
    return ctx


def _quit(ctx: GuiContext) -> None:
    if getattr(ctx, "_quitting", False):
        return
    ctx._quitting = True
    if ctx.card.isVisible():
        ctx.card.remember_geometry()
    if ctx.guide.isVisible():
        ctx.guide.remember_geometry()
    ctx.state.save_settings()
    ctx.hotkeys.close()
    ctx.window.close_to_tray = False
    if ctx.tray is not None:
        ctx.tray.hide()
    ctx.app.quit()


def _add_screen_menus(menu, window, card, state) -> None:
    from tarkov_helper.ui import screens
    card_menu = menu.addMenu("Move raid card to")
    win_menu = menu.addMenu("Move main window to")

    def rebuild() -> None:
        card_menu.clear()
        win_menu.clear()
        for i, sc in enumerate(screens.screens(), 1):
            label = f"Display {i}: {screens.describe(sc)}"

            def move_card(_=False, sc=sc):
                state.settings.raid_card_screen = sc.name()
                state.settings.raid_card_geometry = []
                card.apply_settings()
                card.show_card()
                card.remember_geometry()
            card_menu.addAction(label, move_card)
            win_menu.addAction(label, lambda _=False, sc=sc: (window.show_and_raise(), window.move_to_screen(sc)))
    menu.aboutToShow.connect(rebuild)
    rebuild()


def _allow_ctrl_c(ctx) -> None:
    """Ctrl+C in the console quits cleanly (Qt's event loop otherwise swallows it)."""
    import signal
    from PySide6.QtCore import QTimer
    signal.signal(signal.SIGINT, lambda *_: _quit(ctx))
    timer = QTimer(ctx.app)
    timer.timeout.connect(lambda: None)   # wake the Python interpreter so it can run the handler
    timer.start(250)
    ctx.app._sigint_timer = timer


def run_gui(db_path="data/tarkov.db", settings_path="data/settings.json") -> int:
    ctx = build_gui(db_path, settings_path)
    ctx.app.aboutToQuit.connect(ctx.hotkeys.close)
    ctx.window.quit_requested.connect(lambda: _quit(ctx))
    _allow_ctrl_c(ctx)
    from tarkov_helper.ui.integration import wire
    ctx.services = wire(ctx)
    ctx.window.show()
    code = ctx.app.exec()
    ctx.state.db.close()
    return code
