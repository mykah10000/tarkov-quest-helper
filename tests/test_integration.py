"""End-to-end: GUI + services with fixture data, synthetic logs, faked sync and OCR."""
import os
import shutil
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tarkov_helper.config import Settings, save_settings  # noqa: E402
from tarkov_helper.data.db import Database  # noqa: E402
from tarkov_helper.models import LogEvent  # noqa: E402


def _pump(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_gui_with_services(tmp_path, snapshot, log_root, monkeypatch):
    db_path = tmp_path / "t.db"
    db = Database(db_path)
    db.save_snapshot(snapshot)
    db.close()
    logs = tmp_path / "Logs"
    shutil.copytree(log_root, logs)
    settings_path = tmp_path / "settings.json"
    save_settings(Settings(log_root=str(logs)), settings_path)

    import tarkov_helper.data.sync as sync_mod
    from tarkov_helper.data.sync import SyncResult
    monkeypatch.setattr(sync_mod, "sync", lambda db, **kw: SyncResult(ok=True, used_cache=True, messages=["cached"]))

    from tarkov_helper.ui.app import build_gui
    from tarkov_helper.ui.integration import wire
    ctx = build_gui(str(db_path), str(settings_path), register_hotkeys=False, with_tray=False)
    try:
        services = wire(ctx)
        state = ctx.state
        assert state.route, "route should be planned from fixture data"
        # history import from synthetic logs: Debut completed, Checking started, Picnic failed
        assert _pump(lambda: "t_debut" in state.progress.completed)
        assert "t_picnic" in state.progress.failed
        assert state.db.get_meta("history_imported")
        assert "running" in state.log_status

        # live event through the watcher callback path (queued signal)
        state.event_received.emit(LogEvent("map_loaded", "2026-12-10T15:00:00", {"location": "Woods", "map": "woods"}))
        assert _pump(lambda: state.current_map == "woods")

        # raid card toggle (the hotkey handler calls card.toggle)
        ctx.card.show_card() if hasattr(ctx.card, "show_card") else ctx.card.show()
        ctx.card.toggle()
        assert not ctx.card.isVisible()
        ctx.card.toggle()
        assert ctx.card.isVisible()

        # OCR trader path with a faked capture + OCR
        import tarkov_helper.tracking.ocr as ocr
        import tarkov_helper.ui.ocr_dialogs as dialogs
        monkeypatch.setattr(ocr, "capture_screen", lambda region=None, monitor=1: __import__("numpy").zeros((10, 10, 3), "uint8"))
        monkeypatch.setattr(ocr, "read_trader_tasks", lambda img, regions=None, engine=None:
                            ["Hand over the found in raid item: Salewa first aid kit 2/3"])
        monkeypatch.setattr(services, "_monitor_origin", lambda: (0, 0, 10, 10))
        monkeypatch.setattr(dialogs.OcrConfirmDialog, "exec", lambda self: 1)
        services.ocr_trader()
        assert state.progress.item_have.get("i_salewa") == 2
    finally:
        services.stop()
        ctx.card.hide()
        ctx.window.close_to_tray = False
        ctx.window.close()
        ctx.state.db.close()
