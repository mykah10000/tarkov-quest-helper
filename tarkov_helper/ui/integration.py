"""Wires the GUI to background services: game-log watcher, data sync, OCR.

Everything slow runs in plain threads with their own Database connection and
reports back through Qt signals (queued into the GUI thread).
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from tarkov_helper.config import detect_log_root
from tarkov_helper.data.db import Database

if TYPE_CHECKING:
    from tarkov_helper.ui.app import GuiContext

HISTORY_META_KEY = "history_imported"


class _Bridge(QObject):
    sync_done = Signal(object)        # SyncResult
    history_done = Signal(object)     # list[LogEvent]
    status = Signal(str)


class Services:
    def __init__(self, ctx: "GuiContext"):
        self.ctx = ctx
        self.state = ctx.state
        self.db_path = str(self.state.db.path)
        self.bridge = _Bridge()
        self.bridge.sync_done.connect(self._on_sync_done, Qt.ConnectionType.QueuedConnection)
        self.bridge.history_done.connect(self._on_history, Qt.ConnectionType.QueuedConnection)
        self.bridge.status.connect(self.state.message.emit, Qt.ConnectionType.QueuedConnection)
        self.watcher = None
        self._sync_running = False
        self.timer = QTimer()
        self.timer.timeout.connect(self.sync_now)

        s = self.state.hooks
        s["sync_now"] = lambda: self.sync_now(force=True)
        s["detect_log_root"] = self._detect
        s["ocr_profile"] = self.ocr_traders_screen        # Ctrl+Shift+P / "Read from screen"
        s["ocr_profile_calibrated"] = self.ocr_profile    # old per-region reader (fallback)
        s["ocr_traders_file"] = self.ocr_traders_file
        s["ocr_traders_clipboard"] = self.ocr_traders_clipboard
        s["ocr_trader"] = self.ocr_trader
        s["ocr_calibrate"] = self.ocr_calibrate
        self.state.settings_changed.connect(self._restart_watcher)
        self.state.settings_changed.connect(self._restart_timer)

    # ------------------------------------------------------------------ start
    def start(self) -> None:
        self.sync_now()
        self._restart_timer()
        self._restart_watcher()

    def stop(self) -> None:
        self.timer.stop()
        if self.watcher is not None:
            self.watcher.stop()
            self.watcher = None

    # ------------------------------------------------------------------- sync
    def _restart_timer(self) -> None:
        minutes = max(5, int(self.state.settings.prices_refresh_minutes or 15))
        self.timer.start(minutes * 60_000)

    def sync_now(self, force: bool = False) -> None:
        if self._sync_running:
            return
        self._sync_running = True
        settings = self.state.settings
        db_path = self.db_path

        def work():
            from tarkov_helper.data.sync import SyncResult, sync
            db = Database(db_path)
            try:
                res = sync(db, force=force, with_wiki=True, wiki_limit=40,
                           allow_wiki_fallback=not db.has_data(),
                           quest_source=settings.quest_source,
               tasks_refresh_hours=settings.tasks_refresh_hours,
                           prices_refresh_minutes=settings.prices_refresh_minutes)
            except Exception as exc:  # noqa: BLE001
                res = SyncResult(ok=False, messages=[f"sync failed: {exc}"])
            finally:
                db.close()
            self.bridge.sync_done.emit(res)

        self.state.message.emit("Syncing quest and price data…")
        threading.Thread(target=work, name="sync", daemon=True).start()

    def _on_sync_done(self, res) -> None:
        self._sync_running = False
        msg = "; ".join(res.messages) if res.messages else "Data up to date"
        self.state.message.emit(msg)
        if res.ok:
            self.state.load()

    # ------------------------------------------------------------------- logs
    def _log_root(self) -> Path | None:
        s = self.state.settings
        if s.log_root:
            p = Path(s.log_root)
            return p if p.exists() else None
        return detect_log_root()

    def _detect(self):
        root = detect_log_root()
        if root:
            self.state.settings.log_root = str(root)
        return root

    def _restart_watcher(self) -> None:
        from tarkov_helper.tracking.logwatch import LogWatcher
        if self.watcher is not None:
            self.watcher.stop()
            self.watcher = None
        root = self._log_root()
        if root is None:
            self.state.set_log_status("log watcher: EFT Logs folder not found (set it in Settings)")
            return
        self.watcher = LogWatcher(root, callback=self.state.event_received.emit)
        self.watcher.start()
        self.state.set_log_status(f"log watcher: running ({root})")
        if not self.state.db.get_meta(HISTORY_META_KEY):
            self._import_history(root)

    def _import_history(self, root: Path) -> None:
        since = self.state.settings.wipe_date

        def work():
            from tarkov_helper.tracking.logwatch import import_history
            try:
                events = import_history(root, since=since)
            except Exception as exc:  # noqa: BLE001
                self.bridge.status.emit(f"log history import failed: {exc}")
                events = None
            self.bridge.history_done.emit(events)

        threading.Thread(target=work, name="log-history", daemon=True).start()

    def _on_history(self, events) -> None:
        if events is None:
            return
        from tarkov_helper.tracking.progress_sync import apply_event
        changed = sum(1 for ev in events if apply_event(self.state.progress, ev))
        self.state.db.set_meta(HISTORY_META_KEY, self.state.settings.wipe_date)
        self.state._save_progress()
        self.state.message.emit(f"Imported {changed} quest updates from game logs since {self.state.settings.wipe_date}")

    # -------------------------------------------------------------------- OCR
    def _monitor_origin(self) -> tuple[int, int, int, int]:
        """Physical-pixel rect of the screen the game is on (Settings → Game is on screen)."""
        from tarkov_helper.ui import screens
        left, top, w, h = screens.mss_rect(screens.game_screen(self.state.settings))
        return left, top, w, h

    def _grab(self, region=None):
        """Capture with the raid card hidden so it doesn't cover the game UI."""
        from tarkov_helper.tracking.ocr import capture_screen
        card = self.ctx.card
        was_visible = card.isVisible()
        if was_visible:
            card.hide()
            QApplication.processEvents()
            QThreadSleep(120)
        try:
            if region is None:
                left, top, w, h = self._monitor_origin()
                return capture_screen(region=[left, top, w, h])
            return capture_screen(region=region)
        finally:
            if was_visible:
                card.show()

    def ocr_calibrate(self) -> None:
        from tarkov_helper.ui.ocr_dialogs import RegionCalibrationDialog
        left, top, _, _ = self._monitor_origin()
        shot = self._grab()
        initial = {k: [v[0] - left, v[1] - top, v[2], v[3]] for k, v in self.state.settings.ocr_regions.items()}
        dlg = RegionCalibrationDialog(shot, initial=initial, parent=self.ctx.window)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        regions = {k: [v[0] + left, v[1] + top, v[2], v[3]] for k, v in dlg.get_regions().items()}
        self.state.settings.ocr_regions.update(regions)
        self.state.save_settings()
        self.state.message.emit(f"Saved OCR regions: {', '.join(sorted(regions))}")

    # ---- Traders screen: one read for level, money and every trader's LL/lock
    def ocr_traders_screen(self) -> None:
        """Capture the GAME screen (raid card hidden) and read the Traders screen."""
        self._read_traders_image(self._grab_busy())

    def ocr_traders_file(self, path: str | None = None) -> None:
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QFileDialog
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self.ctx.window, "Read the Traders screen from an image", str(_screenshots_dir()),
                "Images (*.png *.jpg *.jpeg *.bmp)")
        if not path:
            return
        img = QImage(path)
        if img.isNull():
            self.state.message.emit(f"Could not open image: {path}")
            return
        self._read_traders_image(_qimage_array(img))

    def ocr_traders_clipboard(self) -> None:
        img = QGuiApplication.clipboard().image()
        if img.isNull():
            self.state.message.emit("The clipboard has no image. Take a screenshot "
                                    "(Win+Shift+S or PrtScn) of the Traders screen first.")
            return
        self._read_traders_image(_qimage_array(img))

    def _grab_busy(self):
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return self._grab()
        finally:
            QGuiApplication.restoreOverrideCursor()

    def _read_traders_image(self, image) -> None:
        from tarkov_helper.tracking.trader_screen import read_traders_screen
        from tarkov_helper.ui.ocr_dialogs import TradersScreenDialog, apply_traders_read
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            read = read_traders_screen(image)
        finally:
            QGuiApplication.restoreOverrideCursor()
        dlg = TradersScreenDialog(read, self.state.profile, image, parent=self.ctx.window)
        self._raise(dlg)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        values = dlg.result_values()
        apply_traders_read(self.state, values)
        n = len([k for k in ("level", "roubles", "dollars", "euros") if k in values]) \
            + len(values["trader_levels"]) + len(values["locked"])
        self.state.message.emit(f"Applied {n} values from the Traders screen")

    def ocr_profile(self) -> None:
        """Old reader: level + roubles from calibrated regions (fallback)."""
        from tarkov_helper.tracking.ocr import read_profile
        from tarkov_helper.ui.ocr_dialogs import OcrConfirmDialog
        regions = self.state.settings.ocr_regions
        if not (regions.get("level") or regions.get("roubles")):
            QMessageBox.information(self.ctx.window, "Calibrate first",
                                    "Open your character/stash screen in game, then use "
                                    "'Calibrate OCR regions' to box your level and roubles.")
            return
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            shot_fn = lambda region: self._grab(region)  # noqa: E731
            result = read_profile(shot_fn, regions)
        finally:
            QGuiApplication.restoreOverrideCursor()
        dlg = OcrConfirmDialog.for_profile(result["level"] or self.state.profile.level,
                                           result["roubles"] if result["roubles"] is not None else self.state.profile.roubles,
                                           parent=self.ctx.window)
        dlg.setWindowTitle(f"Read from screen: level '{result['raw'].get('level', '')}', "
                           f"roubles '{result['raw'].get('roubles', '')}'")
        self._raise(dlg)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            vals = dlg.result_values()
            self.state.update_profile(level=vals["level"], roubles=vals["roubles"])

    def ocr_trader(self) -> None:
        from tarkov_helper.tracking.objective_match import apply_matches, match_lines
        from tarkov_helper.tracking.ocr import read_trader_tasks
        from tarkov_helper.ui.ocr_dialogs import OcrConfirmDialog
        regions = self.state.settings.ocr_regions
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            if regions.get("trader_tasks"):
                lines = read_trader_tasks(self._grab(regions["trader_tasks"]))
            else:
                lines = read_trader_tasks(self._grab())
            done = self.state.progress.completed
            objectives = [o for t in self.state.snapshot.tasks if t.id not in done for o in t.objectives]
            matches = match_lines(lines, objectives)
        finally:
            QGuiApplication.restoreOverrideCursor()
        if not matches:
            self.state.message.emit(f"Trader screen: read {len(lines)} lines, no quest objectives matched. "
                                    "Open a trader's Tasks tab and try again.")
            return
        dlg = OcrConfirmDialog.for_matches(matches, self.state.snapshot, parent=self.ctx.window)
        self._raise(dlg)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            accepted = dlg.result_values()
            changes = apply_matches(self.state.progress, accepted, self.state.snapshot)
            self.state._save_progress()
            self.state.message.emit(f"Applied {len(changes)} updates from the trader screen")

    def _raise(self, dlg: QDialog) -> None:
        dlg.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)


def _screenshots_dir() -> Path:
    """Where the game's own screenshot key saves, if it exists (else Documents)."""
    from PySide6.QtCore import QStandardPaths
    docs = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))
    for base in (docs, Path.home() / "Documents"):
        p = base / "Escape From Tarkov" / "Screenshots"
        if p.is_dir():
            return p
    return docs


def _qimage_array(img):
    from tarkov_helper.ui.ocr_dialogs import qimage_to_array
    return qimage_to_array(img)


def QThreadSleep(ms: int) -> None:
    from PySide6.QtCore import QThread
    QThread.msleep(ms)


def wire(ctx: "GuiContext", start: bool = True) -> Services:
    services = Services(ctx)
    ctx.app.aboutToQuit.connect(services.stop)
    if start:
        services.start()
    return services
