"""Shared application state for the GUI. Owner: UI worker.

AppState is a QObject holding everything the tabs render. All mutations go
through its methods so they are persisted to the database and the route /
FIR / shopping lists are recomputed. The planner/market functions are
injectable (constructor kwargs) so tests can use fakes; when left as None the
real functions are looked up lazily at call time.
"""
from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal

from tarkov_helper.config import Settings
from tarkov_helper.models import (
    FirLine, LogEvent, Profile, Progress, RaidPlan, ShoppingLine, Snapshot, WikiInfo,
)

TASK_STATUSES = ("none", "active", "complete", "failed")

# Names of hooks the lead may plug in (state.hooks[name] = callable).
HOOK_NAMES = ("ocr_profile", "ocr_trader", "ocr_calibrate", "detect_log_root", "sync_now")


def _default_plan_route(*a, **kw):
    from tarkov_helper.planner import router
    return router.plan_route(*a, **kw)


def _default_build_fir(*a, **kw):
    from tarkov_helper.planner import fir
    return fir.build_fir_checklist(*a, **kw)


def _default_build_shopping(*a, **kw):
    from tarkov_helper.market import shopping
    return shopping.build_shopping_list(*a, **kw)


class AppState(QObject):
    data_changed = Signal()          # snapshot / route / fir / shopping recomputed
    progress_changed = Signal()      # progress or profile changed
    route_changed = Signal()
    map_changed = Signal(str)
    current_raid_changed = Signal(int)
    message = Signal(str)
    log_status_changed = Signal(str)
    settings_changed = Signal()

    # Thread-safe entry: emit from any thread (queued into the GUI thread).
    event_received = Signal(object)

    # Requests the profile/settings tabs raise; lead connects or sets state.hooks.
    ocr_profile_requested = Signal()
    ocr_trader_requested = Signal()
    ocr_calibrate_requested = Signal()
    detect_log_root_requested = Signal()
    sync_requested = Signal()

    def __init__(self, db, settings: Settings, settings_path=None, *,
                 plan_route: Callable | None = None,
                 build_fir: Callable | None = None,
                 build_shopping: Callable | None = None,
                 parent: QObject | None = None):
        super().__init__(parent)
        self.db = db
        self.settings = settings
        self.settings_path = settings_path
        self._plan_route = plan_route or _default_plan_route
        self._build_fir = build_fir or _default_build_fir
        self._build_shopping = build_shopping or _default_build_shopping

        self.snapshot: Snapshot = Snapshot()
        self.wiki: dict[str, WikiInfo] = {}
        self.profile: Profile = Profile()
        self.progress: Progress = Progress()
        self.route: list[RaidPlan] = []
        self.fir: list[FirLine] = []
        self.shopping: list[ShoppingLine] = []
        self.current_map: str | None = None
        self.current_raid_index: int = 0
        self.log_status: str = "log watcher: not started"
        self.step_checks: set[tuple[int, int]] = set()   # (raid.index, step idx) for steps without objective
        self.hooks: dict[str, Callable[[], Any]] = {}
        self.media = None   # data.media.MediaStore (set by build_gui; None = guides unavailable)

        self.event_received.connect(self.handle_log_event, Qt.ConnectionType.QueuedConnection)

    # ------------------------------------------------------------------ load
    def load(self) -> None:
        self.snapshot = self.db.load_snapshot()
        try:
            self.wiki = self.db.load_all_wiki()
        except Exception:
            self.wiki = {}
        self.profile = self.db.load_profile()
        self.progress = self.db.load_progress()
        self.replan()

    def replan(self) -> None:
        """Recompute route, FIR checklist and shopping list (never raises)."""
        s = self.settings
        route = self._safe("route planner", self._plan_route,
                           self.snapshot, self.profile, self.progress, s.route_length, self.wiki,
                           active_only=s.route_active_only)
        self.route = list(route or [])
        fir = self._safe("FIR checklist", self._build_fir,
                         self.snapshot, self.profile, self.progress, self.route)
        self.fir = list(fir or [])
        shop = self._safe("shopping advisor", self._build_shopping,
                          self.snapshot, self.profile, self.progress, self.route, self.fir, horizon=5)
        self.shopping = list(shop or [])
        if self.current_raid_index >= len(self.route):
            self.current_raid_index = max(0, len(self.route) - 1)
        self.route_changed.emit()
        self.data_changed.emit()

    def _safe(self, label: str, fn: Callable, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except NotImplementedError:
            self.message.emit(f"{label} is not available yet")
        except Exception as exc:  # noqa: BLE001 - UI must survive planner bugs
            self.message.emit(f"{label} failed: {exc}")
        return []

    # --------------------------------------------------------------- progress
    def _save_progress(self) -> None:
        self.db.save_progress(self.progress)
        self.progress_changed.emit()
        self.replan()

    def set_task_status(self, task_id: str, status: str) -> None:
        if status not in TASK_STATUSES:
            raise ValueError(f"bad status {status!r}")
        p = self.progress
        for group in (p.completed, p.failed, p.started):
            group.discard(task_id)
        if status == "complete":
            p.completed.add(task_id)
        elif status == "failed":
            p.failed.add(task_id)
        elif status == "active":
            p.started.add(task_id)
        self._save_progress()

    def set_objective_done(self, objective_id: str, done: bool) -> None:
        if done:
            self.progress.objectives_done.add(objective_id)
        else:
            self.progress.objectives_done.discard(objective_id)
        self._save_progress()

    def set_item_have(self, item_id: str, n: int) -> None:
        n = max(0, int(n))
        if n:
            self.progress.item_have[item_id] = n
        else:
            self.progress.item_have.pop(item_id, None)
        self._save_progress()

    def update_profile(self, **fields) -> None:
        for k, v in fields.items():
            if not hasattr(self.profile, k):
                raise AttributeError(f"Profile has no field {k!r}")
            setattr(self.profile, k, v)
        self.db.save_profile(self.profile)
        self.progress_changed.emit()
        self.replan()

    def set_step_checked(self, raid_index: int, step_idx: int, checked: bool) -> None:
        """Local (UI-only) tick for steps that are not tied to an objective."""
        key = (raid_index, step_idx)
        if checked:
            self.step_checks.add(key)
        else:
            self.step_checks.discard(key)
        self.progress_changed.emit()

    def step_is_done(self, raid: RaidPlan, idx: int) -> bool:
        step = raid.steps[idx]
        if step.objective_id:
            return step.done or step.objective_id in self.progress.objectives_done
        return step.done or (raid.index, idx) in self.step_checks

    def toggle_step(self, raid: RaidPlan, idx: int, checked: bool) -> None:
        step = raid.steps[idx]
        if step.objective_id:
            self.set_objective_done(step.objective_id, checked)
        else:
            self.set_step_checked(raid.index, idx, checked)

    # ------------------------------------------------------------ current raid
    @property
    def current_raid(self) -> RaidPlan | None:
        if 0 <= self.current_raid_index < len(self.route):
            return self.route[self.current_raid_index]
        return None

    def set_current_raid(self, index: int) -> None:
        if not self.route:
            return
        index = max(0, min(index, len(self.route) - 1))
        if index != self.current_raid_index:
            self.current_raid_index = index
            self.current_raid_changed.emit(index)

    # ------------------------------------------------------------ log events
    def handle_log_event(self, ev: LogEvent) -> None:
        try:
            self.db.log_event(ev.kind, ev.data, ev.timestamp or None)
        except Exception:
            pass
        tid = ev.data.get("task_id")
        if ev.kind == "quest_started" and tid:
            if self.progress.task_status(tid) == "none":
                self.set_task_status(tid, "active")
        elif ev.kind == "quest_completed" and tid:
            self.set_task_status(tid, "complete")
        elif ev.kind == "quest_failed" and tid:
            self.set_task_status(tid, "failed")
        elif ev.kind == "map_loaded":
            m = ev.data.get("map")
            if m:
                self.current_map = m
                for i, raid in enumerate(self.route):
                    if raid.map == m:
                        if i != self.current_raid_index:
                            self.current_raid_index = i
                            self.current_raid_changed.emit(i)
                        break
                self.map_changed.emit(m)

    # ----------------------------------------------------------- hooks/status
    def set_log_status(self, text: str) -> None:
        self.log_status = text
        self.log_status_changed.emit(text)

    def request(self, name: str) -> None:
        """Raise a request (ocr_profile, ocr_trader, ocr_calibrate, detect_log_root, sync_now).
        Calls state.hooks[name] if the lead set one, and emits the matching signal."""
        sig = {
            "ocr_profile": self.ocr_profile_requested,
            "ocr_trader": self.ocr_trader_requested,
            "ocr_calibrate": self.ocr_calibrate_requested,
            "detect_log_root": self.detect_log_root_requested,
            "sync_now": self.sync_requested,
        }[name]
        sig.emit()
        hook = self.hooks.get(name)
        if hook is None:
            self.message.emit(f"No handler is connected for '{name}' yet")
            return
        try:
            hook()
        except Exception as exc:  # noqa: BLE001
            self.message.emit(f"{name} failed: {exc}")

    # -------------------------------------------------------------- settings
    def save_settings(self) -> None:
        if self.settings_path is None:
            return
        try:
            from pathlib import Path
            from tarkov_helper.config import save_settings
            save_settings(self.settings, Path(self.settings_path))
        except NotImplementedError:
            pass
        except Exception as exc:  # noqa: BLE001
            self.message.emit(f"could not save settings: {exc}")

    def notify_settings_changed(self) -> None:
        self.save_settings()
        self.settings_changed.emit()

    # --------------------------------------------------------------- helpers
    def task_name(self, task_id: str) -> str:
        t = self.snapshot.task_by_id().get(task_id)
        return t.name if t else task_id
