import shutil
from pathlib import Path

from tarkov_helper.models import LogEvent, Progress
from tarkov_helper.tracking.logwatch import (
    LogWatcher, import_history, newest_session_dir, parse_application, parse_notifications,
)
from tarkov_helper.tracking.progress_sync import apply_event

SESSION = "log_2026.12.10_13-13-48_1.3.5.1.48982"
PFX = "2026.12.10_13-13-48_1.3.5.1.48982"


def _read(log_root, which):
    return (log_root / SESSION / f"{PFX} {which}_000.log").read_text(encoding="utf-8")


def test_parse_notifications(log_root):
    ev = parse_notifications(_read(log_root, "push-notifications"))
    got = [(e.kind, e.data) for e in ev]
    assert ("quest_started", {"task_id": "t_checking"}) in got
    assert ("quest_completed", {"task_id": "t_debut"}) in got
    assert ("quest_failed", {"task_id": "t_picnic"}) in got
    sold = [e for e in ev if e.kind == "flea_sold"][0]
    assert sold.data["item_id"] == "i_salewa" and sold.data["count"] == 1
    assert [e.kind for e in ev if e.kind == "raid_over"] == ["raid_over"]
    assert ev[0].timestamp == "2026-12-10T13:20:01.120"


def test_parse_application(log_root):
    ev = parse_application(_read(log_root, "application"))
    assert [e.data["mode"] for e in ev if e.kind == "session_mode"] == ["Regular"]
    maps = [e.data["map"] for e in ev if e.kind == "map_loaded"]
    assert maps == ["customs", "woods"]
    assert [e.data["location"] for e in ev if e.kind == "map_loaded"] == ["bigmap", "Woods"]
    assert [e.data["account_id"] for e in ev if e.kind == "session_profile"] == ["0000001"]


def test_garbled_and_unknown_location():
    text = (
        "2026-12-10 13:20:01.120|v|Info|push-notifications|Got notification | ChatMessageReceived\n"
        '{\n  "type": "new_message",\n  "message": {\n'
        "2026-12-10 13:20:02.000|v|Info|push-notifications|Got notification | ChatMessageReceived\n"
        '{\n  "message": {"type": 12, "templateId": "abc success"}\n}\n'
    )
    ev = parse_notifications(text)
    assert [(e.kind, e.data["task_id"]) for e in ev] == [("quest_completed", "abc")]
    app = parse_application(
        "2020-01-01 00:00:00.000 -05:00|v|Debug|application|TRACE-NetworkGameCreate x Location: newmap, Sid: 1\n")
    assert app[0].data == {"location": "newmap", "map": None}
    assert app[0].timestamp == "2020-01-01T00:00:00.000"


def test_newest_session_dir(tmp_path):
    assert newest_session_dir(tmp_path) is None
    (tmp_path / "log_2026.01.01_00-00-00_x").mkdir()
    (tmp_path / "log_2026.02.01_00-00-00_x").mkdir()
    assert newest_session_dir(tmp_path).name == "log_2026.02.01_00-00-00_x"


def _copy(log_root, tmp_path):
    root = tmp_path / "Logs"
    shutil.copytree(log_root, root)
    return root


def test_watcher_ignores_existing_and_tails_split_json(log_root, tmp_path):
    root = _copy(log_root, tmp_path)
    w = LogWatcher(root, lambda e: None)
    assert w.poll_once() == []
    assert w.poll_once() == []
    d = root / SESSION
    notif = d / f"{PFX} push-notifications_000.log"
    head = ('2026-12-10 15:00:00.000|v|Info|push-notifications|Got notification | ChatMessageReceived\n'
            '{\n  "message": {\n    "type": 12,\n')
    with open(notif, "a", encoding="utf-8", newline="") as f:
        f.write(head + '    "templateId": "t_new succ')  # partial line too
    assert w.poll_once() == []
    with open(notif, "a", encoding="utf-8", newline="") as f:
        f.write('ess"\n  }\n}\n')
    ev = w.poll_once()
    assert [(e.kind, e.data["task_id"]) for e in ev] == [("quest_completed", "t_new")]
    assert ev[0].data["session_mode"] == "Regular"
    assert w.poll_once() == []
    app = d / f"{PFX} application_000.log"
    with open(app, "a", encoding="utf-8") as f:
        f.write("2026-12-10 15:10:00.000|v|Debug|application|TRACE-NetworkGameCreate Location: shoreline, x\n")
    ev = w.poll_once()
    assert ev[0].kind == "map_loaded" and ev[0].data["map"] == "shoreline"


def test_watcher_new_session_pve_and_rollover(log_root, tmp_path):
    root = _copy(log_root, tmp_path)
    w = LogWatcher(root, lambda e: None)
    w.poll_once()
    new = root / "log_2026.12.11_10-00-00_1.3.5.1.48982"
    new.mkdir()
    (new / "p application_000.log").write_text(
        "2026-12-11 10:00:01.000|v|Info|application|Session mode: Pve\n", encoding="utf-8")
    quest = ('2026-12-11 10:05:00.000|v|Info|push-notifications|Got notification | ChatMessageReceived\n'
             '{\n  "message": {"type": 10, "templateId": "t_x desc"}\n}\n')
    (new / "p push-notifications_000.log").write_text(quest, encoding="utf-8")
    ev = w.poll_once()
    assert [e.kind for e in ev] == ["session_mode"]  # pve quest dropped
    assert w.mode == "Pve"
    # rollover file
    (new / "p application_001.log").write_text(
        "2026-12-11 10:20:00.000|v|Info|application|Session mode: Regular\n", encoding="utf-8")
    (new / "p push-notifications_001.log").write_text(quest.replace("t_x", "t_y"), encoding="utf-8")
    ev = w.poll_once()
    assert [(e.kind) for e in ev] == ["session_mode", "quest_started"]
    assert ev[1].data["task_id"] == "t_y"


def test_watcher_thread(log_root, tmp_path):
    import time
    root = _copy(log_root, tmp_path)
    got = []
    w = LogWatcher(root, got.append, poll_interval=0.05)
    w.start()
    app = root / SESSION / f"{PFX} application_000.log"
    with open(app, "a", encoding="utf-8") as f:
        f.write("2026-12-10 15:10:00.000|v|Debug|application|TRACE-NetworkGameCreate Location: woods, x\n")
    for _ in range(60):
        if got:
            break
        time.sleep(0.05)
    w.stop()
    assert got and got[0].data["map"] == "woods"


def test_import_history(log_root, tmp_path):
    root = _copy(log_root, tmp_path)

    def mk(name, mode, task):
        d = root / name
        d.mkdir()
        (d / "p application_000.log").write_text(
            f"{name[4:8]}-{name[9:11]}-{name[12:14]} 10:00:00.000|v|Info|application|Session mode: {mode}\n",
            encoding="utf-8")
        (d / "p push-notifications_000.log").write_text(
            f'{name[4:8]}-{name[9:11]}-{name[12:14]} 10:05:00.000|v|Info|push-notifications|Got notification | ChatMessageReceived\n'
            '{\n  "message": {"type": 12, "templateId": "' + task + ' s"}\n}\n', encoding="utf-8")

    mk("log_2025.01.01_00-00-00_1", "Regular", "t_old")
    mk("log_2026.12.12_00-00-00_1", "Pve", "t_pve")
    mk("log_2026.12.13_00-00-00_1", "Regular", "t_late")
    ev = import_history(root, "2025-11-15")
    assert [e.data["task_id"] for e in ev] == ["t_checking", "t_debut", "t_picnic", "t_late"]
    assert [e.data["task_id"] for e in import_history(root, "2026-12-13")] == ["t_late"]


def test_apply_event():
    p = Progress()
    mk = lambda k, t="t1": LogEvent(k, "x", {"task_id": t})
    assert apply_event(p, mk("quest_started")) and p.started == {"t1"}
    assert not apply_event(p, mk("quest_started"))
    assert apply_event(p, mk("quest_failed")) and p.failed == {"t1"}
    assert apply_event(p, mk("quest_completed"))
    assert p.completed == {"t1"} and not p.started and not p.failed
    assert not apply_event(p, mk("quest_completed"))
    assert not apply_event(p, LogEvent("map_loaded", "x", {"map": "woods"}))
